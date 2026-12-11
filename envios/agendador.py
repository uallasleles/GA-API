"""Agendador da Central de envios: a cada minuto roda os agendamentos vencidos
e prepara os arquivos recebidos da contabilidade (routers/rhgestor_preparo.py).

Roda dentro do processo da API (o serviço tem uma réplica só). Cada agendamento é "reservado"
(próxima data já avançada e gravada) antes de executar, para não rodar duas vezes.
Desligue com ``ENVIOS_AGENDADOR=0``.
"""
import asyncio
import json
import logging
import os
from datetime import datetime, timezone

from sqlmodel import Session, select

from auth.models.envios import EnvioAgendamentoDB
from envios.catalogo import por_id
from envios.tarefas import executar_registrando, proxima

logger = logging.getLogger(__name__)
INTERVALO = 60  # segundos


def processar_pendentes(engine, agora: datetime = None, tarefas: dict = None) -> int:
    """Executa os agendamentos ativos com próxima execução até ``agora``. Devolve quantos rodaram."""
    agora = agora or datetime.now(timezone.utc)
    rodados = 0
    with Session(engine) as session:
        pendentes = session.exec(
            select(EnvioAgendamentoDB)
            .where(EnvioAgendamentoDB.ativo == True, EnvioAgendamentoDB.proxima_execucao <= agora)  # noqa: E712
            .order_by(EnvioAgendamentoDB.proxima_execucao)
            .with_for_update(skip_locked=True)
        ).all()
        reservados = []
        for ag in pendentes:
            seguinte = proxima(ag.proxima_execucao, ag.recorrencia, agora)
            if seguinte is None:
                ag.ativo = False
            else:
                ag.proxima_execucao = seguinte
            ag.ultima_execucao = agora
            session.add(ag)
            reservados.append(ag.id)
        session.commit()

        for ag_id in reservados:
            ag = session.get(EnvioAgendamentoDB, ag_id)
            processo = por_id(ag.processo_id)
            if not processo or not processo.get("tarefa"):
                ag.ultimo_sucesso = False
                session.add(ag)
                session.commit()
                logger.error("Agendamento %s aponta para processo sem tarefa: %s", ag.id, ag.processo_id)
                continue
            execucao = executar_registrando(session, processo["tarefa"], ag.processo_id, json.loads(ag.parametros),
                                            "agendamento", ag.criado_por, ag.id, tarefas)
            ag = session.get(EnvioAgendamentoDB, ag_id)
            ag.ultimo_sucesso = execucao.sucesso
            session.add(ag)
            session.commit()
            rodados += 1
            logger.info("Agendamento %s (%s): sucesso=%s", ag.id, ag.processo_id, execucao.sucesso)
    return rodados


def preparar_recebidos(engine) -> dict:
    """Prepara os arquivos que a contabilidade entregou (e envia, se o envio automático estiver ligado)."""
    from routers import rhgestor_preparo  # import tardio: evita ciclo com as rotas
    return rhgestor_preparo.ciclo(engine)


async def laco(engine):
    while True:
        try:
            await asyncio.to_thread(processar_pendentes, engine)
        except Exception:  # noqa: BLE001 - o laço não pode morrer
            logger.exception("Falha no agendador da Central de envios")
        try:
            await asyncio.to_thread(preparar_recebidos, engine)
        except Exception:  # noqa: BLE001
            logger.exception("Falha no preparo dos arquivos da contabilidade")
        await asyncio.sleep(INTERVALO)


def iniciar(engine):
    """Cria a tarefa do laço, se houver banco e o agendador não estiver desligado."""
    if engine is None or os.getenv("ENVIOS_AGENDADOR", "1") == "0":
        logger.info("Agendador da Central de envios desligado")
        return None
    return asyncio.create_task(laco(engine))

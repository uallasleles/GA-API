"""Execução registrada dos processos e cálculo da recorrência dos agendamentos.

Só processos com ``tarefa`` no catálogo podem ser agendados: a tarefa roda no servidor, sem
usuário na tela, a partir dos parâmetros salvos no agendamento.
"""
import calendar
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlmodel import Session

from auth.models.envios import EnvioExecucaoDB
from classes import riscozero

logger = logging.getLogger(__name__)

BRASILIA_TZ = riscozero.BRASILIA_TZ
RECORRENCIAS = {"unica": "Uma vez", "diaria": "Todo dia", "semanal": "Toda semana", "mensal": "Todo mês"}


class ErroTarefa(Exception):
    """Erro esperado (configuração, dados), com mensagem para o usuário."""


def _riscozero(parametros: dict) -> dict:
    try:
        return riscozero.executar(parametros)
    except riscozero.ErroRiscoZero as exc:
        raise ErroTarefa(str(exc)) from exc


TAREFAS: dict = {"riscozero-enviar": _riscozero}


def executar_registrando(session: Session, tarefa: str, processo_id: str, parametros: dict, origem: str,
                         usuario: str, agendamento_id: Optional[int] = None,
                         tarefas: Optional[dict] = None) -> EnvioExecucaoDB:
    """Roda a tarefa e grava a execução, com sucesso ou falha. Nunca propaga a exceção."""
    funcao: Callable = (tarefas or TAREFAS)[tarefa]
    execucao = EnvioExecucaoDB(processo_id=processo_id, agendamento_id=agendamento_id, origem=origem, usuario=usuario)
    try:
        resumo = funcao(parametros)
        execucao.sucesso, execucao.resumo = True, json.dumps(resumo, ensure_ascii=False, default=str)
    except ErroTarefa as exc:
        execucao.mensagem = str(exc)
    except Exception as exc:  # noqa: BLE001 - qualquer falha precisa ficar no histórico
        logger.exception("Falha na tarefa %s", tarefa)
        execucao.mensagem = f"Erro inesperado: {type(exc).__name__}: {exc}"
    execucao.fim = datetime.now(timezone.utc)
    session.add(execucao)
    session.commit()
    session.refresh(execucao)
    return execucao


def _somar_meses(momento: datetime, meses: int, dia: int) -> datetime:
    total = momento.month - 1 + meses
    ano, mes = momento.year + total // 12, total % 12 + 1
    return momento.replace(year=ano, month=mes, day=min(dia, calendar.monthrange(ano, mes)[1]))


def proxima(anterior: datetime, recorrencia: str, agora: datetime) -> Optional[datetime]:
    """Próxima execução depois de ``agora``, no mesmo horário de Brasília da anterior.
    Execuções perdidas (servidor fora do ar) não se acumulam: roda uma vez e segue a agenda."""
    if recorrencia == "unica":
        return None
    if anterior.tzinfo is None:  # SQLite devolve sem fuso; o valor gravado é UTC
        anterior = anterior.replace(tzinfo=timezone.utc)
    local = anterior.astimezone(BRASILIA_TZ)
    dia = local.day
    passo = 0
    while True:
        passo += 1
        if recorrencia == "diaria":
            candidata = local + timedelta(days=passo)
        elif recorrencia == "semanal":
            candidata = local + timedelta(weeks=passo)
        elif recorrencia == "mensal":
            candidata = _somar_meses(local, passo, dia)
        else:
            raise ValueError(f"recorrência desconhecida: {recorrencia}")
        if candidata > agora:
            return candidata.astimezone(timezone.utc)

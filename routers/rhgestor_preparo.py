"""Preparo automático dos arquivos recebidos da contabilidade e envio assistido à Sólides.

Fluxo:

1. A contabilidade entrega os arquivos em ``/Solides/api/fileimport`` (``rhgestor_recebido``).
2. Quando o último arquivo pendente tem mais de ``RHGESTOR_PREPARO_ESPERA_MIN`` minutos (padrão 30),
   o agendador junta o lote, monta um arquivo por layout e grava em ``rhgestor_preparado``
   (classes/rhgestor_auto.py faz a montagem e a validação).
3. Modo assistido (padrão): a pessoa confere na Central e clica em Enviar.
   Com ``RHGESTOR_ENVIO_AUTOMATICO=teste`` ou ``producao``, os prontos vão sozinhos para esse ambiente.

Um arquivo idêntico a um já enviado ao mesmo ambiente não é reenviado (a Sólides descarta repetidos
sem avisar). Os arquivos ficam guardados pelo mesmo prazo dos recebidos (``RHGESTOR_RECEBIDOS_DIAS``).
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, Security, status
from sqlmodel import Session, select

from auth.Auth import User, get_current_user
from auth.database import get_session
from auth.models.rhgestor import RHGestorPreparadoDB, RHGestorRecebidoDB
from classes import rhgestor_auto as auto
from classes.riscozero import BRASILIA_TZ
from routers import rhgestor
from routers.solides_recebimento import dias_retencao

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/RHGestor", tags=["RHGestor: preparo automático"])
SCOPE = "rhgestor:importar"
AMBIENTES = ("teste", "producao")
SITUACOES = {
    "pronto": "Pronto para enviar",
    "bloqueado": "Bloqueado (conferir)",
    "repetido": "Igual a um já enviado",
    "nao_reconhecido": "Formato não reconhecido",
    "enviado": "Enviado",
    "substituido": "Substituído por um mais novo",
    "descartado": "Descartado",
}
ORDEM_ENVIO = {"colaboradores": 0, "ferias": 1, "atestados": 2, "financeiro": 3}


def espera_minutos() -> int:
    try:
        return max(0, int(os.getenv("RHGESTOR_PREPARO_ESPERA_MIN", "30")))
    except ValueError:
        return 30


def envio_automatico() -> Optional[str]:
    valor = os.getenv("RHGESTOR_ENVIO_AUTOMATICO", "").strip().lower()
    return valor if valor in AMBIENTES else None


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def _base_101(session: Session) -> Optional[bytes]:
    """Último layout 101 preparado e válido (enviado ou pronto), para as férias e os horários."""
    ultimo = session.exec(
        select(RHGestorPreparadoDB)
        .where(RHGestorPreparadoDB.layout == "colaboradores",
               RHGestorPreparadoDB.situacao.in_(("enviado", "pronto", "repetido")),
               RHGestorPreparadoDB.conteudo.is_not(None))
        .order_by(RHGestorPreparadoDB.criado_em.desc(), RHGestorPreparadoDB.id.desc())
    ).first()
    return ultimo.conteudo if ultimo else None


def _ja_enviado(session: Session, sha256: str, ambiente: Optional[str] = None) -> Optional[RHGestorPreparadoDB]:
    consulta = select(RHGestorPreparadoDB).where(RHGestorPreparadoDB.sha256 == sha256,
                                                 RHGestorPreparadoDB.situacao == "enviado")
    if ambiente:
        consulta = consulta.where(RHGestorPreparadoDB.ambiente == ambiente)
    return session.exec(consulta.order_by(RHGestorPreparadoDB.id.desc())).first()


def preparar_pendentes(session: Session, usuario: str = "agendador", ignorar_espera: bool = False,
                       agora: Optional[datetime] = None) -> list:
    """Prepara o lote de recebidos ainda não preparados. Devolve os preparados criados.

    Sem ``ignorar_espera``, só prepara quando o recebido mais novo tem mais que a espera configurada
    (para a contabilidade terminar de mandar os arquivos das 6 empresas).
    """
    agora = agora or _agora()
    pendentes = session.exec(
        select(RHGestorRecebidoDB)
        .where(RHGestorRecebidoDB.preparado_em.is_(None), RHGestorRecebidoDB.conteudo.is_not(None))
        .order_by(RHGestorRecebidoDB.criado_em, RHGestorRecebidoDB.id)
    ).all()
    if not pendentes:
        return []
    if not ignorar_espera and _utc(pendentes[-1].criado_em) > agora - timedelta(minutes=espera_minutos()):
        return []

    lote = [{"id": r.id, "nome": r.arquivo, "conteudo": r.conteudo} for r in pendentes]
    resultados = auto.preparar(lote, _base_101(session))
    tipos = {a["id"]: a["classe"]["tipo"] + (f":{a['classe']['layout']}" if a["classe"].get("layout") else "") for a in lote}
    for r in pendentes:
        r.tipo = tipos.get(r.id)
        r.preparado_em = agora
        session.add(r)

    criados = []
    for res in resultados:
        situacao, mensagem = res["situacao"], res["mensagem"]
        if res["sha256"] and situacao == "pronto":
            anterior = _ja_enviado(session, res["sha256"])
            if anterior:
                situacao = "repetido"
                mensagem = (f"Igual ao preparado {anterior.id}, já enviado ({anterior.ambiente}); "
                            "a Sólides descartaria. Nada a enviar.")
        if situacao == "pronto":  # o novo substitui os prontos antigos do mesmo layout
            for velho in session.exec(select(RHGestorPreparadoDB).where(
                    RHGestorPreparadoDB.layout == res["layout"], RHGestorPreparadoDB.situacao == "pronto")).all():
                velho.situacao = "substituido"
                session.add(velho)
        conteudo = res["conteudo"]
        preparado = RHGestorPreparadoDB(
            criado_em=agora, preparado_por=usuario, layout=res["layout"], origem=res["origem"],
            recebidos=json.dumps(res["recebidos"]),
            arquivo=auto.nome_do_arquivo(res["layout"], agora.astimezone(BRASILIA_TZ)),
            conteudo=conteudo, tamanho_bytes=len(conteudo or b""), linhas=res["linhas"], sha256=res["sha256"],
            situacao=situacao, mensagem=mensagem,
            resumo=json.dumps(res["resumo"], ensure_ascii=False, default=str) if res["resumo"] else None,
        )
        session.add(preparado)
        criados.append(preparado)
    session.commit()
    for p in criados:
        session.refresh(p)
    logger.info("RHGestor preparo: %s recebidos -> %s", len(pendentes),
                ", ".join(f"{p.id}:{p.layout}:{p.situacao}" for p in criados))
    return criados


def enviar_preparado(session: Session, preparado: RHGestorPreparadoDB, ambiente: str, usuario: str) -> dict:
    """Envia um preparado pronto à Sólides. Levanta ValueError com a mensagem para o usuário."""
    if preparado.situacao != "pronto":
        raise ValueError(f"O preparado {preparado.id} está '{SITUACOES.get(preparado.situacao, preparado.situacao)}'; "
                         "só os prontos podem ser enviados.")
    if not preparado.conteudo:
        raise ValueError(f"O conteúdo do preparado {preparado.id} já foi apagado.")
    anterior = _ja_enviado(session, preparado.sha256, ambiente)
    if anterior:
        raise ValueError(f"Arquivo idêntico ao preparado {anterior.id}, já enviado em {ambiente}; a Sólides descartaria.")
    corpo, sucesso = rhgestor.enviar_conteudo(session, usuario, preparado.layout, preparado.conteudo,
                                              preparado.arquivo, ambiente)
    preparado.tentativas += 1
    if sucesso:
        preparado.situacao = "enviado"
        preparado.envio_id = corpo["id_historico"]
        preparado.ambiente = ambiente
        preparado.enviado_em = _agora()
        preparado.enviado_por = usuario
    else:
        preparado.mensagem = (f"Falha no envio (tentativa {preparado.tentativas}, histórico "
                              f"{corpo['id_historico']}). " + (preparado.mensagem or ""))[:2000]
    session.add(preparado)
    session.commit()
    session.refresh(preparado)
    return {"id": preparado.id, "sucesso": sucesso, "situacao": preparado.situacao, "envio": corpo}


def enviar_automaticos(session: Session, ambiente: str) -> list:
    """Envia os prontos (colaboradores antes de férias), no máximo uma tentativa automática cada."""
    prontos = session.exec(select(RHGestorPreparadoDB).where(
        RHGestorPreparadoDB.situacao == "pronto", RHGestorPreparadoDB.tentativas == 0)).all()
    resultados = []
    for p in sorted(prontos, key=lambda x: (ORDEM_ENVIO.get(x.layout, 9), x.id)):
        try:
            resultados.append(enviar_preparado(session, p, ambiente, "envio-automatico"))
        except (ValueError, rhgestor.ErroCredencial) as exc:
            p.tentativas += 1
            p.mensagem = f"Envio automático não feito: {exc}"[:2000]
            session.add(p)
            session.commit()
            resultados.append({"id": p.id, "sucesso": False, "mensagem": str(exc)})
    return resultados


def apagar_vencidos(session: Session) -> int:
    limite = _agora() - timedelta(days=dias_retencao())
    vencidos = session.exec(select(RHGestorPreparadoDB).where(
        RHGestorPreparadoDB.criado_em < limite, RHGestorPreparadoDB.conteudo.is_not(None))).all()
    for p in vencidos:
        p.conteudo = None
        p.conteudo_apagado_em = _agora()
        session.add(p)
    if vencidos:
        session.commit()
    return len(vencidos)


def ciclo(engine) -> dict:
    """Um ciclo do agendador: prepara o lote pendente e, se configurado, envia sozinho."""
    with Session(engine) as session:
        criados = preparar_pendentes(session)
        enviados = []
        ambiente = envio_automatico()
        if ambiente and criados:
            enviados = enviar_automaticos(session, ambiente)
        apagar_vencidos(session)
        return {"preparados": [p.id for p in criados], "enviados": enviados}


# ---------------------------------------------------------------- rotas

def _resumo(p: RHGestorPreparadoDB) -> dict:
    criado = _utc(p.criado_em).astimezone(BRASILIA_TZ)
    enviado = _utc(p.enviado_em).astimezone(BRASILIA_TZ) if p.enviado_em else None
    return {
        "id": p.id,
        "preparado_em": f"{criado:%d/%m/%Y %H:%M}",
        "layout": p.layout,
        "origem": {"solides": "layout da Sólides", "fortes": "relatórios do Fortes"}.get(p.origem, p.origem),
        "recebidos": ", ".join(str(i) for i in json.loads(p.recebidos or "[]")),
        "linhas": p.linhas,
        "situacao": p.situacao,
        "situacao_texto": SITUACOES.get(p.situacao, p.situacao),
        "mensagem": p.mensagem,
        "envio": (f"{p.ambiente} em {enviado:%d/%m %H:%M} por {p.enviado_por} (histórico {p.envio_id})"
                  if enviado else ""),
        "disponivel": p.conteudo is not None,
        "pode_enviar": p.situacao == "pronto" and p.conteudo is not None,
        "pode_descartar": p.situacao in ("pronto", "bloqueado", "nao_reconhecido"),
    }


def _buscar(session: Session, preparado_id: int) -> RHGestorPreparadoDB:
    p = session.get(RHGestorPreparadoDB, preparado_id)
    if not p:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preparado não encontrado.")
    return p


@router.get("/Preparados", summary="Arquivos preparados a partir do que a contabilidade enviou")
def listar(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    limite: int = Query(100, ge=1, le=500),
):
    itens = session.exec(select(RHGestorPreparadoDB).order_by(RHGestorPreparadoDB.id.desc()).limit(limite)).all()
    return [_resumo(p) for p in itens]


@router.get("/Preparados/{preparado_id}", summary="Detalhe de um preparado (validação e pendências)")
def detalhe(
    preparado_id: int,
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
):
    p = _buscar(session, preparado_id)
    return {**_resumo(p), "resumo": json.loads(p.resumo) if p.resumo else None}


@router.get("/Preparados/{preparado_id}/arquivo", summary="Baixa o CSV preparado")
def baixar(
    preparado_id: int,
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
):
    p = _buscar(session, preparado_id)
    if p.conteudo is None:
        detalhe_ = "O arquivo não foi gerado (veja a mensagem)." if p.conteudo_apagado_em is None else "O conteúdo já foi apagado pelo prazo de retenção."
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=detalhe_)
    nome = f"{p.id}_{p.arquivo}"
    return Response(content=p.conteudo, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(nome)}",
        "Cache-Control": "no-store",
        "X-Linhas": str(p.linhas or ""),
    })


@router.post("/Preparar", summary="Prepara agora os arquivos recebidos pendentes (sem esperar)")
def preparar_agora(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
):
    """Monta os arquivos com o que já chegou, sem esperar o prazo do lote. Nada é enviado à Sólides."""
    criados = preparar_pendentes(session, current_user.username, ignorar_espera=True)
    if not criados:
        return {"mensagem": "Nenhum arquivo recebido pendente de preparo.", "preparados": []}
    return {"mensagem": f"{len(criados)} arquivo(s) preparado(s).", "preparados": [_resumo(p) for p in criados]}


@router.post("/Preparados/{preparado_id}/Enviar", summary="Envia um preparado pronto à Sólides")
def enviar(
    preparado_id: int,
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    ambiente: rhgestor.Ambiente = Query(rhgestor.Ambiente.teste),
):
    p = _buscar(session, preparado_id)
    try:
        resultado = enviar_preparado(session, p, ambiente.value, current_user.username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except rhgestor.ErroCredencial as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return Response(content=json.dumps(resultado, ensure_ascii=False, default=str), media_type="application/json",
                    status_code=status.HTTP_200_OK if resultado["sucesso"] else status.HTTP_502_BAD_GATEWAY)


@router.post("/Preparados/{preparado_id}/Descartar", summary="Descarta um preparado (não será enviado)")
def descartar(
    preparado_id: int,
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
):
    p = _buscar(session, preparado_id)
    if p.situacao not in ("pronto", "bloqueado", "nao_reconhecido"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"O preparado está '{SITUACOES.get(p.situacao, p.situacao)}' e não pode ser descartado.")
    p.situacao = "descartado"
    p.mensagem = f"Descartado por {current_user.username}. " + (p.mensagem or "")
    session.add(p)
    session.commit()
    return _resumo(p)

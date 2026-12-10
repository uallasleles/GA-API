"""Central de envios: página única que monta formulários a partir do catálogo, com agendamentos."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Security, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from auth.Auth import User, get_current_user
from auth.database import get_session
from auth.models.envios import EnvioAgendamentoDB, EnvioExecucaoDB
from envios.catalogo import por_id, visiveis
from envios.tarefas import BRASILIA_TZ, RECORRENCIAS, proxima

router = APIRouter(prefix="/Envios", tags=["Envios"])

PAGINA = Path(__file__).with_name("pagina.html")
Usuario = Annotated[User, Security(get_current_user)]
Sessao = Annotated[Session, Depends(get_session)]


@router.get("", include_in_schema=False, response_class=HTMLResponse)
def pagina():
    # a página não tem dados: o login e o catálogo vêm por chamadas autenticadas
    return HTMLResponse(PAGINA.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})


@router.get("/catalogo", summary="Processos da Central de envios que o usuário pode usar")
def catalogo(current_user: Usuario):
    return {"usuario": current_user.username, "processos": visiveis(current_user.scopes),
            "recorrencias": RECORRENCIAS}


# ---------------------------------------------------------------- agendamentos

def _local(momento: Optional[datetime]) -> Optional[str]:
    if momento is None:
        return None
    if momento.tzinfo is None:  # SQLite devolve sem fuso; o valor gravado é UTC
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(BRASILIA_TZ).strftime("%d/%m/%Y %H:%M")


def _ids_visiveis(user: User) -> set:
    return {p["id"] for p in visiveis(user.scopes)}


def _agendamento(ag: EnvioAgendamentoDB) -> dict:
    processo = por_id(ag.processo_id) or {}
    return {
        "id": ag.id, "processo_id": ag.processo_id, "processo": processo.get("titulo", ag.processo_id),
        "parametros": json.loads(ag.parametros), "recorrencia": ag.recorrencia,
        "recorrencia_texto": RECORRENCIAS.get(ag.recorrencia, ag.recorrencia),
        "proxima_execucao": _local(ag.proxima_execucao) if ag.ativo else None, "ativo": ag.ativo,
        "criado_por": ag.criado_por, "ultima_execucao": _local(ag.ultima_execucao), "ultimo_sucesso": ag.ultimo_sucesso,
    }


def _do_usuario(session: Session, user: User, ag_id: int) -> EnvioAgendamentoDB:
    ag = session.get(EnvioAgendamentoDB, ag_id)
    if ag is None or ag.processo_id not in _ids_visiveis(user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agendamento não encontrado.")
    return ag


class NovoAgendamento(BaseModel):
    processo_id: str
    parametros: dict = {}
    inicio: datetime  # horário de Brasília, ex.: 2026-12-11T12:00
    recorrencia: str = "semanal"


class AlterarAgendamento(BaseModel):
    ativo: bool


@router.get("/agendamentos", summary="Agendamentos dos processos que o usuário pode ver")
def listar_agendamentos(current_user: Usuario, session: Sessao, processo_id: Optional[str] = None):
    consulta = select(EnvioAgendamentoDB).where(EnvioAgendamentoDB.processo_id.in_(_ids_visiveis(current_user)))
    if processo_id:
        consulta = consulta.where(EnvioAgendamentoDB.processo_id == processo_id)
    return [_agendamento(a) for a in session.exec(consulta.order_by(EnvioAgendamentoDB.id)).all()]


@router.post("/agendamentos", status_code=status.HTTP_201_CREATED, summary="Cria um agendamento")
def criar_agendamento(dados: NovoAgendamento, current_user: Usuario, session: Sessao):
    processo = por_id(dados.processo_id)
    if processo is None or dados.processo_id not in _ids_visiveis(current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Processo não encontrado.")
    if not processo.get("tarefa"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Este processo não pode ser agendado.")
    if dados.recorrencia not in RECORRENCIAS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Recorrência inválida.")
    inicio = dados.inicio if dados.inicio.tzinfo else dados.inicio.replace(tzinfo=BRASILIA_TZ)
    if inicio < datetime.now(timezone.utc) - timedelta(minutes=1):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A primeira execução precisa ser no futuro.")
    ag = EnvioAgendamentoDB(processo_id=dados.processo_id, parametros=json.dumps(dados.parametros, ensure_ascii=False),
                            recorrencia=dados.recorrencia, proxima_execucao=inicio.astimezone(timezone.utc),
                            criado_por=current_user.username)
    session.add(ag)
    session.commit()
    session.refresh(ag)
    return _agendamento(ag)


@router.patch("/agendamentos/{ag_id}", summary="Pausa ou reativa um agendamento")
def alterar_agendamento(ag_id: int, dados: AlterarAgendamento, current_user: Usuario, session: Sessao):
    ag = _do_usuario(session, current_user, ag_id)
    if dados.ativo and not ag.ativo:
        agora = datetime.now(timezone.utc)
        prox = ag.proxima_execucao if ag.proxima_execucao.tzinfo else ag.proxima_execucao.replace(tzinfo=timezone.utc)
        if prox <= agora:  # ao reativar, não dispara o que ficou para trás
            prox = proxima(prox, ag.recorrencia, agora)
            if prox is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                    detail="Agendamento de uma vez só que já passou: crie outro.")
        ag.proxima_execucao = prox
    ag.ativo = dados.ativo
    session.add(ag)
    session.commit()
    session.refresh(ag)
    return _agendamento(ag)


@router.delete("/agendamentos/{ag_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Exclui um agendamento")
def excluir_agendamento(ag_id: int, current_user: Usuario, session: Sessao):
    session.delete(_do_usuario(session, current_user, ag_id))
    session.commit()


@router.get("/execucoes", summary="Histórico de execuções (manuais e agendadas)")
def execucoes(current_user: Usuario, session: Sessao, processo_id: Optional[str] = None,
              limit: int = Query(20, ge=1, le=200)):
    consulta = select(EnvioExecucaoDB).where(EnvioExecucaoDB.processo_id.in_(_ids_visiveis(current_user)))
    if processo_id:
        consulta = consulta.where(EnvioExecucaoDB.processo_id == processo_id)
    linhas = session.exec(consulta.order_by(EnvioExecucaoDB.id.desc()).limit(limit)).all()
    return [{
        "id": e.id, "processo_id": e.processo_id, "origem": e.origem, "usuario": e.usuario,
        "inicio": _local(e.inicio), "fim": _local(e.fim), "sucesso": e.sucesso,
        "resumo": json.loads(e.resumo) if e.resumo else None, "mensagem": e.mensagem,
    } for e in linhas]

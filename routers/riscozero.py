"""Envio do arquivo de contas a receber à Risco Zero, por SFTP."""
import json
from datetime import date
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, Query, Security, status
from sqlmodel import Session

from auth.Auth import User, get_current_user
from auth.database import get_session
from classes import riscozero
from envios.tarefas import executar_registrando

router = APIRouter(prefix="/RiscoZero", tags=["Risco Zero"])

SCOPE = "riscozero:exportar"
PROCESSO = "riscozero-enviar"


@router.post("/Enviar", summary="Gera o arquivo de cada filial e envia ao SFTP da Risco Zero")
def enviar(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    filiais: List[str] = Query(riscozero.FILIAIS, description="Filiais (1, 2, 12, 13). Padrão: todas."),
    DTEMISSAO_INICIAL: date = Query(date(2025, 7, 31), description="Emissão a partir de."),  # noqa: B008, N803
    DTEMISSAO_FINAL: date = Query(None, description="Emissão até. Padrão: hoje."),  # noqa: B008, N803
    NUM_DIAS: int = Query(7, ge=1, description="Títulos alterados nos últimos N dias."),  # noqa: N803
):
    """
    Um CSV por filial, no mesmo formato da rota de download, gravado na pasta do SFTP com o nome
    `CNPJ_data_hora.csv`. A execução fica no histórico da Central de envios.
    """
    parametros = {"filiais": filiais, "DTEMISSAO_INICIAL": DTEMISSAO_INICIAL.isoformat(),
                  "DTEMISSAO_FINAL": DTEMISSAO_FINAL.isoformat() if DTEMISSAO_FINAL else "hoje",
                  "NUM_DIAS": NUM_DIAS}
    execucao = executar_registrando(session, PROCESSO, PROCESSO, parametros, "manual", current_user.username)
    if not execucao.sucesso:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail={"id_execucao": execucao.id, "mensagem": execucao.mensagem})
    return {"id_execucao": execucao.id, **json.loads(execucao.resumo)}

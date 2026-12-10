"""Recebimento de arquivos da contabilidade num endereço compatível com a API da Sólides.

A integração da contabilidade, que hoje envia direto à Sólides, passa a apontar para cá trocando
só o endereço base (https://apisecure.rhgestor.com.br -> https://<ga-api>/Solides) e a credencial.
Os dois passos são os mesmos da Sólides:

1. ``POST /Solides/api/auth`` com ``{"email": ..., "key": ...}`` -> ``{"Data": {"Token": ...}}``;
2. ``POST /Solides/api/fileimport`` com ``Authorization: Bearer <token>`` e multipart
   ``layout`` (código, ex.: 101) + ``file``.

Nada é repassado à Sólides: o arquivo é guardado e aparece na Central de envios para o RH tratar.
O recebimento aceita qualquer conteúdo; os problemas do arquivo são assunto nosso, não do remetente.
"""
import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Form, Request, Security, UploadFile
from fastapi.responses import JSONResponse
from sqlmodel import Session, select

from auth.Auth import ACCESS_TOKEN_EXPIRE_MINUTES, User, authenticate_user, create_access_token, get_current_user
from auth.database import get_session
from auth.models.rhgestor import RHGestorRecebidoDB
from classes import rhgestor_csv as csvlib

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/Solides", tags=["Sólides: recebimento"])

SCOPE = "rhgestor:receber"
MAX_BYTES = 25 * 1024 * 1024
DIAS_PADRAO = 90
NOMES_LAYOUT = {codigo: nome for nome, (codigo, _) in csvlib.LAYOUTS.items()}


def _resposta(http: int, status_sol: Optional[str], mensagem: Optional[str], dados=None) -> JSONResponse:
    # mesmo formato da Sólides: {"Status", "Message", "Data"}
    return JSONResponse(status_code=http, content={"Status": status_sol, "Message": mensagem, "Data": dados})


def dias_retencao() -> int:
    try:
        return max(1, int(os.getenv("RHGESTOR_RECEBIDOS_DIAS", DIAS_PADRAO)))
    except ValueError:
        return DIAS_PADRAO


def apagar_vencidos(session: Session) -> int:
    """Apaga o conteúdo dos arquivos mais antigos que o prazo de retenção (o registro fica)."""
    limite = datetime.now(timezone.utc) - timedelta(days=dias_retencao())
    vencidos = session.exec(
        select(RHGestorRecebidoDB).where(RHGestorRecebidoDB.criado_em < limite, RHGestorRecebidoDB.conteudo.is_not(None))
    ).all()
    agora = datetime.now(timezone.utc)
    for r in vencidos:
        r.conteudo = None
        r.conteudo_apagado_em = agora
        session.add(r)
    if vencidos:
        session.commit()
    return len(vencidos)


@router.post("/api/auth", summary="Autenticação no formato da Sólides (e-mail e chave)")
async def auth(request: Request, session: Annotated[Session, Depends(get_session)]):
    """Aceita JSON ou formulário com `email` e `key`. `email` é o usuário da GA-API (ou o e-mail
    cadastrado nele) e `key` é a senha. Só usuários com o escopo `rhgestor:receber` recebem token."""
    try:
        if "json" in (request.headers.get("content-type") or ""):
            corpo = await request.json()
        else:
            corpo = dict(await request.form())
    except Exception:
        corpo = {}
    if not isinstance(corpo, dict):
        corpo = {}
    login = str(corpo.get("email") or corpo.get("Email") or "").strip()
    chave = str(corpo.get("key") or corpo.get("Key") or "")
    if not login or not chave:
        return _resposta(400, "error", "Informe email e key.")

    usuario = authenticate_user(session, login, chave)
    if not usuario:
        from auth.models.user import UserDB  # e-mail cadastrado no usuário, como na Sólides
        por_email = session.exec(select(UserDB).where(UserDB.email == login)).all()
        if len(por_email) == 1:
            usuario = authenticate_user(session, por_email[0].username, chave)
    if not usuario or usuario.disabled or SCOPE not in usuario.scopes:
        logger.warning("Solides/api/auth: acesso negado para %r", login)
        return _resposta(401, "error", "E-mail ou chave inválidos.")

    token = create_access_token({"sub": usuario.username}, timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    return _resposta(200, "success", None, {"Token": token})


@router.post("/api/fileimport", summary="Recebe um arquivo no formato de envio da Sólides (nada é repassado)")
def fileimport(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    layout: str = Form(..., description="Código do layout da Sólides (101, 202, 303, 404...)."),
    file: UploadFile = File(...),
):
    conteudo = file.file.read(MAX_BYTES + 1)
    if len(conteudo) > MAX_BYTES:
        return _resposta(413, "error", "Arquivo maior que 25 MB.")
    if not conteudo:
        return _resposta(400, "error", "Arquivo vazio.")
    codigo = layout.strip()
    if not codigo:
        return _resposta(400, "error", "Informe o layout.")

    try:
        linhas = csvlib.contar_linhas(conteudo)
    except Exception:  # arquivo fora do formato CSV: guardamos assim mesmo
        linhas = None
    sha = hashlib.sha256(conteudo).hexdigest()
    anterior = session.exec(
        select(RHGestorRecebidoDB.id).where(RHGestorRecebidoDB.sha256 == sha).order_by(RHGestorRecebidoDB.id)
    ).first()
    registro = RHGestorRecebidoDB(
        usuario=current_user.username,
        codigo_layout=codigo[:20],
        layout=NOMES_LAYOUT.get(codigo),
        arquivo=os.path.basename(file.filename or "arquivo")[:200],
        tamanho_bytes=len(conteudo),
        linhas=linhas,
        sha256=sha,
        duplicado_de=anterior,
        conteudo=conteudo,
    )
    session.add(registro)
    session.commit()
    session.refresh(registro)
    logger.info("Solides/api/fileimport: recebido id=%s usuario=%s layout=%s bytes=%s duplicado_de=%s",
                registro.id, registro.usuario, registro.codigo_layout, registro.tamanho_bytes, anterior)
    apagar_vencidos(session)
    return _resposta(200, "success", f"Arquivo recebido pelo Grupo Astória (protocolo {registro.id}).",
                     {"Protocolo": registro.id})

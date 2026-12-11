import logging
import os
from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated, List, Optional
from urllib.parse import quote
from classes.riscozero import BRASILIA_TZ

import requests
from fastapi import APIRouter, Depends, File, HTTPException, Query, Security, UploadFile, status
from fastapi.responses import JSONResponse, Response
from sqlmodel import Session, select

from auth.Auth import User, get_current_user
from auth.database import get_session
from auth.models.rhgestor import RHGestorEnvioDB, RHGestorRecebidoDB
from classes import rhgestor_csv as csvlib
from classes import rhgestor_fortes as fortes
from routers import solides_recebimento as recebimento

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/RHGestor",
    tags=["RHGestor"],
)

SCOPE = "rhgestor:importar"
BASE_URL_PADRAO = "https://apisecure.rhgestor.com.br"
TIMEOUT = 60  # segundos
MAX_BYTES = 25 * 1024 * 1024


class Layout(str, Enum):
    colaboradores = "colaboradores"
    ferias = "ferias"
    atestados = "atestados"
    financeiro = "financeiro"


class Ambiente(str, Enum):
    teste = "teste"
    producao = "producao"


class ErroCredencial(Exception):
    """Credencial do ambiente não configurada no servidor."""


def credenciais(ambiente: str) -> tuple:
    """Lê e-mail/chave do ambiente (somente variáveis de ambiente). Levanta ErroCredencial."""
    sufixo = ambiente.upper()
    email = os.getenv(f"RHGESTOR_EMAIL_{sufixo}", "").strip()
    chave = os.getenv(f"RHGESTOR_KEY_{sufixo}", "").strip()
    if not email or not chave:
        raise ErroCredencial(
            f"Credencial do ambiente '{ambiente}' não configurada no servidor "
            f"(RHGESTOR_EMAIL_{sufixo} / RHGESTOR_KEY_{sufixo})."
        )
    return email, chave


def _credenciais(ambiente: Ambiente) -> tuple:
    try:
        return credenciais(ambiente.value)
    except ErroCredencial as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _base_url() -> str:
    return os.getenv("RHGESTOR_BASE_URL", BASE_URL_PADRAO).rstrip("/")


def _ler_arquivo(file: UploadFile) -> bytes:
    conteudo = file.file.read(MAX_BYTES + 1)
    if len(conteudo) > MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Arquivo maior que 25 MB.")
    if not conteudo:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Arquivo vazio.")
    return conteudo


def _converter(layout: Layout, conteudo: bytes) -> tuple:
    """Aplica as conversões (só colaboradores). Devolve (bytes, alteracoes)."""
    if layout != Layout.colaboradores:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="converter=true só existe para o layout 'colaboradores' (101).")
    try:
        return csvlib.converter_colaboradores(conteudo)
    except csvlib.ErroConversao as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"mensagem": "Conversão não realizada: corrija os erros abaixo.", "problemas": exc.problemas},
        )


@router.post("/Validar/{layout}", summary="Pré-valida um CSV sem enviá-lo à Sólides")
def validar_csv(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    layout: Layout,
    file: UploadFile = File(..., description="Arquivo .csv (separador ';', UTF-8)."),
    converter: bool = Query(False, description="Só colaboradores: valida o arquivo já convertido (nada é enviado nem gravado)."),
):
    """
    Confere cabeçalho, separador, UTF-8 e número de colunas. Para `colaboradores`
    (101) confere também CODIGO, datas, SEXO e tamanhos; acentos, formato de salário,
    CEP, CPF e telefone são só **alertas**. Devolve problemas com linha e campo.
    Nada é enviado à Sólides.
    """
    conteudo = _ler_arquivo(file)
    alteracoes = None
    if converter:
        conteudo, alteracoes = _converter(layout, conteudo)
    resultado = csvlib.validar(layout.value, conteudo)
    if alteracoes is not None:
        resultado["conversao"] = {"aplicada": True, "alteracoes": alteracoes}
    return resultado


class SeparadorFilhos(str, Enum):
    virgula = ","
    barra = "|"


@router.post("/Fortes/Colaboradores", summary="Gera o layout 101 a partir das exportações do Fortes (nada é enviado)")
def gerar_do_fortes(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    empregados: List[UploadFile] = File(..., description="Exportações 'Listagem de Empregados' (.csv), uma por empresa; o nome termina no código, ex.: '- 0065.csv'."),
    dependentes: Optional[List[UploadFile]] = File(None, description="Relatórios 'Listagem de Dependentes' (.xls ou .xlsx)."),
    referencia: Optional[UploadFile] = File(None, description="Layout 101 já aceito; dele vem o COD_HORARIO_TRABALHO."),
    separador_filhos: SeparadorFilhos = Query(SeparadorFilhos.barra, description="Separador entre filhos. A Sólides pede '|'."),
    ano_nascimento_filhos: bool = Query(False, description="true envia só o ano em NAS_FILHOS."),
    relatorio: bool = Query(False, description="true devolve só o resumo e as pendências (empresa/código), sem o arquivo."),
):
    """
    Monta o CSV do layout 101 (UTF-8, `;`), já com CODIGO, acentos e salários ajustados.
    Os arquivos são processados sem gravação no banco e nada é enviado à Sólides.
    Para enviar, use o CSV gerado em `Importar/colaboradores` **sem** `converter`.
    """
    def ler(f: UploadFile) -> tuple:
        return os.path.basename(f.filename or ""), _ler_arquivo(f)

    try:
        conteudo, resumo = fortes.montar_colaboradores(
            [ler(f) for f in empregados],
            [ler(f) for f in dependentes or []],
            _ler_arquivo(referencia) if referencia else None,
            separador_filhos.value,
            ano_nascimento_filhos,
        )
    except fortes.ErroFortes as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    logger.info("RHGestor Fortes usuario=%s linhas=%s", current_user.username, resumo["linhas"])
    if relatorio:
        return resumo
    nome = f"colaboradores_fortes_{date.today():%Y%m%d}.csv"
    return Response(
        content=conteudo,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{nome}"',
            "Cache-Control": "no-store",
            "X-Linhas": str(resumo["linhas"]),
        },
    )


@router.post("/Fortes/Ferias", summary="Gera o layout 202 (férias) a partir do relatório 'Férias Previstas' do Fortes (nada é enviado)")
def gerar_ferias_do_fortes(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    ferias: List[UploadFile] = File(..., description="Relatório 'Férias Previstas' (.xls ou .xlsx), um por empresa."),
    colaboradores: UploadFile = File(..., description="Layout 101 gerado na mesma data (de lá vêm código, nome, setor e função)."),
    incluir_em_andamento: bool = Query(True, description="false deixa de fora os períodos aquisitivos que ainda não terminaram."),
    relatorio: bool = Query(False, description="true devolve só o resumo e as pendências (empresa/código), sem o arquivo."),
):
    """
    Monta o CSV do layout 202 (UTF-8, `;`). `QTDE_DIAS` é o saldo a gozar ("Restam"); períodos sem saldo
    não entram. Nada é gravado nem enviado à Sólides.
    """
    try:
        conteudo, resumo = fortes.montar_ferias(
            [(os.path.basename(f.filename or ""), _ler_arquivo(f)) for f in ferias],
            _ler_arquivo(colaboradores),
            incluir_em_andamento,
        )
    except fortes.ErroFortes as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    logger.info("RHGestor Fortes Ferias usuario=%s linhas=%s", current_user.username, resumo["linhas"])
    if relatorio:
        return resumo
    return Response(
        content=conteudo,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="ferias_fortes_{date.today():%Y%m%d}.csv"',
            "Cache-Control": "no-store",
            "X-Linhas": str(resumo["linhas"]),
        },
    )


def enviar_conteudo(session: Session, usuario: str, layout: str, conteudo: bytes, nome: str, ambiente: str,
                    convertido: bool = False, credencial: Optional[tuple] = None) -> tuple:
    """Autentica na Sólides, envia o arquivo em `/api/fileimport` e grava o histórico.

    Devolve (corpo, sucesso). Levanta ErroCredencial se o ambiente não estiver configurado.
    Usado pela rota `Importar` e pelo envio dos arquivos preparados da contabilidade.
    """
    codigo_layout = csvlib.LAYOUTS[layout][0]
    email, chave = credencial or credenciais(ambiente)
    registro = RHGestorEnvioDB(
        usuario=usuario,
        layout=layout,
        codigo_layout=codigo_layout,
        ambiente=ambiente,
        arquivo=nome,
        tamanho_bytes=len(conteudo),
        linhas=csvlib.contar_linhas(conteudo),
        convertido=convertido,
    )

    http_status: Optional[int] = None
    resposta: object = None
    sucesso = False
    mensagem = None
    try:
        base = _base_url()
        auth = requests.post(f"{base}/api/auth", json={"email": email, "key": chave}, timeout=TIMEOUT)
        token = None
        corpo_auth: object = None
        try:
            corpo_auth = auth.json()
            token = ((corpo_auth or {}).get("Data") or {}).get("Token")
        except (ValueError, AttributeError):
            pass
        if auth.status_code != 200 or not token:
            http_status = auth.status_code
            detalhe = ""
            if isinstance(corpo_auth, dict):
                texto = str(corpo_auth.get("Message") or corpo_auth.get("message") or corpo_auth.get("Status") or "")
                for segredo in (email, chave):  # nunca devolve a credencial, mesmo que a Sólides a repita
                    texto = texto.replace(segredo, "***")
                detalhe = texto[:200]
            mensagem = (
                f"Falha na autenticação na API da Sólides (HTTP {auth.status_code}"
                + (f": {detalhe}" if detalhe else ", sem mensagem")
                + f"; ambiente {ambiente}). Verifique e-mail e chave configurados."
            )
            resposta = {"mensagem": mensagem}
        else:
            envio = requests.post(
                f"{base}/api/fileimport",
                headers={"Authorization": f"Bearer {token}"},
                data={"layout": codigo_layout},
                files={"file": (nome, conteudo, "text/csv")},
                timeout=TIMEOUT,
            )
            http_status = envio.status_code
            try:
                resposta = envio.json()
            except ValueError:
                resposta = {"texto": envio.text[:500]}
            if isinstance(resposta, dict):
                mensagem = resposta.get("Message") or resposta.get("message")
                status_sol = str(resposta.get("Status") or "").lower()
            else:
                status_sol = ""
            sucesso = envio.ok and status_sol == "success"
    except requests.RequestException as exc:
        mensagem = f"Erro de comunicação com a API da Sólides: {type(exc).__name__}"
        resposta = {"mensagem": mensagem}
        logger.warning("RHGestor: %s", mensagem)

    registro.http_status = http_status
    registro.sucesso = sucesso
    registro.mensagem = mensagem
    session.add(registro)
    session.commit()
    session.refresh(registro)
    logger.info("RHGestor envio id=%s usuario=%s layout=%s ambiente=%s sucesso=%s", registro.id, registro.usuario, layout, ambiente, sucesso)

    corpo = {
        "id_historico": registro.id,
        "sucesso": sucesso,
        "ambiente": ambiente,
        "layout": layout,
        "codigo_layout": codigo_layout,
        "arquivo": nome,
        "tamanho_bytes": registro.tamanho_bytes,
        "linhas": registro.linhas,
        "http_status_solides": http_status,
        "resposta_solides": resposta,
    }
    return corpo, sucesso


@router.post("/Importar/{layout}", summary="Envia um CSV à API da Sólides (RHGestor)")
def importar_csv(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    layout: Layout,
    file: UploadFile = File(..., description="Arquivo .csv a enviar, repassado sem alteração (exceto com converter=true)."),
    ambiente: Ambiente = Query(Ambiente.teste, description="'teste' (padrão) ou 'producao' (só se a credencial de produção estiver configurada)."),
    converter: bool = Query(False, description="Só colaboradores (101): aplica as conversões (CODIGO, acentos, salários) antes de enviar. Padrão: desligado."),
):
    """
    Autentica na Sólides com a credencial do ambiente escolhido (variáveis de
    ambiente do servidor) e envia o arquivo em `POST /api/fileimport`.
    A resposta da Sólides não traz contagem de linhas nem erros por linha:
    use antes `POST /RHGestor/Validar/{layout}`. Cada envio é gravado em
    `GET /RHGestor/Historico`.
    """
    email, chave = _credenciais(ambiente)  # falha cedo, antes de ler o arquivo
    conteudo = _ler_arquivo(file)
    nome = os.path.basename(file.filename or "arquivo.csv")

    alteracoes = None
    if converter:
        conteudo, alteracoes = _converter(layout, conteudo)

    corpo, sucesso = enviar_conteudo(session, current_user.username, layout.value, conteudo, nome,
                                     ambiente.value, convertido=converter, credencial=(email, chave))
    if alteracoes is not None:
        corpo["conversao"] = {"aplicada": True, "alteracoes": alteracoes}
    return JSONResponse(content=corpo, status_code=status.HTTP_200_OK if sucesso else status.HTTP_502_BAD_GATEWAY)


@router.get("/Historico", summary="Histórico de envios ao RHGestor")
def historico(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    layout: Optional[Layout] = Query(None),
    ambiente: Optional[Ambiente] = Query(None),
    sucesso: Optional[bool] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Lista os envios, do mais recente para o mais antigo."""
    consulta = select(RHGestorEnvioDB)
    if layout:
        consulta = consulta.where(RHGestorEnvioDB.layout == layout.value)
    if ambiente:
        consulta = consulta.where(RHGestorEnvioDB.ambiente == ambiente.value)
    if sucesso is not None:
        consulta = consulta.where(RHGestorEnvioDB.sucesso == sucesso)
    consulta = consulta.order_by(RHGestorEnvioDB.criado_em.desc(), RHGestorEnvioDB.id.desc()).offset(offset).limit(limit)
    return [
        {
            "id": r.id,
            "criado_em": r.criado_em.isoformat(),
            "usuario": r.usuario,
            "layout": r.layout,
            "codigo_layout": r.codigo_layout,
            "ambiente": r.ambiente,
            "arquivo": r.arquivo,
            "tamanho_bytes": r.tamanho_bytes,
            "linhas": r.linhas,
            "convertido": r.convertido,
            "http_status": r.http_status,
            "sucesso": r.sucesso,
            "mensagem": r.mensagem,
        }
        for r in session.exec(consulta).all()
    ]


# ---------------------------------------------------------------- recebidos da contabilidade

def _brasilia(momento: Optional[datetime]) -> Optional[str]:
    if momento is None:
        return None
    if momento.tzinfo is None:  # SQLite devolve sem fuso; o valor gravado é UTC
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(BRASILIA_TZ).strftime("%d/%m/%Y %H:%M")


@router.get("/Recebidos", summary="Arquivos recebidos da contabilidade em /Solides/api/fileimport")
def recebidos(
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
    limit: int = Query(50, ge=1, le=500),
):
    """Mais recentes primeiro. `disponivel` é falso quando o conteúdo já passou do prazo de retenção."""
    recebimento.apagar_vencidos(session)
    consulta = select(RHGestorRecebidoDB).order_by(RHGestorRecebidoDB.id.desc()).limit(limit)
    return [
        {
            "id": r.id,
            "recebido_em": _brasilia(r.criado_em),
            "usuario": r.usuario,
            "layout": f"{r.layout} ({r.codigo_layout})" if r.layout else r.codigo_layout,
            "arquivo": r.arquivo,
            "tamanho_kb": round(r.tamanho_bytes / 1024, 1),
            "linhas": r.linhas,
            "repetido": f"igual ao {r.duplicado_de}" if r.duplicado_de else "",
            "disponivel": r.conteudo is not None,
        }
        for r in session.exec(consulta).all()
    ]


@router.get("/Recebidos/{recebido_id}/arquivo", summary="Baixa um arquivo recebido da contabilidade")
def baixar_recebido(
    recebido_id: int,
    current_user: Annotated[User, Security(get_current_user, scopes=[SCOPE])],
    session: Annotated[Session, Depends(get_session)],
):
    r = session.get(RHGestorRecebidoDB, recebido_id)
    if r is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo não encontrado.")
    if r.conteudo is None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="O conteúdo deste arquivo já foi apagado (prazo de retenção).")
    nome = f"{r.id}_{r.arquivo}"
    logger.info("RHGestor recebido id=%s baixado por %s", r.id, current_user.username)
    return Response(
        content=r.conteudo,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"recebido_{r.id}\"; filename*=UTF-8''{quote(nome)}",
            "Cache-Control": "no-store",
            "X-Linhas": str(r.linhas) if r.linhas is not None else "",
        },
    )

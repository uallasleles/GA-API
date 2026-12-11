from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime, LargeBinary, Text
from sqlmodel import Field, SQLModel


class RHGestorEnvioDB(SQLModel, table=True):
    """Histórico de cada envio (ou tentativa) de CSV à API da Sólides/RHGestor."""
    __tablename__ = "rhgestor_envio"

    id: Optional[int] = Field(default=None, primary_key=True)
    criado_em: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    usuario: str = Field(index=True)
    layout: str
    codigo_layout: str
    ambiente: str
    arquivo: str
    tamanho_bytes: int
    linhas: Optional[int] = None
    convertido: bool = False
    http_status: Optional[int] = None
    sucesso: bool = False
    mensagem: Optional[str] = Field(default=None, sa_column=Column(Text))


class RHGestorRecebidoDB(SQLModel, table=True):
    """Arquivo recebido da contabilidade pelo endereço compatível com a Sólides (/Solides/api/fileimport).

    O conteúdo fica guardado para o RH tratar e enviar pela Central de envios; depois do prazo de
    retenção (RHGESTOR_RECEBIDOS_DIAS) o conteúdo é apagado e só o registro permanece.
    """
    __tablename__ = "rhgestor_recebido"

    id: Optional[int] = Field(default=None, primary_key=True)
    criado_em: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    usuario: str = Field(index=True)
    codigo_layout: str
    layout: Optional[str] = None  # nome do layout, quando o código é conhecido
    arquivo: str
    tamanho_bytes: int
    linhas: Optional[int] = None
    sha256: str = Field(index=True)
    duplicado_de: Optional[int] = None  # id do primeiro recebimento com o mesmo conteúdo
    conteudo: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    conteudo_apagado_em: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    tipo: Optional[str] = None  # como o arquivo foi reconhecido no preparo (ex.: solides:colaboradores)
    preparado_em: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True), index=True))


class RHGestorPreparadoDB(SQLModel, table=True):
    """Arquivo no layout da Sólides montado a partir dos recebidos da contabilidade.

    ``situacao``: pronto | bloqueado | repetido | nao_reconhecido | enviado | substituido | descartado.
    """
    __tablename__ = "rhgestor_preparado"

    id: Optional[int] = Field(default=None, primary_key=True)
    criado_em: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    preparado_por: str
    layout: str  # colaboradores | ferias | atestados | financeiro | desconhecido
    origem: str  # solides | fortes | desconhecido
    recebidos: str = "[]"  # ids dos recebidos usados, em JSON
    arquivo: str
    conteudo: Optional[bytes] = Field(default=None, sa_column=Column(LargeBinary))
    tamanho_bytes: int = 0
    linhas: Optional[int] = None
    sha256: Optional[str] = Field(default=None, index=True)
    situacao: str = Field(index=True)
    mensagem: Optional[str] = Field(default=None, sa_column=Column(Text))
    resumo: Optional[str] = Field(default=None, sa_column=Column(Text))  # JSON
    tentativas: int = 0
    envio_id: Optional[int] = None  # rhgestor_envio.id do envio que deu certo
    ambiente: Optional[str] = None
    enviado_em: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    enviado_por: Optional[str] = None
    conteudo_apagado_em: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))

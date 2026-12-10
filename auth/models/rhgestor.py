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

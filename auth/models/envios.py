from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime, Text
from sqlmodel import Field, SQLModel


def _agora():
    return datetime.now(timezone.utc)


class EnvioAgendamentoDB(SQLModel, table=True):
    """Agendamento de um processo da Central de envios (parâmetros em JSON)."""
    __tablename__ = "envio_agendamento"

    id: Optional[int] = Field(default=None, primary_key=True)
    processo_id: str = Field(index=True)
    parametros: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    recorrencia: str  # unica | diaria | semanal | mensal
    proxima_execucao: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False, index=True))
    ativo: bool = True
    criado_por: str
    criado_em: datetime = Field(default_factory=_agora, sa_column=Column(DateTime(timezone=True), nullable=False))
    ultima_execucao: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    ultimo_sucesso: Optional[bool] = None


class EnvioExecucaoDB(SQLModel, table=True):
    """Cada execução de um processo, manual ou agendada."""
    __tablename__ = "envio_execucao"

    id: Optional[int] = Field(default=None, primary_key=True)
    processo_id: str = Field(index=True)
    agendamento_id: Optional[int] = Field(default=None, index=True)
    origem: str  # manual | agendamento
    usuario: str
    inicio: datetime = Field(default_factory=_agora, sa_column=Column(DateTime(timezone=True), nullable=False, index=True))
    fim: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    sucesso: bool = False
    resumo: Optional[str] = Field(default=None, sa_column=Column(Text))
    mensagem: Optional[str] = Field(default=None, sa_column=Column(Text))

"""agendamentos e historico de execucoes da Central de envios

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "envio_agendamento",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("processo_id", sa.String(), nullable=False),
        sa.Column("parametros", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("recorrencia", sa.String(), nullable=False),
        sa.Column("proxima_execucao", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("criado_por", sa.String(), nullable=False),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ultima_execucao", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ultimo_sucesso", sa.Boolean(), nullable=True),
    )
    op.create_index(op.f("ix_envio_agendamento_processo_id"), "envio_agendamento", ["processo_id"])
    op.create_index(op.f("ix_envio_agendamento_proxima_execucao"), "envio_agendamento", ["proxima_execucao"])
    op.create_table(
        "envio_execucao",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("processo_id", sa.String(), nullable=False),
        sa.Column("agendamento_id", sa.Integer(), nullable=True),
        sa.Column("origem", sa.String(), nullable=False),
        sa.Column("usuario", sa.String(), nullable=False),
        sa.Column("inicio", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("fim", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sucesso", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("resumo", sa.Text(), nullable=True),
        sa.Column("mensagem", sa.Text(), nullable=True),
    )
    op.create_index(op.f("ix_envio_execucao_processo_id"), "envio_execucao", ["processo_id"])
    op.create_index(op.f("ix_envio_execucao_agendamento_id"), "envio_execucao", ["agendamento_id"])
    op.create_index(op.f("ix_envio_execucao_inicio"), "envio_execucao", ["inicio"])


def downgrade() -> None:
    op.drop_table("envio_execucao")
    op.drop_table("envio_agendamento")

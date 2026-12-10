"""arquivos recebidos da contabilidade pelo endereco compativel com a Solides

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rhgestor_recebido",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("usuario", sa.String(), nullable=False),
        sa.Column("codigo_layout", sa.String(), nullable=False),
        sa.Column("layout", sa.String(), nullable=True),
        sa.Column("arquivo", sa.String(), nullable=False),
        sa.Column("tamanho_bytes", sa.Integer(), nullable=False),
        sa.Column("linhas", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("duplicado_de", sa.Integer(), nullable=True),
        sa.Column("conteudo", sa.LargeBinary(), nullable=True),
        sa.Column("conteudo_apagado_em", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_rhgestor_recebido_criado_em"), "rhgestor_recebido", ["criado_em"])
    op.create_index(op.f("ix_rhgestor_recebido_usuario"), "rhgestor_recebido", ["usuario"])
    op.create_index(op.f("ix_rhgestor_recebido_sha256"), "rhgestor_recebido", ["sha256"])


def downgrade() -> None:
    op.drop_table("rhgestor_recebido")

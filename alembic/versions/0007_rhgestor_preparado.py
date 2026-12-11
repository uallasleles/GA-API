"""preparo automatico dos arquivos recebidos da contabilidade

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rhgestor_recebido", sa.Column("tipo", sa.String(), nullable=True))
    op.add_column("rhgestor_recebido", sa.Column("preparado_em", sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f("ix_rhgestor_recebido_preparado_em"), "rhgestor_recebido", ["preparado_em"])
    op.create_table(
        "rhgestor_preparado",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("preparado_por", sa.String(), nullable=False),
        sa.Column("layout", sa.String(), nullable=False),
        sa.Column("origem", sa.String(), nullable=False),
        sa.Column("recebidos", sa.String(), nullable=False, server_default="[]"),
        sa.Column("arquivo", sa.String(), nullable=False),
        sa.Column("conteudo", sa.LargeBinary(), nullable=True),
        sa.Column("tamanho_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("linhas", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(), nullable=True),
        sa.Column("situacao", sa.String(), nullable=False),
        sa.Column("mensagem", sa.Text(), nullable=True),
        sa.Column("resumo", sa.Text(), nullable=True),
        sa.Column("tentativas", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("envio_id", sa.Integer(), nullable=True),
        sa.Column("ambiente", sa.String(), nullable=True),
        sa.Column("enviado_em", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enviado_por", sa.String(), nullable=True),
        sa.Column("conteudo_apagado_em", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_rhgestor_preparado_criado_em"), "rhgestor_preparado", ["criado_em"])
    op.create_index(op.f("ix_rhgestor_preparado_sha256"), "rhgestor_preparado", ["sha256"])
    op.create_index(op.f("ix_rhgestor_preparado_situacao"), "rhgestor_preparado", ["situacao"])


def downgrade() -> None:
    op.drop_table("rhgestor_preparado")
    op.drop_index(op.f("ix_rhgestor_recebido_preparado_em"), table_name="rhgestor_recebido")
    op.drop_column("rhgestor_recebido", "preparado_em")
    op.drop_column("rhgestor_recebido", "tipo")

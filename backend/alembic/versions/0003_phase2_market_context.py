"""Phase 2: market context per underlying and trading day.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "market_context",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("context_version", sa.String(20), nullable=False),
        sa.Column("settings_version", sa.Integer, nullable=False),
        sa.Column("context", pg.JSONB, nullable=False),
        sa.Column("data_quality", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("underlying", "trading_date", name="uq_market_context_underlying"),
    )
    op.create_index("ix_market_context_trading_date", "market_context", ["trading_date"])


def downgrade() -> None:
    op.drop_table("market_context")

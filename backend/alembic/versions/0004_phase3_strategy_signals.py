"""Phase 3: strategy signals.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "strategy_signals",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("dedupe_key", sa.String(300), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("strategy_id", sa.String(10), nullable=False),
        sa.Column("strategy_ids", pg.JSONB, nullable=False),
        sa.Column("rule_versions", pg.JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("direction", sa.String(5)),
        sa.Column("candle_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("candle_number", sa.Integer, nullable=False),
        sa.Column("entry", sa.Numeric(14, 4)),
        sa.Column("stop", sa.Numeric(14, 4)),
        sa.Column("targets", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("reason_codes", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("flags", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("explanation", sa.Text, nullable=False, server_default=""),
        sa.Column("payload", pg.JSONB, nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("research", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("context_version", sa.String(20), nullable=False),
        sa.Column("settings_version", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("dedupe_key", name="uq_strategy_signals_dedupe_key"),
    )
    op.create_index("ix_strategy_signals_trading_date", "strategy_signals", ["trading_date"])
    op.create_index("ix_strategy_signals_day_underlying", "strategy_signals", ["trading_date", "underlying"])


def downgrade() -> None:
    op.drop_table("strategy_signals")

"""Phase 5: option expiry calendar, expired contract lists, backtest runs and trades.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "option_expiries",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("expiry", sa.Date, nullable=False),
        sa.Column("monthly", sa.Boolean, nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("underlying", "expiry", "provider"),
    )
    op.create_index("ix_option_expiries_underlying", "option_expiries", ["underlying"])
    op.create_index("ix_option_expiries_expiry", "option_expiries", ["expiry"])
    op.create_table(
        "expired_contract_lists",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("expiry", sa.Date, nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("symbols", pg.JSONB, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("underlying", "expiry", "provider"),
    )
    op.create_index("ix_expired_contract_lists_expiry", "expired_contract_lists", ["expiry"])
    op.create_table(
        "backtest_runs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("params", pg.JSONB, nullable=False),
        sa.Column("versions", pg.JSONB, nullable=False),
        sa.Column("coverage", pg.JSONB, nullable=False),
        sa.Column("metrics", pg.JSONB, nullable=False),
        sa.Column("assumptions", pg.JSONB, nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "backtest_trades",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", pg.UUID(as_uuid=True), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("strategy_ids", pg.JSONB, nullable=False),
        sa.Column("direction", sa.String(5), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("structure", sa.String(20)),
        sa.Column("entry_ts", sa.DateTime(timezone=True)),
        sa.Column("exit_ts", sa.DateTime(timezone=True)),
        sa.Column("exit_reason", sa.String(16)),
        sa.Column("lots", sa.Integer, nullable=False),
        sa.Column("planned_risk", sa.Numeric(14, 2)),
        sa.Column("gross_pnl", sa.Numeric(14, 2)),
        sa.Column("charges", sa.Numeric(14, 2)),
        sa.Column("net_pnl", sa.Numeric(14, 2)),
        sa.Column("r_multiple", sa.Numeric(10, 3)),
        sa.Column("reasons", pg.JSONB, nullable=False),
        sa.Column("payload", pg.JSONB, nullable=False),
    )
    op.create_index("ix_backtest_trades_run_id", "backtest_trades", ["run_id"])


def downgrade() -> None:
    op.drop_table("backtest_trades")
    op.drop_table("backtest_runs")
    op.drop_table("expired_contract_lists")
    op.drop_table("option_expiries")

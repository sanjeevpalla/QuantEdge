"""Phase 4: option setups, risk events, daily risk state.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "option_setups",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("signal_id", pg.UUID(as_uuid=True), sa.ForeignKey("strategy_signals.id"), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("structure", sa.String(20), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("valid", sa.Boolean, nullable=False),
        sa.Column("selected", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("reasons", pg.JSONB, nullable=False),
        sa.Column("expiry", sa.Date),
        sa.Column("lot_size", sa.Integer, nullable=False),
        sa.Column("entry_premium", sa.Numeric(12, 2)),
        sa.Column("stop_premium", sa.Numeric(12, 2)),
        sa.Column("risk_per_lot", sa.Numeric(14, 2)),
        sa.Column("spot", sa.Numeric(14, 2)),
        sa.Column("chain_fetched_at", sa.DateTime(timezone=True)),
        sa.Column("payload", pg.JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("signal_id", "structure"),
    )
    op.create_index("ix_option_setups_signal_id", "option_setups", ["signal_id"])
    op.create_index("ix_option_setups_trading_date", "option_setups", ["trading_date"])
    op.create_table(
        "risk_events",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("ts", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("signal_id", pg.UUID(as_uuid=True), sa.ForeignKey("strategy_signals.id")),
        sa.Column("option_setup_id", pg.UUID(as_uuid=True), sa.ForeignKey("option_setups.id")),
        sa.Column("allowed", sa.Boolean, nullable=False),
        sa.Column("lots", sa.Integer, nullable=False),
        sa.Column("risk_inr", sa.Numeric(14, 2)),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("reasons", pg.JSONB, nullable=False),
        sa.Column("remaining_daily_risk", sa.Numeric(14, 2), nullable=False),
        sa.Column("per_trade_cap", sa.Numeric(14, 2), nullable=False),
        sa.Column("details", pg.JSONB, nullable=False),
    )
    op.create_index("ix_risk_events_trading_date", "risk_events", ["trading_date"])
    op.create_index("ix_risk_events_signal_id", "risk_events", ["signal_id"])
    op.create_table(
        "daily_risk_state",
        sa.Column("trading_date", sa.Date, primary_key=True),
        sa.Column("start_capital", sa.Numeric(16, 2), nullable=False),
        sa.Column("opened_trades", sa.Integer, nullable=False, server_default="0"),
        sa.Column("realized_pnl", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("unrealized_pnl", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("charges", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("open_risk", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("capital_in_use", sa.Numeric(16, 2), nullable=False, server_default="0"),
        sa.Column("locks", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("manual_pause", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("daily_risk_state")
    op.drop_table("risk_events")
    op.drop_table("option_setups")

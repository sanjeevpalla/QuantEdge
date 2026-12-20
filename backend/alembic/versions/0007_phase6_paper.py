"""Phase 6: paper positions, orders, fills and alerts.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "paper_positions",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("signal_id", pg.UUID(as_uuid=True), sa.ForeignKey("strategy_signals.id"), nullable=False,
                  unique=True),
        sa.Column("option_setup_id", pg.UUID(as_uuid=True), sa.ForeignKey("option_setups.id"), nullable=False),
        sa.Column("risk_event_id", pg.UUID(as_uuid=True), sa.ForeignKey("risk_events.id"), nullable=False),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("strategy_ids", pg.JSONB, nullable=False),
        sa.Column("direction", sa.String(5), nullable=False),
        sa.Column("structure", sa.String(20), nullable=False),
        sa.Column("mode", sa.String(24), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("expiry", sa.Date, nullable=False),
        sa.Column("lots", sa.Integer, nullable=False),
        sa.Column("lot_size", sa.Integer, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("legs", pg.JSONB, nullable=False),
        sa.Column("stop_premium", sa.Numeric(12, 2)),
        sa.Column("target_premium", sa.Numeric(12, 2)),
        sa.Column("planned_risk", sa.Numeric(14, 2), nullable=False),
        sa.Column("capital", sa.Numeric(16, 2), nullable=False),
        sa.Column("opened_at", TS, nullable=False),
        sa.Column("closed_at", TS),
        sa.Column("exit_reason", sa.String(24)),
        sa.Column("unrealized_pnl", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("last_quotes", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("last_marked_at", TS),
        sa.Column("gross_pnl", sa.Numeric(14, 2)),
        sa.Column("charges", sa.Numeric(14, 2)),
        sa.Column("net_pnl", sa.Numeric(14, 2)),
        sa.Column("overrun", sa.Numeric(14, 2)),
        sa.Column("flags", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("payload", pg.JSONB, nullable=False, server_default="{}"),
    )
    op.create_index("ix_paper_positions_trading_date", "paper_positions", ["trading_date"])
    op.create_index("ix_paper_positions_status", "paper_positions", ["status"])
    op.create_table(
        "paper_orders",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("position_id", pg.UUID(as_uuid=True), sa.ForeignKey("paper_positions.id"), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("intent", sa.String(8), nullable=False),
        sa.Column("reason", sa.String(24), nullable=False),
        sa.Column("contract_key", sa.String(80), nullable=False),
        sa.Column("provider_symbol", sa.String(60), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_paper_orders_position_id", "paper_orders", ["position_id"])
    op.create_index("ix_paper_orders_trading_date", "paper_orders", ["trading_date"])
    op.create_table(
        "paper_fills",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("order_id", pg.UUID(as_uuid=True), sa.ForeignKey("paper_orders.id"), nullable=False),
        sa.Column("contract_key", sa.String(80), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("bid", sa.Numeric(12, 2)),
        sa.Column("ask", sa.Numeric(12, 2)),
        sa.Column("quote_ts", TS),
        sa.Column("slippage_ticks", sa.Integer, nullable=False),
        sa.Column("ts", TS, nullable=False),
        sa.Column("flags", pg.JSONB, nullable=False, server_default="[]"),
    )
    op.create_index("ix_paper_fills_order_id", "paper_fills", ["order_id"])
    op.create_table(
        "alerts",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("dedupe_key", sa.String(200), nullable=False, unique=True),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.Text),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", TS),
        sa.Column("payload", pg.JSONB, nullable=False, server_default="{}"),
    )
    op.create_index("ix_alerts_trading_date", "alerts", ["trading_date"])
    op.create_index("ix_alerts_status", "alerts", ["status"])


def downgrade() -> None:
    op.drop_table("alerts")
    op.drop_table("paper_fills")
    op.drop_table("paper_orders")
    op.drop_table("paper_positions")

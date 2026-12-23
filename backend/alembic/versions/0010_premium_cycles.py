"""Premium-breakout strategies in paper trading (spec §10.6, §13.2): one cycle per strategy and trading day, and
paper positions that belong to a cycle instead of an index signal.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "premium_cycles",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("strategy_id", sa.String(10), nullable=False),
        sa.Column("strategy_version", sa.Integer, nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False, index=True),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("expiry", sa.Date),
        sa.Column("status", sa.String(16), nullable=False, index=True),  # ACTIVE | DONE | NO_TRADE
        sa.Column("definition", JSONB, nullable=False),  # the strategy's settings when the cycle started
        sa.Column("sides", JSONB, nullable=False),  # CE / PE -> frozen contract, premium, trigger, state
        sa.Column("selected_at", sa.DateTime(timezone=True)),
        sa.Column("reasons", JSONB, nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("strategy_id", "trading_date"),
    )
    op.add_column("paper_positions", sa.Column("cycle_id", UUID(as_uuid=True), sa.ForeignKey("premium_cycles.id"),
                                               nullable=True))
    op.create_index("ix_paper_positions_cycle_id", "paper_positions", ["cycle_id"])
    for col in ("signal_id", "option_setup_id", "risk_event_id"):
        op.alter_column("paper_positions", col, nullable=True)


def downgrade() -> None:
    for col in ("signal_id", "option_setup_id", "risk_event_id"):
        op.alter_column("paper_positions", col, nullable=False)
    op.drop_index("ix_paper_positions_cycle_id", "paper_positions")
    op.drop_column("paper_positions", "cycle_id")
    op.drop_table("premium_cycles")

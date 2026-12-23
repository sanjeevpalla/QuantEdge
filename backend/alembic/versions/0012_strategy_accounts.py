"""Each strategy has its own paper account (spec v1.11): one risk row per trading day and strategy, and every
paper position names the account it uses. Rows and positions from before belong to the former single account,
"SHARED"; capital and limits move from Settings to `strategies.accounts` (read from old versions by the schema).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-23
"""
import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("daily_risk_state", sa.Column("strategy_id", sa.String(10), nullable=False,
                                                server_default="SHARED"))
    op.alter_column("daily_risk_state", "strategy_id", server_default=None)
    op.drop_constraint("pk_daily_risk_state", "daily_risk_state", type_="primary")
    op.create_primary_key("pk_daily_risk_state", "daily_risk_state", ["trading_date", "strategy_id"])

    op.add_column("paper_positions", sa.Column("account", sa.String(10), nullable=False, server_default="SHARED"))
    op.alter_column("paper_positions", "account", server_default=None)
    op.create_index("ix_paper_positions_account", "paper_positions", ["account"])


def downgrade() -> None:
    op.drop_index("ix_paper_positions_account", table_name="paper_positions")
    op.drop_column("paper_positions", "account")
    op.execute("DELETE FROM daily_risk_state WHERE strategy_id <> 'SHARED'")
    op.drop_constraint("pk_daily_risk_state", "daily_risk_state", type_="primary")
    op.drop_column("daily_risk_state", "strategy_id")
    op.create_primary_key("pk_daily_risk_state", "daily_risk_state", ["trading_date"])

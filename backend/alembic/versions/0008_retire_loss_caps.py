"""Spec v1.8: no rupee loss caps; the cap columns of risk_events become nullable.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-20
"""
import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("risk_events", "remaining_daily_risk", existing_type=sa.Numeric(14, 2), nullable=True)
    op.alter_column("risk_events", "per_trade_cap", existing_type=sa.Numeric(14, 2), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE risk_events SET remaining_daily_risk = 0 WHERE remaining_daily_risk IS NULL")
    op.execute("UPDATE risk_events SET per_trade_cap = 0 WHERE per_trade_cap IS NULL")
    op.alter_column("risk_events", "remaining_daily_risk", existing_type=sa.Numeric(14, 2), nullable=False)
    op.alter_column("risk_events", "per_trade_cap", existing_type=sa.Numeric(14, 2), nullable=False)

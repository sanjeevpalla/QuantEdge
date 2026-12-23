"""Versions of user-built strategies: every save is a new version, and each version is a strategy of its own
(id C002 for version 1, C002v2, ...). Deleting a version archives it.

Existing strategies get their saved versions back from the audit log (each create and update recorded the whole
strategy), and their live version from the strategy row when the log does not have it.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23
"""
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "custom_strategy_versions",
        sa.Column("strategy_id", sa.String(10), sa.ForeignKey("custom_strategies.id"), primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("direction", sa.String(5), nullable=False),
        sa.Column("definition", JSONB, nullable=False),
        sa.Column("archived", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("""
        INSERT INTO custom_strategy_versions (strategy_id, version, name, description, direction, definition,
                                              created_by, created_at)
        SELECT DISTINCT ON (a.new_value->>'id', (a.new_value->>'version')::int)
               a.new_value->>'id', (a.new_value->>'version')::int, a.new_value->>'name',
               COALESCE(a.new_value->>'description', ''), a.new_value->>'direction', a.new_value->'definition',
               a.actor, a.ts
        FROM audit_log a JOIN custom_strategies c ON c.id = a.new_value->>'id'
        WHERE a.entity = 'custom_strategies'
          AND a.action IN ('CUSTOM_STRATEGY_CREATED', 'CUSTOM_STRATEGY_UPDATED')
          AND a.new_value ? 'version' AND a.new_value ? 'definition'
        ORDER BY a.new_value->>'id', (a.new_value->>'version')::int, a.ts DESC
    """)
    op.execute("""
        INSERT INTO custom_strategy_versions (strategy_id, version, name, description, direction, definition,
                                              created_by, created_at)
        SELECT id, version, name, description, direction, definition, created_by, updated_at
        FROM custom_strategies
        ON CONFLICT (strategy_id, version) DO UPDATE
            SET name = EXCLUDED.name, description = EXCLUDED.description, direction = EXCLUDED.direction,
                definition = EXCLUDED.definition
    """)


def downgrade() -> None:
    op.drop_table("custom_strategy_versions")

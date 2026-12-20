"""Phase 0: instruments, broker sessions, candles, history bookkeeping, system events.

Revision ID: 0001
Revises:
Create Date: 2026-12-20
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")

    op.create_table(
        "instruments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("contract_key", sa.String(80), nullable=False),
        sa.Column("exchange", sa.String(10), nullable=False),
        sa.Column("underlying", sa.String(20), nullable=False),
        sa.Column("instrument_type", sa.String(10), nullable=False),
        sa.Column("expiry", sa.Date),
        sa.Column("strike", sa.Numeric(12, 2)),
        sa.Column("option_type", sa.String(2)),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("contract_key", name="uq_instruments_contract_key"),
    )
    op.create_index("ix_instruments_underlying", "instruments", ["underlying"])
    op.create_index("ix_instruments_expiry", "instruments", ["expiry"])

    op.create_table(
        "instrument_versions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("instrument_id", UUID, sa.ForeignKey("instruments.id"), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("provider_symbol", sa.String(60), nullable=False),
        sa.Column("provider_token", sa.String(40)),
        sa.Column("lot_size", sa.Integer, nullable=False),
        sa.Column("tick_size", sa.Numeric(10, 4), nullable=False),
        sa.Column("valid_from", sa.Date, nullable=False),
        sa.Column("valid_to", sa.Date),
        sa.UniqueConstraint("instrument_id", "provider", "valid_from", name="uq_instrument_versions_instrument_id"),
    )
    op.create_index("ix_instrument_versions_instrument_id", "instrument_versions", ["instrument_id"])
    op.create_index("ix_instrument_versions_provider_symbol", "instrument_versions", ["provider_symbol"])

    op.create_table(
        "instrument_master_snapshots",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("segment", sa.String(20), nullable=False),
        sa.Column("snapshot_date", sa.Date, nullable=False),
        sa.Column("source_url", sa.Text, nullable=False),
        sa.Column("archive_path", sa.Text, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("row_count", sa.Integer, nullable=False),
        sa.Column("relevant_rows", sa.Integer, nullable=False),
        sa.Column("fetched_at", TS, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("provider", "segment", "snapshot_date", name="uq_instrument_master_snapshots_provider"),
    )

    op.create_table(
        "broker_sessions",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("access_token_enc", sa.LargeBinary, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("issued_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
    )
    op.create_index("ix_broker_sessions_provider", "broker_sessions", ["provider"])

    op.create_table(
        "candles",
        sa.Column("instrument_id", UUID, sa.ForeignKey("instruments.id"), nullable=False),
        sa.Column("timeframe", sa.String(4), nullable=False),
        sa.Column("ts", TS, nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("open", sa.Numeric(14, 4), nullable=False),
        sa.Column("high", sa.Numeric(14, 4), nullable=False),
        sa.Column("low", sa.Numeric(14, 4), nullable=False),
        sa.Column("close", sa.Numeric(14, 4), nullable=False),
        sa.Column("volume", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("open_interest", sa.BigInteger),
        sa.Column("is_final", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.PrimaryKeyConstraint("instrument_id", "timeframe", "ts", "source", name="pk_candles"),
    )
    op.create_index("ix_candles_trading_date", "candles", ["trading_date"])

    op.create_table(
        "data_coverage",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("instrument_id", UUID, sa.ForeignKey("instruments.id"), nullable=False),
        sa.Column("timeframe", sa.String(4), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("candle_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("expected_candle_count", sa.Integer, nullable=False),
        sa.Column("first_ts", TS),
        sa.Column("last_ts", TS),
        sa.Column("fetched_at", TS, nullable=False),
        sa.Column("request_ref", sa.String(80)),
        sa.Column("raw_archive_path", sa.Text),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("retry_after", TS),
        sa.Column("error", sa.Text),
        sa.UniqueConstraint("provider", "instrument_id", "timeframe", "trading_date",
                            name="uq_data_coverage_provider"),
    )
    op.create_index("ix_data_coverage_instrument_id", "data_coverage", ["instrument_id"])
    op.create_index("ix_data_coverage_trading_date", "data_coverage", ["trading_date"])

    op.create_table(
        "data_reconciliations",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("instrument_id", UUID, sa.ForeignKey("instruments.id"), nullable=False),
        sa.Column("timeframe", sa.String(4), nullable=False),
        sa.Column("trading_date", sa.Date, nullable=False),
        sa.Column("canonical_provider", sa.String(20)),
        sa.Column("method", sa.String(20), nullable=False),
        sa.Column("compared_providers", pg.JSONB, nullable=False, server_default="[]"),
        sa.Column("max_close_diff_pct", sa.Numeric(8, 4)),
        sa.Column("mismatched_candles", sa.Integer),
        sa.Column("interval_sources", pg.JSONB),
        sa.Column("rule_version", sa.String(20), nullable=False),
        sa.Column("decided_at", TS, nullable=False),
        sa.Column("notes", sa.Text),
        sa.UniqueConstraint("instrument_id", "timeframe", "trading_date",
                            name="uq_data_reconciliations_instrument_id"),
    )
    op.create_index("ix_data_reconciliations_instrument_id", "data_reconciliations", ["instrument_id"])

    op.create_table(
        "system_events",
        sa.Column("id", UUID, nullable=False),
        sa.Column("ts", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("details", pg.JSONB),
        sa.PrimaryKeyConstraint("id", "ts", name="pk_system_events"),
    )
    op.create_index("ix_system_events_event_type", "system_events", ["event_type"])

    # TimescaleDB policies (spec §16.1)
    op.execute("SELECT create_hypertable('candles', 'ts', chunk_time_interval => INTERVAL '7 days')")
    op.execute(
        "ALTER TABLE candles SET (timescaledb.compress, "
        "timescaledb.compress_segmentby = 'instrument_id, timeframe, source', "
        "timescaledb.compress_orderby = 'ts')"
    )
    op.execute("SELECT add_compression_policy('candles', INTERVAL '14 days')")
    # candles: no retention policy, kept indefinitely for backtests.

    op.execute("SELECT create_hypertable('system_events', 'ts', chunk_time_interval => INTERVAL '7 days')")
    op.execute("ALTER TABLE system_events SET (timescaledb.compress, timescaledb.compress_orderby = 'ts')")
    op.execute("SELECT add_compression_policy('system_events', INTERVAL '30 days')")
    op.execute("SELECT add_retention_policy('system_events', INTERVAL '180 days')")


def downgrade() -> None:
    for table in ("system_events", "data_reconciliations", "data_coverage", "candles", "broker_sessions",
                  "instrument_master_snapshots", "instrument_versions", "instruments"):
        op.drop_table(table)

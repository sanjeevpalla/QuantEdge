"""Phase 0 tables: instruments, broker sessions, candles and history bookkeeping (spec §16, §16.1).

Timestamps are UTC; the exchange trading date is stored in its own column.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Instrument(Base):
    """Stable contract identity. `contract_key` never depends on a reusable provider token."""

    __tablename__ = "instruments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    contract_key: Mapped[str] = mapped_column(String(80), unique=True)
    exchange: Mapped[str] = mapped_column(String(10))
    underlying: Mapped[str] = mapped_column(String(20), index=True)
    instrument_type: Mapped[str] = mapped_column(String(10))  # INDEX | FUT | OPT
    expiry: Mapped[date | None] = mapped_column(Date, index=True)
    strike: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    option_type: Mapped[str | None] = mapped_column(String(2))  # CE | PE
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InstrumentVersion(Base):
    """Attributes that can change over a contract's life (lot size, tick, provider symbol/token)."""

    __tablename__ = "instrument_versions"
    __table_args__ = (UniqueConstraint("instrument_id", "provider", "valid_from"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    provider_symbol: Mapped[str] = mapped_column(String(60), index=True)
    provider_token: Mapped[str | None] = mapped_column(String(40))
    lot_size: Mapped[int] = mapped_column(Integer)
    tick_size: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)  # null = still current


class InstrumentMasterSnapshot(Base):
    """One row per archived symbol-master file (spec §7.3: archive daily)."""

    __tablename__ = "instrument_master_snapshots"
    __table_args__ = (UniqueConstraint("provider", "segment", "snapshot_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(20))
    segment: Mapped[str] = mapped_column(String(20))
    snapshot_date: Mapped[date] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(Text)
    archive_path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer)
    relevant_rows: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrokerSession(Base):
    __tablename__ = "broker_sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(20), index=True)
    access_token_enc: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(20))  # ACTIVE | EXPIRED | REVOKED
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Candle(Base):
    """Hypertable on `ts`. One row per provider (spec §16.1)."""

    __tablename__ = "candles"

    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(4), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    source: Mapped[str] = mapped_column(String(20), primary_key=True)
    trading_date: Mapped[date] = mapped_column(Date)
    open: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    high: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    low: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    close: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    volume: Mapped[int] = mapped_column(BigInteger, default=0)
    open_interest: Mapped[int | None] = mapped_column(BigInteger)
    is_final: Mapped[bool] = mapped_column(default=True)


class DataCoverage(Base):
    __tablename__ = "data_coverage"
    __table_args__ = (UniqueConstraint("provider", "instrument_id", "timeframe", "trading_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String(20))
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"), index=True)
    timeframe: Mapped[str] = mapped_column(String(4))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(16))  # COMPLETE|PARTIAL|EMPTY|NOT_AVAILABLE|FAILED
    candle_count: Mapped[int] = mapped_column(Integer, default=0)
    expected_candle_count: Mapped[int] = mapped_column(Integer)
    first_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    request_ref: Mapped[str | None] = mapped_column(String(80))
    raw_archive_path: Mapped[str | None] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    retry_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class DataReconciliation(Base):
    __tablename__ = "data_reconciliations"
    __table_args__ = (UniqueConstraint("instrument_id", "timeframe", "trading_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"), index=True)
    timeframe: Mapped[str] = mapped_column(String(4))
    trading_date: Mapped[date] = mapped_column(Date)
    canonical_provider: Mapped[str | None] = mapped_column(String(20))
    method: Mapped[str] = mapped_column(String(20))  # SINGLE_SOURCE|PREFERRED_ORDER|CROSS_CHECKED|MERGED|CONFLICT
    compared_providers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    max_close_diff_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    mismatched_candles: Mapped[int | None] = mapped_column(Integer)
    interval_sources: Mapped[dict | None] = mapped_column(JSONB)
    rule_version: Mapped[str] = mapped_column(String(20))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)


class SystemEvent(Base):
    """Hypertable on `ts`; the primary key includes `ts` as TimescaleDB requires."""

    __tablename__ = "system_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True, server_default=func.now())
    event_type: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(10))  # INFO | WARN | ERROR
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)


Index("ix_candles_trading_date", Candle.trading_date)


class AppUser(Base):
    """The single dashboard owner (created with `python -m app.cli create-owner`)."""

    __tablename__ = "app_users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppSettings(Base):
    """Versioned configuration. Exactly one row is active; older versions are kept."""

    __tablename__ = "app_settings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    config: Mapped[dict] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(default=False)
    created_by: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Append-only: a database trigger rejects UPDATE and DELETE (spec §14.3, §17)."""

    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(40), index=True)
    entity: Mapped[str] = mapped_column(String(60))
    old_value: Mapped[dict | None] = mapped_column(JSONB)
    new_value: Mapped[dict | None] = mapped_column(JSONB)
    details: Mapped[dict | None] = mapped_column(JSONB)


class MarketContext(Base):
    """Pre-market context per underlying and trading day (spec §8.3). Recomputed in place when re-run."""

    __tablename__ = "market_context"
    __table_args__ = (UniqueConstraint("underlying", "trading_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    underlying: Mapped[str] = mapped_column(String(20))
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    context_version: Mapped[str] = mapped_column(String(20))
    settings_version: Mapped[int] = mapped_column(Integer)
    context: Mapped[dict] = mapped_column(JSONB)
    data_quality: Mapped[list[str]] = mapped_column(JSONB, default=list)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StrategySignal(Base):
    """A strategy trigger (spec §9, §9.1): CONFIRMED, REJECTED (a check failed) or SUPPRESSED (engine rule).
    One row per dedupe key; re-running a day never duplicates a signal."""

    __tablename__ = "strategy_signals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(300), unique=True)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(20))
    strategy_id: Mapped[str] = mapped_column(String(10))  # primary strategy
    strategy_ids: Mapped[list[str]] = mapped_column(JSONB)
    rule_versions: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    direction: Mapped[str | None] = mapped_column(String(5), nullable=True)
    candle_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    candle_number: Mapped[int] = mapped_column(Integer)
    entry: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    stop: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    targets: Mapped[list] = mapped_column(JSONB, default=list)
    reason_codes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    flags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    explanation: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSONB)  # full evaluation(s), for audit and replay comparison
    mode: Mapped[str] = mapped_column(String(10))  # REPLAY | LIVE
    research: Mapped[bool] = mapped_column(default=False)
    context_version: Mapped[str] = mapped_column(String(20))
    settings_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OptionSetupRow(Base):
    """An option structure built for a confirmed signal (spec §10.1, §16 `option_setups`): legs, premiums,
    per-lot risk and why it is or is not tradable. Prices are the quotes seen at build time."""

    __tablename__ = "option_setups"
    __table_args__ = (UniqueConstraint("signal_id", "structure"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    signal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("strategy_signals.id"), index=True)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(20))
    structure: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(24))
    valid: Mapped[bool] = mapped_column()
    selected: Mapped[bool] = mapped_column(default=False)  # the setup the risk engine allowed, if any
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    lot_size: Mapped[int] = mapped_column(Integer, default=0)
    entry_premium: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    stop_premium: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    risk_per_lot: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    spot: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    chain_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB)  # OptionSetup.as_dict(): legs, pricing, charges, liquidity
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RiskEvent(Base):
    """Every risk-engine decision (spec §11, §16 `risk_events`): allowed or rejected, lots, remaining budget."""

    __tablename__ = "risk_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    signal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("strategy_signals.id"), nullable=True,
                                                        index=True)
    option_setup_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("option_setups.id"), nullable=True)
    allowed: Mapped[bool] = mapped_column()
    lots: Mapped[int] = mapped_column(Integer, default=0)
    risk_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    state: Mapped[str] = mapped_column(String(24))
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Retired in spec v1.8 (no rupee caps); kept for decisions recorded before the change.
    remaining_daily_risk: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    per_trade_cap: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB)


class DailyRiskState(Base):
    """One row per trading day and strategy account (spec §16 `daily_risk_state`; per strategy since v1.11,
    migration 0012). Rows from before carry the account "SHARED" (the former single paper account)."""

    __tablename__ = "daily_risk_state"

    trading_date: Mapped[date] = mapped_column(Date, primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    start_capital: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    opened_trades: Mapped[int] = mapped_column(Integer, default=0)
    realized_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    charges: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    open_risk: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    capital_in_use: Mapped[Decimal] = mapped_column(Numeric(16, 2), default=0)
    locks: Mapped[list[str]] = mapped_column(JSONB, default=list)
    manual_pause: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class OptionExpiry(Base):
    """Listed option expiries per underlying, from the provider's expiry calendar (spec §12.3: use the
    contract master as of the historical date). `monthly` = also a futures expiry."""

    __tablename__ = "option_expiries"
    __table_args__ = (UniqueConstraint("underlying", "expiry", "provider"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    underlying: Mapped[str] = mapped_column(String(20), index=True)
    expiry: Mapped[date] = mapped_column(Date, index=True)
    monthly: Mapped[bool] = mapped_column()
    provider: Mapped[str] = mapped_column(String(20))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ExpiredContractList(Base):
    """Every option symbol listed for one expiry, as the provider reports it (no survivorship bias)."""

    __tablename__ = "expired_contract_lists"
    __table_args__ = (UniqueConstraint("underlying", "expiry", "provider"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    underlying: Mapped[str] = mapped_column(String(20))
    expiry: Mapped[date] = mapped_column(Date, index=True)
    provider: Mapped[str] = mapped_column(String(20))
    symbols: Mapped[list[str]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BacktestRun(Base):
    """One backtest (spec §12, §16 `backtest_runs`): inputs, versions, data coverage, metrics and status."""

    __tablename__ = "backtest_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))  # QUEUED | RUNNING | DONE | FAILED
    mode: Mapped[str] = mapped_column(String(32))  # OPTIONS | UNDERLYING_SIGNAL_BACKTEST
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    params: Mapped[dict] = mapped_column(JSONB)
    versions: Mapped[dict] = mapped_column(JSONB, default=dict)  # code, rules, charges, context, settings
    coverage: Mapped[dict] = mapped_column(JSONB, default=dict)
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    assumptions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BacktestTrade(Base):
    """A simulated trade or a rejected confirmed signal of one run (spec §16 `backtest_trades`)."""

    __tablename__ = "backtest_trades"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    trading_date: Mapped[date] = mapped_column(Date)
    underlying: Mapped[str] = mapped_column(String(20))
    strategy_ids: Mapped[list[str]] = mapped_column(JSONB)
    direction: Mapped[str] = mapped_column(String(5))
    outcome: Mapped[str] = mapped_column(String(16))  # TRADE | REJECTED
    structure: Mapped[str | None] = mapped_column(String(20))
    entry_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_reason: Mapped[str | None] = mapped_column(String(16))
    lots: Mapped[int] = mapped_column(Integer, default=0)
    planned_risk: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    gross_pnl: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    charges: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    net_pnl: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    r_multiple: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    payload: Mapped[dict] = mapped_column(JSONB)  # legs, fills, costs, data sources (reconciliation ids)


class PaperPosition(Base):
    """A simulated position (spec §13, §16 `paper_positions`). Never a broker position."""

    __tablename__ = "paper_positions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    # An index-signal position has a signal, setup and risk event; a premium-breakout position has a cycle.
    signal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("strategy_signals.id"), unique=True)
    option_setup_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("option_setups.id"))
    risk_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("risk_events.id"))
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("premium_cycles.id"), index=True)
    account: Mapped[str] = mapped_column(String(10), index=True)  # the strategy whose paper account it uses
    underlying: Mapped[str] = mapped_column(String(20))
    strategy_ids: Mapped[list[str]] = mapped_column(JSONB)
    direction: Mapped[str] = mapped_column(String(5))
    structure: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(8), index=True)  # OPEN | CLOSED
    expiry: Mapped[date] = mapped_column(Date)
    lots: Mapped[int] = mapped_column(Integer)
    lot_size: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    legs: Mapped[list[dict]] = mapped_column(JSONB)  # contract_key, symbol, side, strike, option_type, tick, entry
    stop_premium: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    target_premium: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    planned_risk: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    capital: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_reason: Mapped[str | None] = mapped_column(String(24))
    unrealized_pnl: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    last_quotes: Mapped[dict] = mapped_column(JSONB, default=dict)  # contract_key -> bid, ask, quote_ts
    last_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gross_pnl: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    charges: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    net_pnl: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    overrun: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    flags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)


class PremiumCycle(Base):
    """One premium-breakout strategy's day (spec §13.2): the contracts frozen at the selection time, their
    triggers and state, and the stop count. All state is here, so a restarted worker carries on."""

    __tablename__ = "premium_cycles"
    __table_args__ = (UniqueConstraint("strategy_id", "trading_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    strategy_id: Mapped[str] = mapped_column(String(10))
    strategy_version: Mapped[int] = mapped_column(Integer)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(20))
    expiry: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), index=True)  # ACTIVE | DONE | NO_TRADE
    definition: Mapped[dict] = mapped_column(JSONB)
    sides: Mapped[dict] = mapped_column(JSONB)
    selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaperOrder(Base):
    """A simulated order intent (spec §16 `paper_orders`). Not a broker order; nothing is sent anywhere."""

    __tablename__ = "paper_orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    position_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper_positions.id"), index=True)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    intent: Mapped[str] = mapped_column(String(8))  # ENTRY | EXIT
    reason: Mapped[str] = mapped_column(String(24))
    contract_key: Mapped[str] = mapped_column(String(80))
    provider_symbol: Mapped[str] = mapped_column(String(60))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))  # FILLED
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PaperFill(Base):
    """Simulated fill with the quote it was taken from (spec §16 `paper_fills`)."""

    __tablename__ = "paper_fills"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("paper_orders.id"), index=True)
    contract_key: Mapped[str] = mapped_column(String(80))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    bid: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    ask: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    quote_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    slippage_ticks: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    flags: Mapped[list[str]] = mapped_column(JSONB, default=list)


class Alert(Base):
    """A notification and its delivery status (spec §14.1, §16 `alerts`). One row per dedupe key."""

    __tablename__ = "alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    trading_date: Mapped[date] = mapped_column(Date, index=True)
    kind: Mapped[str] = mapped_column(String(24))
    channel: Mapped[str] = mapped_column(String(12))  # TELEGRAM
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), index=True)  # PENDING | SENT | FAILED | SKIPPED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)


class CustomStrategy(Base):
    """A user-built strategy (strategy builder). `definition` is validated by app.strategies.custom.Definition;
    every save bumps `version`, which is part of each signal's dedupe key. Deleting archives the row."""

    __tablename__ = "custom_strategies"

    id: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    direction: Mapped[str] = mapped_column(String(5))
    version: Mapped[int] = mapped_column(Integer, default=1)
    definition: Mapped[dict] = mapped_column(JSONB)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomStrategyVersion(Base):
    """Every saved version of a user-built strategy (migration 0011). Each version is a strategy of its own, with the
    id C002 (version 1) or C002v<version>; the strategy row holds the latest version number. Deleting a version
    archives it."""

    __tablename__ = "custom_strategy_versions"

    strategy_id: Mapped[str] = mapped_column(ForeignKey("custom_strategies.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    direction: Mapped[str] = mapped_column(String(5))
    definition: Mapped[dict] = mapped_column(JSONB)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def id(self) -> str:
        """The version's strategy id (same rule as app.strategies.custom.version_id)."""
        return self.strategy_id if self.version == 1 else f"{self.strategy_id}v{self.version}"

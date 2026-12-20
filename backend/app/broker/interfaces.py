"""Broker data interfaces (spec §7.5). V1 has no order-placement method on purpose."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class InstrumentSpec:
    contract_key: str
    exchange: str
    underlying: str
    instrument_type: str  # INDEX | FUT | OPT
    provider_symbol: str
    provider_token: str | None
    lot_size: int
    tick_size: Decimal
    expiry: date | None = None
    strike: Decimal | None = None
    option_type: str | None = None


@dataclass(frozen=True)
class RawCandle:
    ts: datetime  # UTC, candle open time
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    open_interest: int | None = None


@dataclass
class HistoryResult:
    """One provider response. `status` is ok | no_data | error, as the provider reported it."""

    provider: str
    symbol: str
    timeframe: str
    status: str
    candles: list[RawCandle] = field(default_factory=list)
    raw: dict | None = None
    error: str | None = None


class BrokerDataAdapter(Protocol):
    provider: str

    def get_history(self, symbol: str, timeframe: str, start: date, end: date) -> HistoryResult: ...


class HistoricalOptionsDataAdapter(Protocol):
    provider: str

    def get_contract_history(self, symbol: str, timeframe: str, start: date, end: date) -> HistoryResult: ...

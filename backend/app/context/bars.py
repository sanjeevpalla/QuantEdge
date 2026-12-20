"""Bar types and aggregation. Candle timestamps are bar start times in UTC (spec §8.1).

Daily, weekly and monthly bars are aggregated from 5-minute session candles (09:15-15:30 IST), so historical
and live context use exactly the same inputs.
"""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.core.clock import IST, SESSION_CLOSE, SESSION_OPEN


@dataclass(frozen=True)
class Bar:
    ts: datetime  # bar start, timezone-aware
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    @property
    def body_low(self) -> Decimal:
        return min(self.open, self.close)

    @property
    def body_high(self) -> Decimal:
        return max(self.open, self.close)


@dataclass(frozen=True)
class DailyBar:
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


def in_session(ts: datetime) -> bool:
    t = ts.astimezone(IST).time()
    return SESSION_OPEN <= t < SESSION_CLOSE


def session_date(ts: datetime) -> date:
    return ts.astimezone(IST).date()


def candle_number(ts: datetime, minutes: int = 5) -> int:
    """Candle n of the session; the 09:15 candle is 1."""
    local = ts.astimezone(IST)
    start = datetime.combine(local.date(), SESSION_OPEN, tzinfo=IST)
    return int((local - start) / timedelta(minutes=minutes)) + 1


def bar_end(ts: datetime, minutes: int = 5) -> datetime:
    return ts + timedelta(minutes=minutes)


def floor_to_bar(ts: datetime, minutes: int = 5) -> datetime:
    """Start of the session-aligned bar containing ts (aligned to 09:15 IST)."""
    local = ts.astimezone(IST)
    start = datetime.combine(local.date(), SESSION_OPEN, tzinfo=IST)
    n = int((local - start) / timedelta(minutes=minutes))
    return start + timedelta(minutes=minutes * n)


def group_by_session(bars: list[Bar]) -> "OrderedDict[date, list[Bar]]":
    out: OrderedDict[date, list[Bar]] = OrderedDict()
    for b in sorted(bars, key=lambda b: b.ts):
        if in_session(b.ts):
            out.setdefault(session_date(b.ts), []).append(b)
    return out


def to_daily(bars: list[Bar]) -> list[DailyBar]:
    return [_aggregate(d, day) for d, day in group_by_session(bars).items()]


def _aggregate(key: date, bars: list) -> DailyBar:
    return DailyBar(key, bars[0].open, max(b.high for b in bars), min(b.low for b in bars), bars[-1].close)


def to_weekly(daily: list[DailyBar]) -> list[DailyBar]:
    """Weekly bars keyed by the Monday of the ISO week."""
    groups: OrderedDict[date, list[DailyBar]] = OrderedDict()
    for d in daily:
        groups.setdefault(d.trading_date - timedelta(days=d.trading_date.weekday()), []).append(d)
    return [_aggregate(k, v) for k, v in groups.items()]


def to_monthly(daily: list[DailyBar]) -> list[DailyBar]:
    groups: OrderedDict[date, list[DailyBar]] = OrderedDict()
    for d in daily:
        groups.setdefault(d.trading_date.replace(day=1), []).append(d)
    return [_aggregate(k, v) for k, v in groups.items()]


def session_bounds(d: date) -> tuple[datetime, datetime]:
    return datetime.combine(d, SESSION_OPEN, tzinfo=IST), datetime.combine(d, SESSION_CLOSE, tzinfo=IST)


__all__ = ["Bar", "DailyBar", "time"]

"""Coverage rules for downloaded history (spec §16.1). Pure functions, no I/O."""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.broker.interfaces import HistoryResult, RawCandle
from app.core.clock import expected_session_candles, in_regular_session, ist_trading_date

COMPLETE, PARTIAL, EMPTY, NOT_AVAILABLE, FAILED = "COMPLETE", "PARTIAL", "EMPTY", "NOT_AVAILABLE", "FAILED"
FINAL_STATUSES = {COMPLETE, NOT_AVAILABLE}  # not re-requested unless forced
RETRY_BACKOFF = {EMPTY: timedelta(days=1), FAILED: timedelta(minutes=30)}
TIMEFRAME_MINUTES = {"1m": 1, "5m": 5, "15m": 15}


@dataclass(frozen=True)
class CoverageState:
    status: str
    retry_after: datetime | None


@dataclass(frozen=True)
class DayCoverage:
    trading_date: date
    status: str
    candles: list[RawCandle]
    expected: int
    content_hash: str | None
    retry_after: datetime | None
    error: str | None = None


def expected_candles(timeframe: str) -> int:
    if timeframe == "1d":
        return 1
    return expected_session_candles(TIMEFRAME_MINUTES[timeframe])


def needs_fetch(existing: CoverageState | None, now: datetime, force: bool = False) -> bool:
    if force or existing is None:
        return True
    if existing.status in FINAL_STATUSES:
        return False
    if existing.status == PARTIAL:
        return True
    return existing.retry_after is None or existing.retry_after <= now


def days_to_fetch(days: list[date], existing: dict[date, CoverageState], now: datetime,
                  force: bool = False) -> list[date]:
    return [d for d in days if needs_fetch(existing.get(d), now, force)]


def contiguous_runs(days: list[date], max_len: int) -> list[list[date]]:
    """Split sorted days into runs with no gap longer than a weekend, each at most `max_len` calendar days."""
    runs: list[list[date]] = []
    for d in sorted(days):
        if runs and (d - runs[-1][-1]).days <= 3 and (d - runs[-1][0]).days < max_len:
            runs[-1].append(d)
        else:
            runs.append([d])
    return runs


def content_hash(candles: list[RawCandle]) -> str:
    rows = [[c.ts.isoformat(), str(c.open), str(c.high), str(c.low), str(c.close), c.volume, c.open_interest]
            for c in sorted(candles, key=lambda c: c.ts)]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def is_not_available(result: HistoryResult) -> bool:
    """Provider says it has no data for this contract or range (not a transient failure)."""
    text = (result.error or "").lower()
    return "not available" in text or "no data" in text


def split_by_day(result: HistoryResult, requested_days: list[date], now: datetime) -> list[DayCoverage]:
    """Classify each requested trading day from one provider response."""
    expected = expected_candles(result.timeframe)
    if result.status == "error":
        status = NOT_AVAILABLE if is_not_available(result) else FAILED
        retry = None if status == NOT_AVAILABLE else now + RETRY_BACKOFF[FAILED]
        return [DayCoverage(d, status, [], expected, None, retry, result.error) for d in requested_days]

    by_day: dict[date, list[RawCandle]] = defaultdict(list)
    for c in result.candles:
        by_day[ist_trading_date(c.ts)].append(c)

    last_day_with_data = max(by_day) if by_day else None
    out = []
    for d in requested_days:
        candles = sorted(by_day.get(d, []), key=lambda c: c.ts)
        if not candles:
            if last_day_with_data and d < last_day_with_data:
                # Later days in the same response have data: no session that day (exchange holiday). Final.
                out.append(DayCoverage(d, NOT_AVAILABLE, [], expected, None, None, "NO_SESSION"))
            else:
                out.append(DayCoverage(d, EMPTY, [], expected, None, now + RETRY_BACKOFF[EMPTY]))
            continue
        # Only regular-session bars count: post-15:30 bars must not mask missing session bars.
        in_session = sum(1 for c in candles if in_regular_session(c.ts))
        status = COMPLETE if in_session >= expected else PARTIAL
        out.append(DayCoverage(d, status, candles, expected, content_hash(candles), None))
    return out

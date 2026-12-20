from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.broker.interfaces import HistoryResult, RawCandle
from app.core.clock import IST
from app.market_data.coverage import (
    COMPLETE,
    EMPTY,
    FAILED,
    NOT_AVAILABLE,
    PARTIAL,
    CoverageState,
    content_hash,
    days_to_fetch,
    expected_candles,
    needs_fetch,
    split_by_day,
)

NOW = datetime(2026, 12, 20, 6, 0, tzinfo=UTC)


def _candles(day: date, n: int) -> list[RawCandle]:
    start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST).astimezone(UTC)
    return [RawCandle(start + timedelta(minutes=5 * i), Decimal(100), Decimal(101), Decimal(99), Decimal(100), 10)
            for i in range(n)]


def test_expected_candles():
    assert expected_candles("5m") == 75
    assert expected_candles("1m") == 375
    assert expected_candles("1d") == 1


def test_complete_and_not_available_are_not_refetched():
    assert not needs_fetch(CoverageState(COMPLETE, None), NOW)
    assert not needs_fetch(CoverageState(NOT_AVAILABLE, None), NOW)
    assert needs_fetch(CoverageState(COMPLETE, None), NOW, force=True)


def test_partial_is_refetched_and_backoff_respected():
    assert needs_fetch(CoverageState(PARTIAL, None), NOW)
    assert not needs_fetch(CoverageState(EMPTY, NOW + timedelta(hours=1)), NOW)
    assert needs_fetch(CoverageState(FAILED, NOW - timedelta(minutes=1)), NOW)
    assert needs_fetch(None, NOW)


def test_days_to_fetch_skips_complete_days():
    d1, d2, d3 = date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)
    existing = {d1: CoverageState(COMPLETE, None), d2: CoverageState(PARTIAL, None)}
    assert days_to_fetch([d1, d2, d3], existing, NOW) == [d2, d3]


def test_split_by_day_classifies_each_day():
    d1, d2, d3 = date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)
    result = HistoryResult("FYERS", "NSE:NIFTY50-INDEX", "5m", "ok", candles=_candles(d1, 75) + _candles(d2, 40))
    days = {d.trading_date: d for d in split_by_day(result, [d1, d2, d3], NOW)}
    assert days[d1].status == COMPLETE and len(days[d1].candles) == 75
    assert days[d2].status == PARTIAL and days[d2].content_hash
    assert days[d3].status == EMPTY and days[d3].retry_after == NOW + timedelta(days=1)


def test_errors_split_into_failed_or_not_available():
    d = date(2026, 12, 15)
    failed = split_by_day(HistoryResult("FYERS", "X", "5m", "error", error="timeout"), [d], NOW)[0]
    assert failed.status == FAILED and failed.retry_after is not None
    na = split_by_day(HistoryResult("FYERS", "X", "5m", "error", error="Data not available"), [d], NOW)[0]
    assert na.status == NOT_AVAILABLE and na.retry_after is None


def test_content_hash_is_order_independent_and_detects_revisions():
    c = _candles(date(2026, 12, 15), 3)
    assert content_hash(c) == content_hash(list(reversed(c)))
    revised = [*c[:2], RawCandle(c[2].ts, Decimal(100), Decimal(102), Decimal(99), Decimal(100), 10)]
    assert content_hash(c) != content_hash(revised)

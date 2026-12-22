"""Chart timeframes built from stored candles (app.market_data.resample)."""

from datetime import datetime, timedelta
from decimal import Decimal as D

from app.context.bars import Bar
from app.core.clock import IST
from app.market_data.resample import bucket_start, resample


def bar(h, m, o, hi, lo, c, day=22):
    return Bar(datetime(2026, 12, day, h, m, tzinfo=IST), D(o), D(hi), D(lo), D(c))


def test_buckets_start_at_the_session_open():
    t = datetime(2026, 12, 22, 10, 20, tzinfo=IST)
    assert bucket_start(t, 15) == datetime(2026, 12, 22, 10, 15, tzinfo=IST)
    assert bucket_start(t, 60) == datetime(2026, 12, 22, 10, 15, tzinfo=IST)  # hours run 09:15, 10:15, ...
    assert bucket_start(datetime(2026, 12, 22, 10, 14, tzinfo=IST), 60) == datetime(2026, 12, 22, 9, 15, tzinfo=IST)
    assert bucket_start(datetime(2026, 12, 22, 13, 10, tzinfo=IST), 240) == datetime(2026, 12, 22, 9, 15, tzinfo=IST)
    assert bucket_start(datetime(2026, 12, 22, 15, 25, tzinfo=IST), 240) == datetime(2026, 12, 22, 13, 15, tzinfo=IST)
    assert bucket_start(t, 0) == datetime(2026, 12, 22, 9, 15, tzinfo=IST)


def test_resample_combines_ohlc_and_keeps_gaps():
    bars = [bar(9, 15, 100, 105, 99, 104), bar(9, 20, 104, 108, 103, 107), bar(9, 25, 107, 107, 101, 102),
            bar(9, 45, 102, 103, 100, 101)]  # 09:30-09:40 missing
    out = resample(bars, "15m")
    assert [(b.ts.astimezone(IST).strftime("%H:%M"), b.open, b.high, b.low, b.close) for b in out] == [
        ("09:15", D(100), D(108), D(99), D(102)), ("09:45", D(102), D(103), D(100), D(101))]


def test_daily_bars_are_one_per_trading_date():
    bars = [bar(9, 15, 100, 101, 99, 100), bar(15, 25, 100, 110, 95, 109),
            bar(9, 15, 109, 112, 108, 111, day=23)]
    out = resample(bars, "1D")
    assert [(b.trading_date.day, b.open, b.high, b.low, b.close) for b in out] == [
        (22, D(100), D(110), D(95), D(109)), (23, D(109), D(112), D(108), D(111))]
    assert out[1].ts - out[0].ts == timedelta(days=1)


def test_bars_after_the_close_are_left_out():
    out = resample([bar(15, 25, 100, 101, 99, 100), bar(15, 39, 100, 100, 90, 90)], "5m")
    assert len(out) == 1 and out[0].close == D(100)


def test_daily_rows_prefer_fyers_history_over_live_candles():
    from datetime import date

    from app.market_data.resample import daily_from_rows
    d = date(2026, 12, 22)
    rows = [(d, "FYERS_WS", D(1), D(5), D(1), D(4)), (d, "FYERS", D(2), D(6), D(1), D(3))]
    assert [(b.open, b.close) for b in daily_from_rows(rows)] == [(D(2), D(3))]

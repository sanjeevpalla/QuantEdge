from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from app.core.clock import IST
from app.feed.candle_builder import CandleBuilder

DAY = date(2026, 12, 21)


def t(hh, mm, ss=0):
    return datetime(DAY.year, DAY.month, DAY.day, hh, mm, ss, tzinfo=IST).astimezone(UTC)


def test_builds_ohlc_and_finalizes_after_grace():
    b = CandleBuilder(grace_seconds=5)
    for ts, p in [(t(9, 15, 1), 100), (t(9, 16), 103), (t(9, 17), 99), (t(9, 19, 59), 101)]:
        assert b.on_tick("NIFTY", D(p), ts)
    assert b.flush(t(9, 20, 4)).final == []  # grace not over
    (bar,) = b.flush(t(9, 20, 5)).final
    assert (bar.bar.ts, bar.bar.open, bar.bar.high, bar.bar.low, bar.bar.close, bar.ticks) == (
        t(9, 15), D(100), D(103), D(99), D(101), 4)


def test_ticks_outside_session_and_late_ticks_ignored():
    b = CandleBuilder()
    assert not b.on_tick("NIFTY", D(1), t(9, 14, 59))
    assert not b.on_tick("NIFTY", D(1), t(15, 30))
    b.on_tick("NIFTY", D(100), t(9, 15, 30))
    b.flush(t(9, 21))
    assert not b.on_tick("NIFTY", D(999), t(9, 19, 59))  # bar already final
    assert b.late_ticks == {"NIFTY": 1}


def test_out_of_order_tick_within_open_bar_is_applied():
    b = CandleBuilder()
    b.on_tick("NIFTY", D(100), t(9, 16))
    b.on_tick("NIFTY", D(98), t(9, 15, 30))  # earlier timestamp, same open bar
    (bar,) = b.flush(t(9, 21)).final
    assert bar.bar.low == D(98) and bar.bar.close == D(98)


def test_gap_between_bars_reported_missing():
    b = CandleBuilder()
    b.on_tick("NIFTY", D(100), t(9, 15, 30))
    b.flush(t(9, 21))
    b.on_tick("NIFTY", D(101), t(9, 31))  # 09:20 and 09:25 had no ticks
    res = b.flush(t(9, 36))
    assert res.missing == [("NIFTY", t(9, 20)), ("NIFTY", t(9, 25))]
    assert [f.bar.ts for f in res.final] == [t(9, 30)]


def test_silent_feed_detected_without_new_ticks():
    b = CandleBuilder()
    b.on_tick("NIFTY", D(100), t(9, 15, 30))
    b.flush(t(9, 21))
    assert b.missing_until("NIFTY", t(9, 30, 6)) == [t(9, 20), t(9, 25)]
    b.mark_reported_missing("NIFTY", t(9, 25))
    assert b.missing_until("NIFTY", t(9, 30, 6)) == []


def test_symbols_are_independent():
    b = CandleBuilder()
    b.on_tick("NIFTY", D(100), t(9, 15, 1))
    b.on_tick("BANKNIFTY", D(50000), t(9, 15, 2))
    res = b.flush(t(9, 21))
    assert sorted(f.symbol for f in res.final) == ["BANKNIFTY", "NIFTY"]
    assert timedelta(0) == res.final[0].bar.ts - t(9, 15)

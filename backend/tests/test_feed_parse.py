from datetime import UTC, datetime
from decimal import Decimal

from app.core.clock import IST
from app.feed.service import in_market, in_run_window, parse_index_tick


def test_parse_index_tick():
    msg = {"ltp": 24512.35, "prev_close_price": 24400.1, "exch_feed_time": 1797830101, "high_price": 24600,
           "low_price": 24390, "open_price": 24410, "type": "if", "symbol": "NSE:NIFTY50-INDEX"}
    und, price, ts = parse_index_tick(msg)
    assert und == "NIFTY" and price == Decimal("24512.35") and ts.tzinfo is not None


def test_non_index_or_incomplete_messages_ignored():
    assert parse_index_tick({"type": "sf", "symbol": "NSE:NIFTY50-INDEX", "ltp": 1, "exch_feed_time": 1}) is None
    assert parse_index_tick({"type": "if", "symbol": "NSE:NIFTYIT-INDEX", "ltp": 1, "exch_feed_time": 1}) is None
    fin = {"type": "if", "symbol": "NSE:FINNIFTY-INDEX", "ltp": 1, "exch_feed_time": 1}
    assert parse_index_tick(fin)[0] == "FINNIFTY"  # streamed for the chart
    assert parse_index_tick({"type": "if", "symbol": "NSE:NIFTY50-INDEX", "exch_feed_time": 1}) is None
    assert parse_index_tick({"type": "cn", "message": "Authentication done"}) is None


def test_market_windows():
    mon = lambda h, m: datetime(2026, 12, 21, h, m, tzinfo=IST).astimezone(UTC)  # noqa: E731
    assert in_run_window(mon(9, 0)) and not in_run_window(mon(8, 59)) and not in_run_window(mon(15, 40))
    assert in_market(mon(9, 15)) and not in_market(mon(15, 30))
    assert not in_run_window(datetime(2026, 12, 19, 10, 0, tzinfo=IST))  # Saturday

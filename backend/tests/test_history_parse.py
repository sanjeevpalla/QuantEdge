from decimal import Decimal

from app.broker.fyers.history import FyersHistoryClient, parse_history


def test_parse_active_history_shape():
    payload = {"s": "ok", "code": 200, "message": "",
               "candles": [[1690934400, 609.85, 610.5, 594.1, 598.45, 14977497]]}
    r = parse_history(payload, "NSE:SBIN-EQ", "1d")
    assert r.status == "ok"
    c = r.candles[0]
    assert (c.open, c.close, c.volume, c.open_interest) == (Decimal("609.85"), Decimal("598.45"), 14977497, None)
    assert c.ts.tzinfo is not None


def test_parse_expired_fno_shape_reads_columns_by_name():
    payload = {"s": "ok", "symbol": "NSE:NIFTY25MAR23000CE", "resolution": "60", "schema_version": 1,
               "columns": ["timestamp", "open", "high", "low", "close", "volume", "open_interest", "iv",
                           "delta", "gamma", "theta", "vega"],
               "candles": [[1742960700, 730.0, 750.0, 645.0, 706.0, 359100, 5131225, 17.84, 0.81, 0.0006, -38.5,
                            4.21]]}
    r = parse_history(payload, "NSE:NIFTY25MAR23000CE", "5m")
    assert r.status == "ok"
    assert r.candles[0].open_interest == 5131225
    assert r.candles[0].high == Decimal("750.0")


def test_parse_no_data_and_error():
    assert parse_history({"s": "no_data", "candles": []}, "X", "5m").status == "no_data"
    err = parse_history({"s": "error", "code": -50, "message": "Invalid input"}, "X", "5m")
    assert err.status == "error" and err.error == "Invalid input"


def test_intraday_range_limit():
    from datetime import date

    import pytest

    with pytest.raises(ValueError):
        FyersHistoryClient._request("X", "5m", date(2026, 1, 1), date(2026, 6, 1))
    req = FyersHistoryClient._request("X", "5m", date(2026, 1, 1), date(2026, 1, 10))
    assert req == {"symbol": "X", "resolution": "5", "date_format": "1", "range_from": "2026-01-01",
                   "range_to": "2026-01-10"}

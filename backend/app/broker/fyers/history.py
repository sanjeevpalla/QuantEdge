"""FYERS history: active instruments (`history`) and expired F&O contracts (`fno_historical_data`).

Response shapes per FYERS API v3 docs (read 2026-12-20):
- history: {"s": "ok", "candles": [[epoch, o, h, l, c, v(, oi)], ...]}
- fno_historical_data: {"s": "ok" | "no_data" | "error", "columns": [...], "candles": [[...], ...]};
  columns are read by name because the docs disagree on some names (e.g. iv vs implied_volatility).
Intraday requests are limited to 100 days per call.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

from fyers_apiv3 import fyersModel

from app.broker.interfaces import HistoryResult, RawCandle
from app.core.clock import epoch_to_utc

PROVIDER = "FYERS"
MAX_INTRADAY_DAYS = 100
RESOLUTIONS = {"1m": "1", "5m": "5", "15m": "15", "1d": "1D"}


def _dec(v) -> Decimal:
    return Decimal(str(v))


def parse_history(payload: dict, symbol: str, timeframe: str) -> HistoryResult:
    status = payload.get("s", "error")
    if status not in ("ok", "no_data"):
        return HistoryResult(PROVIDER, symbol, timeframe, "error", raw=payload,
                             error=str(payload.get("message") or payload))
    rows = payload.get("candles") or []
    columns = payload.get("columns")
    if columns:
        idx = {name: i for i, name in enumerate(columns)}
        get = lambda r, name: r[idx[name]] if name in idx and idx[name] < len(r) else None  # noqa: E731
        candles = [
            RawCandle(epoch_to_utc(get(r, "timestamp")), _dec(get(r, "open")), _dec(get(r, "high")),
                      _dec(get(r, "low")), _dec(get(r, "close")), int(get(r, "volume") or 0),
                      None if get(r, "open_interest") is None else int(get(r, "open_interest")))
            for r in rows
        ]
    else:
        candles = [
            RawCandle(epoch_to_utc(r[0]), _dec(r[1]), _dec(r[2]), _dec(r[3]), _dec(r[4]), int(r[5] or 0),
                      int(r[6]) if len(r) > 6 and r[6] is not None else None)
            for r in rows
        ]
    status = "ok" if candles else "no_data"
    return HistoryResult(PROVIDER, symbol, timeframe, status, candles=candles, raw=payload)


class FyersHistoryClient:
    provider = PROVIDER

    def __init__(self, client_id: str, access_token: str, log_dir: Path):
        log_dir.mkdir(parents=True, exist_ok=True)
        self._fyers = fyersModel.FyersModel(client_id=client_id, token=access_token, is_async=False,
                                            log_path=str(log_dir))

    @staticmethod
    def _request(symbol: str, timeframe: str, start: date, end: date) -> dict:
        if timeframe not in RESOLUTIONS:
            raise ValueError(f"unsupported timeframe {timeframe}")
        if timeframe != "1d" and (end - start).days >= MAX_INTRADAY_DAYS:
            raise ValueError(f"intraday range must be under {MAX_INTRADAY_DAYS} days per request")
        return {"symbol": symbol, "resolution": RESOLUTIONS[timeframe], "date_format": "1",
                "range_from": start.isoformat(), "range_to": end.isoformat()}

    def get_history(self, symbol: str, timeframe: str, start: date, end: date) -> HistoryResult:
        data = self._request(symbol, timeframe, start, end) | {"cont_flag": "1"}
        return parse_history(self._fyers.history(data=data), symbol, timeframe)

    def get_contract_history(self, symbol: str, timeframe: str, start: date, end: date) -> HistoryResult:
        """Expired F&O contract. Needs FYERS Prime for bulk use (Standard allows 10 intraday requests a day)."""
        data = self._request(symbol, timeframe, start, end) | {"include_oi": "1"}
        return parse_history(self._fyers.fno_historical_data(data), symbol, timeframe)

"""FYERS history: active instruments (`history`) and expired F&O contracts (`fno_historical_data`).

Response shapes per FYERS API v3 docs (read 2026-12-20):
- history: {"s": "ok", "candles": [[epoch, o, h, l, c, v(, oi)], ...]}
- fno_historical_data: {"s": "ok" | "no_data" | "error", "columns": [...], "candles": [[...], ...]};
  columns are read by name because the docs disagree on some names (e.g. iv vs implied_volatility).
Intraday requests are limited to 100 days per call.
"""

import time
from collections import deque
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

from fyers_apiv3 import fyersModel

from app.broker.interfaces import HistoryResult, RawCandle
from app.core.clock import epoch_to_utc

PROVIDER = "FYERS"
MAX_INTRADAY_DAYS = 100
RESOLUTIONS = {"1m": "1", "5m": "5", "15m": "15", "1d": "1D"}


# FYERS API v3 Prime limits (profile page, 2026-12-21): 10 requests/second, 500/minute, 5,00,000/day
# (Standard: 5/s, 50/min). Stay under both; a rate-limit reply still waits and retries.
PER_SECOND = 8
PER_MINUTE = 400
RETRY_WAITS = (5.0, 20.0, 61.0)


class ProviderLimitReached(RuntimeError):
    """The provider's daily request allowance is used up: stop, do not keep sending (or recording) requests."""


def _message(payload: dict) -> str:
    return str(payload.get("message", "")).lower() if isinstance(payload, dict) else ""


def is_daily_limit(payload: dict) -> bool:
    # e.g. "You've reached the Standard plan limit of 5,000 requests/day." (seen 2026-12-22)
    msg = _message(payload)
    return "requests/day" in msg or "per day" in msg or "daily limit" in msg


def is_rate_limited(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    msg = _message(payload)
    return (payload.get("code") == 429 or "request limit" in msg or "rate limit" in msg
            or "too many requests" in msg or "requests/minute" in msg or "requests/second" in msg)


class RateLimiter:
    """Sliding-window limiter; clock and sleep are injectable for tests."""

    def __init__(self, per_second: int = PER_SECOND, per_minute: int = PER_MINUTE,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.windows = ((1.0, per_second), (60.0, per_minute))
        self.clock, self.sleep = clock, sleep
        self.sent: deque[float] = deque()

    def acquire(self) -> None:
        while True:
            now = self.clock()
            while self.sent and now - self.sent[0] >= 60.0:
                self.sent.popleft()
            wait = 0.0
            for span, cap in self.windows:
                recent = [t for t in self.sent if now - t < span]
                if len(recent) >= cap:
                    wait = max(wait, span - (now - recent[0]))
            if wait <= 0:
                self.sent.append(now)
                return
            self.sleep(wait)


def call_limited(limiter: RateLimiter, fn: Callable[[], dict], waits=RETRY_WAITS) -> dict:
    """Call fn under the limiter; on a rate-limit reply wait and retry, then return the last reply.

    A daily-limit reply raises ProviderLimitReached at once: retrying cannot succeed before the next day.
    """
    payload: dict = {}
    for wait in (*waits, None):
        limiter.acquire()
        payload = fn()
        if is_daily_limit(payload):
            raise ProviderLimitReached(str(payload.get("message") or payload))
        if not is_rate_limited(payload) or wait is None:
            return payload
        limiter.sleep(wait)
    return payload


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
        self._limiter = RateLimiter()

    def _call(self, fn: Callable[[], dict]) -> dict:
        return call_limited(self._limiter, fn)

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
        return parse_history(self._call(lambda: self._fyers.history(data=data)), symbol, timeframe)

    def get_contract_history(self, symbol: str, timeframe: str, start: date, end: date) -> HistoryResult:
        """Expired F&O contract. Needs FYERS Prime for bulk use (Standard allows 10 intraday requests a day)."""
        data = self._request(symbol, timeframe, start, end) | {"include_oi": "1"}
        return parse_history(self._call(lambda: self._fyers.fno_historical_data(data)), symbol, timeframe)

    def expiry_dates(self, index_symbol: str, start: date, end: date) -> dict:
        """Option and futures expiries between start and end (at most 366 days; end must be before today)."""
        body = {"symbol": index_symbol, "range_from": start.isoformat(), "range_to": end.isoformat(),
                "date_format": 1}
        return self._call(lambda: self._fyers.expiry_dates(body))

    def expired_symbols(self, index_symbol: str, expiry: date) -> dict:
        """Every contract listed for one past expiry."""
        body = {"symbol": index_symbol, "expiry_date": expiry.isoformat()}
        return self._call(lambda: self._fyers.history_underlying_symbols(body))


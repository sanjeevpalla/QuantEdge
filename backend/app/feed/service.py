"""Live market feed: FYERS Data WebSocket -> 5m candles (spec §7.2, §8.2).

Runs as its own container (`marketfeed`). Behaviour:
- Connects only on weekdays between 09:00 and 15:40 IST, and only with a valid FYERS token (waits otherwise).
- Index ticks feed the candle builder; finished candles are stored (source FYERS_WS) and published to the
  Redis stream `stream:candles`.
- Feed state, last prices and stale/missing-candle events are written to Redis and `system_events`.
- Every index tick is also published on the Redis channel `ticks` for the dashboard's live chart.
- If the SDK gives up reconnecting, the outer loop starts a new connection with back-off.
"""

import json
import logging
import signal
import threading
import time
from datetime import datetime
from datetime import time as dtime
from decimal import Decimal

from redis import Redis
from sqlalchemy.dialects.postgresql import insert

from app.broker.fyers.auth import active_token
from app.context.bars import session_date
from app.core.clock import IST, epoch_to_utc, now_utc
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.models import Candle, SystemEvent
from app.db.session import session_scope
from app.feed.candle_builder import CandleBuilder
from app.market_data.candles_repo import LIVE_SOURCE, index_instrument
from app.settings.service import get_active

log = logging.getLogger("marketfeed")

SYMBOLS = {"NSE:NIFTY50-INDEX": "NIFTY", "NSE:NIFTYBANK-INDEX": "BANKNIFTY", "NSE:FINNIFTY-INDEX": "FINNIFTY",
           "NSE:MIDCPNIFTY-INDEX": "MIDCPNIFTY"}
# Indices streamed for the chart and stored as live candles even when no strategy trades them.
CHART_UNDERLYINGS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")
TICKS_CHANNEL = "ticks"
RUN_FROM, RUN_UNTIL = dtime(9, 0), dtime(15, 40)
SESSION_OPEN, SESSION_CLOSE = dtime(9, 15), dtime(15, 30)
STREAM = "stream:candles"
STATUS_KEY = "feed:status"


def in_run_window(now: datetime) -> bool:
    local = now.astimezone(IST)
    return local.weekday() < 5 and RUN_FROM <= local.time() < RUN_UNTIL


def in_market(now: datetime) -> bool:
    local = now.astimezone(IST)
    return local.weekday() < 5 and SESSION_OPEN <= local.time() < SESSION_CLOSE


def parse_index_tick(msg: dict) -> tuple[str, Decimal, datetime] | None:
    """FYERS index update: {'type': 'if', 'symbol': ..., 'ltp': ..., 'exch_feed_time': epoch, ...}."""
    if not isinstance(msg, dict) or msg.get("type") != "if":
        return None
    symbol, ltp, ts = msg.get("symbol"), msg.get("ltp"), msg.get("exch_feed_time")
    if symbol not in SYMBOLS or ltp is None or ts is None:
        return None
    return SYMBOLS[symbol], Decimal(str(ltp)), epoch_to_utc(int(ts))


class FeedService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.redis = Redis.from_url(self.settings.redis_url, decode_responses=True)
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.socket = None
        self.connected = False
        self.last_tick: datetime | None = None
        self.stale_reported = False
        self.instruments: dict[str, object] = {}
        with session_scope() as db:
            _, cfg = get_active(db)
            self.grace = cfg.context.candle_finalization_grace_seconds
            self.stale_after = cfg.context.feed_stale_seconds
            self.underlyings = list(cfg.market.underlyings)
            self.watched = list(dict.fromkeys([*self.underlyings, *CHART_UNDERLYINGS]))
            for und in self.watched:
                inst = index_instrument(db, und)
                if inst:
                    self.instruments[und] = inst.id
        self.builder = CandleBuilder(grace_seconds=self.grace)

    # ---- state
    def set_status(self, state: str, **extra) -> None:
        payload = {"state": state, "updated_at": now_utc().isoformat(), "connected": self.connected,
                   "last_tick_at": self.last_tick.isoformat() if self.last_tick else None, **extra}
        self.redis.set(STATUS_KEY, json.dumps(payload), ex=300)

    def event(self, event_type: str, severity: str, message: str, **details) -> None:
        log.log(logging.WARNING if severity != "INFO" else logging.INFO, "%s: %s", event_type, message)
        with session_scope() as db:
            db.add(SystemEvent(event_type=event_type, severity=severity, message=message, details=details or None))

    # ---- socket callbacks (SDK threads)
    def on_message(self, msg: dict) -> None:
        tick = parse_index_tick(msg)
        if tick is None:
            return
        und, price, ts = tick
        with self.lock:
            self.builder.on_tick(und, price, ts)
            self.last_tick = now_utc()
        self.redis.set(f"feed:last:{und}", json.dumps({"price": str(price), "exch_ts": ts.isoformat()}), ex=86400)
        self.redis.publish(TICKS_CHANNEL, json.dumps({"u": und, "p": float(price), "t": int(ts.timestamp())}))

    def on_connect(self) -> None:
        self.connected = True
        self.socket.subscribe(symbols=[s for s, u in SYMBOLS.items() if u in self.watched],
                              data_type="SymbolUpdate")
        self.event("FEED_CONNECTED", "INFO", "FYERS data socket connected and subscribed")

    def on_close(self, msg) -> None:
        self.connected = False
        self.event("FEED_DISCONNECTED", "WARN", f"FYERS data socket closed: {msg}")

    def on_error(self, msg) -> None:
        self.event("FEED_ERROR", "ERROR", f"FYERS data socket error: {msg}")

    # ---- connection
    def connect(self, token: str) -> None:
        from fyers_apiv3.FyersWebsocket import data_ws

        log_dir = self.settings.data_dir / "logs" / "fyers"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.socket = data_ws.FyersDataSocket(
            access_token=f"{self.settings.fyers_client_id}:{token}", write_to_file=False, log_path=str(log_dir),
            litemode=False, reconnect=True, reconnect_retry=50, on_message=self.on_message,
            on_error=self.on_error, on_connect=self.on_connect, on_close=self.on_close)
        self.socket.connect()

    def disconnect(self) -> None:
        if self.socket is not None:
            try:
                self.socket.close_connection()
            except Exception:  # noqa: BLE001
                log.exception("close_connection failed")
        self.socket, self.connected = None, False

    # ---- candles
    def flush(self) -> None:
        now = now_utc()
        with self.lock:
            res = self.builder.flush(now)
            silent = {u: self.builder.missing_until(u, now) for u in self.underlyings} if in_market(now) else {}
        for fb in res.final:
            self.store_candle(fb.symbol, fb.bar, fb.ticks)
        missing = res.missing + [(u, ts) for u, lst in silent.items() for ts in lst]
        if missing:
            self.event("CANDLE_MISSING", "WARN", f"{len(missing)} live 5m candle(s) had no ticks",
                       candles=[{"underlying": u, "ts": ts.isoformat()} for u, ts in missing])
            with self.lock:
                for u, lst in silent.items():
                    if lst:
                        self.builder.mark_reported_missing(u, lst[-1])

    def store_candle(self, underlying: str, bar, ticks: int) -> None:
        inst = self.instruments.get(underlying)
        if inst is None:
            return
        with session_scope() as db:
            db.execute(insert(Candle).values(
                instrument_id=inst, timeframe="5m", ts=bar.ts, source=LIVE_SOURCE, trading_date=session_date(bar.ts),
                open=bar.open, high=bar.high, low=bar.low, close=bar.close, volume=0, is_final=True,
            ).on_conflict_do_nothing(index_elements=["instrument_id", "timeframe", "ts", "source"]))
        self.redis.xadd(STREAM, {"underlying": underlying, "ts": bar.ts.isoformat(), "open": str(bar.open),
                                 "high": str(bar.high), "low": str(bar.low), "close": str(bar.close),
                                 "ticks": ticks, "source": LIVE_SOURCE}, maxlen=20000, approximate=True)

    def check_stale(self) -> str:
        now = now_utc()
        if not in_market(now):
            return "MARKET_CLOSED"
        if not self.connected:
            return "DISCONNECTED"
        if self.last_tick is None or (now - self.last_tick).total_seconds() > self.stale_after:
            if not self.stale_reported:
                self.event("FEED_STALE", "WARN", f"no index tick for over {self.stale_after}s",
                           last_tick=self.last_tick.isoformat() if self.last_tick else None)
                self.stale_reported = True
            return "STALE"
        if self.stale_reported:
            self.event("FEED_RECOVERED", "INFO", "index ticks resumed")
            self.stale_reported = False
        return "LIVE"

    # ---- main loop
    def run(self) -> None:
        backoff = 5
        while not self.stop.is_set():
            now = now_utc()
            if not in_run_window(now):
                if self.socket:
                    self.flush()
                    self.disconnect()
                self.set_status("OUTSIDE_MARKET_HOURS")
                self.stop.wait(30)
                continue
            if self.socket is None:
                with session_scope() as db:
                    token = active_token(db)
                if not token:
                    self.set_status("AUTH_REQUIRED")
                    self.stop.wait(60)
                    continue
                try:
                    self.connect(token)
                    backoff = 5
                except Exception as exc:  # noqa: BLE001
                    self.event("FEED_CONNECT_FAILED", "ERROR", str(exc)[:300])
                    self.disconnect()
                    self.set_status("RECONNECTING", retry_in=backoff)
                    self.stop.wait(backoff)
                    backoff = min(backoff * 2, 300)
                    continue
            self.flush()
            state = self.check_stale()
            if state == "DISCONNECTED" and self.socket is not None and not self.socket.is_connected():
                # SDK retries internally; if it has given up, start over after a pause.
                if self.last_tick is None or (now_utc() - self.last_tick).total_seconds() > 120:
                    self.disconnect()
            self.set_status(state)
            self.stop.wait(1)
        self.flush()
        self.disconnect()
        self.set_status("STOPPED")


def main() -> None:
    configure_logging(get_settings().log_level)
    service = FeedService()
    signal.signal(signal.SIGTERM, lambda *_: service.stop.set())
    signal.signal(signal.SIGINT, lambda *_: service.stop.set())
    log.info("market feed starting")
    service.run()
    time.sleep(0.1)


if __name__ == "__main__":
    main()

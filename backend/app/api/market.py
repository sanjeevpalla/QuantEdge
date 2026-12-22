"""Market data routes (spec §15): overview, candles, context and data coverage."""

import json
from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db, get_redis
from app.context.bars import Bar
from app.context.service import compute_context
from app.core.clock import IST, expected_session_candles, in_regular_session, now_utc
from app.db.models import Candle, MarketContext
from app.market_data.candles_repo import (
    LIVE_SOURCE,
    REST_SOURCE,
    bar_sources,
    coverage_status,
    daily_aggregates,
    in_session_clause,
    index_instrument,
    load_bars,
)
from app.market_data.resample import TIMEFRAMES, daily_from_rows, resample

router = APIRouter(prefix="/api/v1/market", tags=["market"])
Underlying = Literal["NIFTY", "BANKNIFTY"]
# The chart also shows the research-only indices (history downloaded 2026-12-22; no strategies run on them).
ChartUnderlying = Literal["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]
CHART_UNDERLYINGS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")
TICKS_CHANNEL = "ticks"


def _today() -> date:
    return now_utc().astimezone(IST).date()


def feed_status(redis: Redis) -> dict:
    raw = redis.get("feed:status")
    return json.loads(raw) if raw else {"state": "NOT_RUNNING"}


@router.get("/overview")
def overview(db: Session = Depends(get_db), redis: Redis = Depends(get_redis), _: str = Depends(current_owner)) -> dict:
    today = _today()
    out = {"feed": feed_status(redis), "trading_date": today.isoformat(), "indices": {}}
    for und in ("NIFTY", "BANKNIFTY"):
        last = redis.get(f"feed:last:{und}")
        ctx = db.scalars(select(MarketContext).where(MarketContext.underlying == und,
                                                     MarketContext.trading_date == today)).first()
        c = (ctx.context if ctx else {}) or {}
        out["indices"][und] = {
            "last": json.loads(last) if last else None,
            "previous_day": c.get("previous_day"),
            "cpr": {k: c["cpr"].get(k) for k in ("top", "bottom", "pivot", "class", "width_pct")} if c.get("cpr")
            else None,
            "context_ready": ctx is not None,
            "data_quality": ctx.data_quality if ctx else ["CONTEXT_NOT_BUILT"],
        }
    return out


MAX_DAYS = {"1m": 5, "3m": 10, "5m": 60, "15m": 120, "30m": 250, "1h": 400, "4h": 800, "1D": 1500}


def _one_minute_bars(db: Session, inst, symbol: str, start: date, end: date, today: date) -> list[Bar]:
    """1-minute candles: past days through the coverage-aware ingest (stored); today straight from FYERS and not
    stored, without the minute still in progress (the browser builds that one from live ticks)."""
    from app.broker.fyers.history import ProviderLimitReached
    from app.core.config import get_settings
    from app.market_data.backfill import history_client
    from app.market_data.ingest import ingest_range

    settings = get_settings()
    client = history_client(db, settings)
    if client is not None:
        try:
            past_end = min(end, today - timedelta(days=1))
            if start <= past_end:
                ingest_range(db, client.get_history, REST_SOURCE, inst.id, symbol, "1m", start, past_end,
                             settings.raw_archive_dir)
                db.commit()
        except ProviderLimitReached:
            db.rollback()
    bars = load_bars(db, inst.id, start, end, timeframe="1m")
    if client is not None and end >= today:
        r = client.get_history(symbol, "1m", today, today)
        cutoff = now_utc() - timedelta(minutes=1)
        bars += [Bar(c.ts, c.open, c.high, c.low, c.close) for c in r.candles
                 if c.ts <= cutoff and c.ts.astimezone(IST).date() == today]
    return bars


@router.get("/candles")
def candles(underlying: ChartUnderlying, day: date | None = Query(None, alias="date"),
            days: int = Query(1, ge=1, le=1500),
            timeframe: Literal["1m", "3m", "5m", "15m", "30m", "1h", "4h", "1D"] = "5m",
            db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Index candles for the `days` trading days up to `date`, in `timeframe` (built from stored candles; see
    app.market_data.resample)."""
    end = day or _today()
    days = min(days, MAX_DAYS[timeframe])
    inst = index_instrument(db, underlying)
    if inst is None:
        raise HTTPException(404, f"{underlying} instrument not loaded; run the symbol-master refresh")
    start = end - timedelta(days=days * 2 + 4)
    if TIMEFRAMES[timeframe][0] == "1m":
        from app.market_data.backfill import SPOT_SYMBOLS
        bars = _one_minute_bars(db, inst, SPOT_SYMBOLS[underlying], max(start, end - timedelta(days=days + 4)), end,
                                _today())
    elif timeframe == "1D":
        bars = []
    else:
        bars = load_bars(db, inst.id, start, end)
    if timeframe == "1D":
        chart_bars = daily_from_rows(daily_aggregates(db, inst.id, start, end))[-days:]
        dates = [b.trading_date for b in chart_bars]
    else:
        dates = sorted({b.ts.astimezone(IST).date() for b in bars})[-days:]
        chart_bars = resample([b for b in bars if b.ts.astimezone(IST).date() in dates], timeframe)
    first = dates[0] if dates else end
    return {
        "underlying": underlying, "timeframe": timeframe, "first_date": first.isoformat(),
        "sources": {k: v for k, v in bar_sources(db, inst.id, start, end).items() if date.fromisoformat(k) in dates},
        "coverage": coverage_status(db, inst.id, start, end),
        "candles": [{"ts": b.ts.isoformat(), "open": float(b.open), "high": float(b.high), "low": float(b.low),
                     "close": float(b.close)} for b in chart_bars],
    }


def _last_close_before(db: Session, inst_id, before: date) -> tuple[float, str] | None:
    row = db.execute(select(Candle.close, Candle.trading_date).where(
        Candle.instrument_id == inst_id, Candle.timeframe == "5m", Candle.trading_date < before,
        Candle.source.in_([REST_SOURCE, LIVE_SOURCE]), in_session_clause()).order_by(Candle.ts.desc()).limit(1)).first()
    return (float(row[0]), row[1].isoformat()) if row else None


def _latest_candle(db: Session, inst_id, upto: date) -> tuple[float, datetime, date] | None:
    """Newest stored 5m candle on or before `upto`: (close, start ts, trading date)."""
    row = db.execute(select(Candle.close, Candle.ts, Candle.trading_date).where(
        Candle.instrument_id == inst_id, Candle.timeframe == "5m", Candle.trading_date <= upto,
        Candle.source.in_([REST_SOURCE, LIVE_SOURCE]), in_session_clause()).order_by(Candle.ts.desc()).limit(1)).first()
    return (float(row[0]), row[1], row[2]) if row else None


@router.get("/quotes")
def quotes(db: Session = Depends(get_db), redis: Redis = Depends(get_redis), _: str = Depends(current_owner)) -> dict:
    """Watchlist: last price (live feed today, otherwise the last stored close) and change from the previous close."""
    today = _today()
    out = {}
    for und in CHART_UNDERLYINGS:
        inst = index_instrument(db, und)
        if inst is None:
            continue
        raw = redis.get(f"feed:last:{und}")
        live = json.loads(raw) if raw else None
        tick_at = datetime.fromisoformat(live["exch_ts"]) if live else None
        candle = _latest_candle(db, inst.id, today)
        # The tick wins only when it is today's and newer than the latest stored candle's end; after a feed outage
        # the stored history (e.g. the evening backfill) is the better last price.
        if tick_at and tick_at.astimezone(IST).date() == today and (
                candle is None or tick_at >= candle[1] + timedelta(minutes=5)):
            # "live" only while the market is open and the feed ticked in the last two minutes
            live_now = in_regular_session(now_utc()) and (now_utc() - tick_at).total_seconds() < 120
            last, last_ts = float(live["price"]), live["exch_ts"]
            prev = _last_close_before(db, inst.id, today)
        else:
            if candle is None:
                out[und] = None
                continue
            last, last_ts, live_now = candle[0], candle[2].isoformat(), False
            prev = _last_close_before(db, inst.id, candle[2])
        chg = last - prev[0] if prev else None
        out[und] = {"last": last, "last_ts": last_ts, "live": live_now, "prev_close": prev[0] if prev else None,
                    "change": chg, "change_pct": chg / prev[0] * 100 if prev and prev[0] else None}
    return {"quotes": out}


@router.get("/stream")
async def stream(request: Request, _: str = Depends(current_owner)) -> StreamingResponse:
    """Server-sent events: every index tick from the live feed ({"u", "p", "t"}), plus a comment every 15 s."""
    from redis import asyncio as aioredis

    from app.core.config import get_settings

    async def events():
        client = aioredis.from_url(get_settings().redis_url, decode_responses=True)
        pubsub = client.pubsub()
        await pubsub.subscribe(TICKS_CHANNEL)
        try:
            yield "retry: 3000\n\n"
            idle = 0.0
            while not await request.is_disconnected():
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("type") == "message":
                    idle = 0.0
                    yield f"data: {msg['data']}\n\n"
                else:
                    idle += 1.0
                    if idle >= 15:
                        idle = 0.0
                        yield ": keep-alive\n\n"
        finally:
            await pubsub.unsubscribe(TICKS_CHANNEL)
            await pubsub.aclose()
            await client.aclose()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/context")
def context(underlying: ChartUnderlying, day: date | None = Query(None, alias="date"), intraday: bool = True,
            db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Context for a trading day. With intraday=true, today's final candles are included (day high/low, gap fill,
    virgin CPR consumption)."""
    return compute_context(db, underlying, day or _today(), include_today=intraday)


@router.get("/coverage")
def coverage(underlying: Underlying, days: int = Query(30, ge=1, le=250), db: Session = Depends(get_db),
             _: str = Depends(current_owner)) -> dict:
    """Per trading day: history coverage status and live candle count (dashboard data-quality view)."""
    inst = index_instrument(db, underlying)
    if inst is None:
        raise HTTPException(404, f"{underlying} instrument not loaded")
    end = _today()
    start = end - timedelta(days=days)
    rest = coverage_status(db, inst.id, start, end)
    live = dict(db.execute(select(Candle.trading_date, func.count()).where(
        Candle.instrument_id == inst.id, Candle.source == LIVE_SOURCE, Candle.trading_date >= start)
        .group_by(Candle.trading_date)).all())
    stored = dict(db.execute(select(Candle.trading_date, func.count()).where(
        Candle.instrument_id == inst.id, Candle.source == REST_SOURCE, Candle.trading_date >= start)
        .group_by(Candle.trading_date)).all())
    all_days = sorted(set(rest) | {d.isoformat() for d in live} | {d.isoformat() for d in stored}, reverse=True)
    return {"underlying": underlying, "expected_candles": expected_session_candles(5), "days": [
        {"date": d, "history_status": rest.get(d, "NOT_FETCHED"),
         "history_candles": stored.get(date.fromisoformat(d), 0), "live_candles": live.get(date.fromisoformat(d), 0)}
        for d in all_days]}

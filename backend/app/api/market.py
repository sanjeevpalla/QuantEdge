"""Market data routes (spec §15): overview, candles, context and data coverage."""

import json
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db, get_redis
from app.context.service import compute_context
from app.core.clock import IST, expected_session_candles, now_utc
from app.db.models import Candle, MarketContext
from app.market_data.candles_repo import (
    LIVE_SOURCE,
    REST_SOURCE,
    bar_sources,
    coverage_status,
    index_instrument,
    load_bars,
)

router = APIRouter(prefix="/api/v1/market", tags=["market"])
Underlying = Literal["NIFTY", "BANKNIFTY"]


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


@router.get("/candles")
def candles(underlying: Underlying, day: date | None = Query(None, alias="date"), days: int = Query(1, ge=1, le=10),
            db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    end = day or _today()
    inst = index_instrument(db, underlying)
    if inst is None:
        raise HTTPException(404, f"{underlying} instrument not loaded; run the symbol-master refresh")
    start = end - timedelta(days=days * 2 + 4)
    bars = load_bars(db, inst.id, start, end)
    dates = sorted({b.ts.astimezone(IST).date() for b in bars})[-days:]
    bars = [b for b in bars if b.ts.astimezone(IST).date() in dates]
    return {
        "underlying": underlying, "timeframe": "5m",
        "sources": {k: v for k, v in bar_sources(db, inst.id, start, end).items() if date.fromisoformat(k) in dates},
        "coverage": coverage_status(db, inst.id, start, end),
        "candles": [{"ts": b.ts.isoformat(), "open": float(b.open), "high": float(b.high), "low": float(b.low),
                     "close": float(b.close)} for b in bars],
    }


@router.get("/context")
def context(underlying: Underlying, day: date | None = Query(None, alias="date"), intraday: bool = True,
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

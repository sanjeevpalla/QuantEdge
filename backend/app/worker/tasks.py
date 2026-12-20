import logging

from redis import Redis

from app.core.clock import IST, now_utc
from app.core.config import get_settings
from app.db.models import SystemEvent
from app.db.session import session_scope
from app.market_data.symbol_master import refresh
from app.worker.celery_app import celery

log = logging.getLogger(__name__)
HEARTBEAT_KEY = "heartbeat:worker"


@celery.task
def heartbeat() -> None:
    """Scheduled every minute; a fresh key means both the scheduler and a worker are running."""
    Redis.from_url(get_settings().redis_url).setex(HEARTBEAT_KEY, 300, now_utc().isoformat())


@celery.task(bind=True, max_retries=3, default_retry_delay=300)
def refresh_symbol_master(self) -> list[dict]:
    try:
        results = refresh(get_settings(), now_utc().astimezone(IST).date())
    except Exception as exc:
        with session_scope() as db:
            db.add(SystemEvent(event_type="SYMBOL_MASTER_REFRESH_FAILED", severity="ERROR", message=str(exc)[:500],
                               details={"attempt": self.request.retries + 1}))
        raise self.retry(exc=exc) from exc
    with session_scope() as db:
        db.add(SystemEvent(event_type="SYMBOL_MASTER_REFRESHED", severity="INFO",
                           message="symbol master archived and loaded", details={"segments": results}))
    return results


def _ist_today():
    return now_utc().astimezone(IST).date()


@celery.task
def premarket_prepare() -> dict:
    """09:00 IST: backfill spot history up to yesterday, then build today's context for both indices."""
    from datetime import timedelta

    from app.context.service import compute_context, store_context
    from app.market_data.backfill import backfill_spot, history_client
    from app.market_data.candles_repo import lookback_start
    from app.settings.service import get_active

    settings = get_settings()
    today = _ist_today()
    result: dict = {"date": today.isoformat()}
    with session_scope() as db:
        _, config = get_active(db)
        underlyings = list(config.market.underlyings)
        client = history_client(db, settings)
        if client is None:
            db.add(SystemEvent(event_type="FYERS_NOT_CONNECTED", severity="WARN",
                               message="pre-market backfill skipped: connect FYERS from Settings"))
        else:
            start = lookback_start(today, config.context.cpr_class_lookback_days + 5)
            result["backfill"] = backfill_spot(db, client, settings, start, today - timedelta(days=1), underlyings)
    with session_scope() as db:
        result["context"] = {}
        for und in underlyings:
            ctx = compute_context(db, und, today)
            store_context(db, ctx)
            result["context"][und] = ctx.get("data_quality", [])
    return result


@celery.task
def postclose_backfill() -> dict:
    """15:45 IST: fetch today's history and compare it with the live candles."""
    from app.market_data.backfill import backfill_spot, compare_live_with_history, history_client
    from app.market_data.candles_repo import index_instrument
    from app.settings.service import get_active

    settings = get_settings()
    today = _ist_today()
    with session_scope() as db:
        _, config = get_active(db)
        client = history_client(db, settings)
        if client is None:
            return {"skipped": "FYERS not connected"}
        out = {"backfill": backfill_spot(db, client, settings, today, today, list(config.market.underlyings))}
        out["live_vs_history"] = {}
        for und in config.market.underlyings:
            inst = index_instrument(db, und)
            if inst:
                out["live_vs_history"][und] = compare_live_with_history(db, inst.id, today)
        return out


@celery.task
def evaluate_strategies() -> dict:
    """Every 5 minutes in the session: re-run the enabled strategies over today's final candles and store new
    signals (mode LIVE). Deterministic and idempotent: earlier candles give the same dedupe keys, so only signals
    from the newest candle are inserted. Paper only: signals are not orders."""
    from datetime import time

    from app.settings.service import get_active
    from app.strategies.service import replay_day

    now = now_utc().astimezone(IST)
    if not (time(9, 20) <= now.time() <= time(15, 35)):
        return {"skipped": "outside session"}
    today = now.date()
    with session_scope() as db:
        _, config = get_active(db)
        if not config.strategies.enabled:
            return {"skipped": "no strategies enabled"}
        out: dict = {}
        for und in config.market.underlyings:
            signals, notes = replay_day(db, today, und, mode="LIVE")
            out[und] = {"signals": len(signals), "notes": notes}
    # Phase 4: each new confirmed signal gets option setups and a risk decision (no paper order yet).
    from app.options.service import fyers_fetcher, pending_signals, prepare_signal

    with session_scope() as db:
        fetcher = fyers_fetcher(db)
        out["risk"] = []
        for sig in pending_signals(db, today):
            decisions = prepare_signal(db, sig, fetcher)
            out["risk"].append({"signal": sig.dedupe_key, "allowed": any(d.allowed for d in decisions),
                                "reasons": sorted({r for d in decisions for r in d.reasons})})
    return out

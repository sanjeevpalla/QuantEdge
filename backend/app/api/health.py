import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from redis import Redis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db, get_redis
from app.api.integrations import fyers_status
from app.core.clock import IST, now_utc
from app.core.config import get_settings
from app.db.models import Candle, InstrumentMasterSnapshot, SystemEvent
from app.db.session import get_engine
from app.worker.tasks import HEARTBEAT_KEY

router = APIRouter(prefix="/api/v1/health", tags=["health"])
HEARTBEAT_STALE = timedelta(minutes=3)


@router.get("/live")
def live() -> dict:
    return {"status": "ok", "mode": get_settings().mode}


@router.get("/ready")
def ready() -> dict:
    checks: dict[str, str] = {}
    try:
        with get_engine().connect() as conn:
            ext = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='timescaledb'")).scalar()
            checks["postgres"] = "ok"
            checks["timescaledb"] = ext or "missing"
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error: {type(exc).__name__}"
    try:
        Redis.from_url(get_settings().redis_url, socket_timeout=2).ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"
    healthy = checks.get("postgres") == "ok" and checks.get("redis") == "ok" and checks.get("timescaledb") != "missing"
    return {"status": "ok" if healthy else "degraded", "checks": checks}


@router.get("")
def system_health(db: Session = Depends(get_db), redis: Redis = Depends(get_redis),
                  _: str = Depends(current_owner)) -> dict:
    """Dashboard System Health page (spec §14.2 item 9)."""
    now = now_utc()
    base = ready()

    beat = redis.get(HEARTBEAT_KEY)
    beat_at = datetime.fromisoformat(beat) if beat else None
    worker = {"status": "ok" if beat_at and now - beat_at < HEARTBEAT_STALE else "down",
              "last_heartbeat": beat_at.isoformat() if beat_at else None}

    snap = db.scalar(select(func.max(InstrumentMasterSnapshot.snapshot_date)))
    today_ist = now.astimezone(IST).date()
    master = {"last_snapshot": snap.isoformat() if snap else None,
              "status": "ok" if snap == today_ist else ("missing" if snap is None else "stale")}

    last_candle = db.scalar(select(func.max(Candle.ts)))
    raw_feed = redis.get("feed:status")
    feed = json.loads(raw_feed) if raw_feed else {"state": "NOT_RUNNING"}
    errors = db.scalars(select(SystemEvent).where(SystemEvent.severity.in_(["WARN", "ERROR"]))
                        .order_by(SystemEvent.ts.desc()).limit(20)).all()
    return {
        "mode": get_settings().mode,
        "checked_at": now.isoformat(),
        "dependencies": base["checks"],
        "worker": worker,
        "fyers": fyers_status(db).model_dump(),
        "symbol_master": master,
        "market_feed": {"status": feed["state"].lower(), "last_tick": feed.get("last_tick_at"),
                        "last_candle": last_candle.isoformat() if last_candle else None},
        "recent_issues": [{"ts": e.ts.isoformat(), "type": e.event_type, "severity": e.severity, "message": e.message}
                          for e in errors],
    }

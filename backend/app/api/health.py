from fastapi import APIRouter
from redis import Redis
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import get_engine

router = APIRouter(prefix="/api/v1/health", tags=["health"])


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

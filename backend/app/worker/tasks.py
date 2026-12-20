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

"""Celery worker and beat scheduler (spec §20: one scheduler instance, market-session jobs)."""

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

celery = Celery("quantedge", broker=get_settings().redis_url, backend=None, include=["app.worker.tasks"])
celery.conf.update(
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    worker_hijack_root_logger=False,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "heartbeat": {"task": "app.worker.tasks.heartbeat", "schedule": 60.0},
        # Before the 09:15 open; FYERS updates its symbol master each trading day.
        "symbol-master-refresh": {"task": "app.worker.tasks.refresh_symbol_master",
                                  "schedule": crontab(hour=8, minute=30, day_of_week="mon-fri")},
        "premarket-prepare": {"task": "app.worker.tasks.premarket_prepare",
                              "schedule": crontab(hour=9, minute=0, day_of_week="mon-fri")},
        # One minute after each 5m candle closes (the feed stores it once final).
        "evaluate-strategies": {"task": "app.worker.tasks.evaluate_strategies",
                                "schedule": crontab(minute="1-59/5", hour="9-15", day_of_week="mon-fri")},
        # Paper engine (spec §13): exits on live quotes, square-off, restart recovery; then alert delivery.
        "paper-monitor": {"task": "app.worker.tasks.paper_monitor", "schedule": 5.0},
        "deliver-alerts": {"task": "app.worker.tasks.deliver_alerts", "schedule": 10.0},
        "postclose-backfill": {"task": "app.worker.tasks.postclose_backfill",
                               "schedule": crontab(hour=15, minute=45, day_of_week="mon-fri")},
    },
)

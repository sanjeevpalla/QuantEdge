from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.broker.fyers.auth import next_expiry
from app.core.clock import IST
from app.main import app


def test_token_expires_at_next_0630_ist():
    before = datetime(2026, 12, 21, 6, 0, tzinfo=IST)
    after = datetime(2026, 12, 21, 7, 0, tzinfo=IST)
    assert next_expiry(before) == datetime(2026, 12, 21, 6, 30, tzinfo=IST)
    assert next_expiry(after) == datetime(2026, 12, 22, 6, 30, tzinfo=IST)
    assert next_expiry(after.astimezone(UTC)).tzinfo is not None


def test_live_health_reports_paper_mode():
    r = TestClient(app).get("/api/v1/health/live")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "mode": "PAPER"}

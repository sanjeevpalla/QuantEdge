"""End-to-end API tests against PostgreSQL/TimescaleDB and Redis (run in Docker)."""

import os
import subprocess

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

pytestmark = pytest.mark.integration

PASSWORD = "integration-test-pass"


@pytest.fixture(scope="module")
def client():
    url = os.environ["TEST_DATABASE_URL"]
    os.environ["DATABASE_URL"] = url
    os.environ["REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://redis:6379/15")
    from app.core.config import get_settings
    from app.db.session import get_engine

    get_settings.cache_clear()
    get_engine.cache_clear()
    admin = create_engine(url.rsplit("/", 1)[0] + "/postgres", isolation_level="AUTOCOMMIT")
    dbname = url.rsplit("/", 1)[1]
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{dbname}"'))
    subprocess.run(["alembic", "upgrade", "head"], check=True, env=os.environ.copy())

    from redis import Redis

    Redis.from_url(os.environ["REDIS_URL"]).flushdb()
    from app.api import deps

    deps._redis_client.cache_clear()
    from app.auth.service import create_owner
    from app.db.session import session_scope

    with session_scope() as db:
        create_owner(db, "owner", PASSWORD)
    from app.main import app

    return TestClient(app)


def _login(client) -> str:
    r = client.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["csrf_token"]


def test_settings_require_login(client):
    client.cookies.clear()
    r = client.get("/api/v1/settings")
    assert r.status_code == 401
    assert r.json()["error"]["message"] == "not authenticated"


def test_wrong_password_rejected(client):
    r = client.post("/api/v1/auth/login", json={"username": "owner", "password": "nope-nope-nope"})
    assert r.status_code == 401


def test_settings_versioning_and_audit(client):
    csrf = _login(client)
    s = client.get("/api/v1/settings").json()
    assert s["version"] == 1 and s["risk_amounts_inr"]["max_risk_per_trade_inr"] == 500.0

    h = {"X-CSRF-Token": csrf}
    r = client.put("/api/v1/settings/risk", json={"values": {"max_trades_per_day": 1}}, headers=h)
    assert r.status_code == 428  # confirm required
    r = client.put("/api/v1/settings/risk", json={"values": {"max_trades_per_day": 3}, "confirm": True}, headers=h)
    assert r.status_code == 422
    r = client.put("/api/v1/settings/risk", json={"values": {"max_trades_per_day": 1}, "confirm": True}, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 2
    r = client.put("/api/v1/settings/alerts", json={"values": {"telegram_enabled": False}}, headers=h)
    assert r.json()["version"] == 3
    assert client.put("/api/v1/settings/app", json={"values": {}}, headers=h).status_code == 404

    audit = client.get("/api/v1/audit").json()
    changes = [a for a in audit if a["action"] == "SETTINGS_CHANGED"]
    assert changes[-1]["details"]["changed"] == {"max_trades_per_day": {"old": 2, "new": 1}}


def test_audit_log_is_append_only(client):
    from sqlalchemy.exc import DBAPIError

    from app.db.session import get_engine

    for stmt in ("UPDATE audit_log SET actor='x'", "DELETE FROM audit_log", "TRUNCATE audit_log"):
        with pytest.raises(DBAPIError):
            with get_engine().begin() as c:
                c.execute(text(stmt))


def test_system_health_and_fyers_status(client):
    _login(client)
    h = client.get("/api/v1/health").json()
    assert h["mode"] == "PAPER" and h["dependencies"]["postgres"] == "ok"
    assert set(h) >= {"worker", "fyers", "symbol_master", "market_feed", "recent_issues"}
    f = client.get("/api/v1/integrations/fyers/status").json()
    assert f["authenticated"] is False


def test_fyers_callback_rejects_unknown_state(client):
    r = client.get("/api/v1/integrations/fyers/callback", params={"auth_code": "x", "state": "forged"},
                   follow_redirects=False)
    assert r.status_code == 307 and "fyers=expired_state" in r.headers["location"]


def test_logout_ends_session(client):
    csrf = _login(client)
    assert client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def _seed_nifty_candles(sessions: int = 65):
    from datetime import date, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy.dialects.postgresql import insert

    from app.core.clock import IST
    from app.db.models import Candle, DataCoverage, Instrument
    from app.db.session import session_scope

    with session_scope() as db:
        inst = Instrument(contract_key="NSE:NIFTY:INDEX", exchange="NSE", underlying="NIFTY", instrument_type="INDEX")
        db.add(inst)
        db.flush()
        d, days = date(2026, 12, 18), []
        while len(days) < sessions:
            if d.weekday() < 5:
                days.append(d)
            d -= timedelta(days=1)
        rows, cov = [], []
        for i, day in enumerate(sorted(days)):
            base = 24000 + (i % 7) * 40
            start = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
            for n in range(75):
                o = Decimal(base + n)
                rows.append({"instrument_id": inst.id, "timeframe": "5m", "ts": start + timedelta(minutes=5 * n),
                             "source": "FYERS", "trading_date": day, "open": o, "high": o + 3, "low": o - 2,
                             "close": o + 1, "volume": 0, "is_final": True})
            cov.append({"provider": "FYERS", "instrument_id": inst.id, "timeframe": "5m", "trading_date": day,
                        "status": "COMPLETE", "candle_count": 75, "expected_candle_count": 75,
                        "fetched_at": start})
        db.execute(insert(Candle).values(rows))
        db.execute(insert(DataCoverage).values(cov))
    return sorted(days)


def test_market_context_candles_and_coverage(client):
    days = _seed_nifty_candles()
    _login(client)
    nxt = "2026-12-21"  # Monday after the last seeded session
    ctx = client.get("/api/v1/market/context", params={"underlying": "NIFTY", "date": nxt}).json()
    assert ctx["previous_day"]["date"] == days[-1].isoformat()
    assert ctx["cpr"]["class"] in {"NARROW", "AVERAGE", "WIDE"} and ctx["cpr"]["history_days"] == 60
    assert {"daily", "weekly", "monthly"} <= set(ctx["pivots"])
    assert ctx["data_quality"] == []

    c = client.get("/api/v1/market/candles", params={"underlying": "NIFTY", "date": days[-1].isoformat(),
                                                    "days": 2}).json()
    assert len(c["candles"]) == 150 and set(c["sources"].values()) == {"FYERS"}

    cov = client.get("/api/v1/market/coverage", params={"underlying": "NIFTY", "days": 10}).json()
    assert cov["days"] and all(d["history_status"] == "COMPLETE" for d in cov["days"])

    from datetime import date

    from app.context.service import compute_context, store_context
    from app.db.session import session_scope

    with session_scope() as db:
        store_context(db, compute_context(db, "NIFTY", date(2026, 12, 21)))
        store_context(db, compute_context(db, "NIFTY", date(2026, 12, 21)))  # idempotent upsert
    ov = client.get("/api/v1/market/overview").json()
    assert ov["feed"]["state"] == "NOT_RUNNING" and ov["indices"]["BANKNIFTY"]["context_ready"] is False


# Runs last: it locks the test account.
def test_lockout_after_repeated_failures(client):
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"username": "owner", "password": "wrong-password-x"})
    r = client.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    assert r.status_code == 423

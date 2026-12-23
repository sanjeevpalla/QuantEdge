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
    assert s["version"] == 1 and s["config"]["risk"]["lots_per_trade"] == 1

    h = {"X-CSRF-Token": csrf}
    # Capital and limits are per strategy (spec v1.11): no global risk or capital section to edit.
    for gone in ("risk", "capital"):
        r = client.put(f"/api/v1/settings/{gone}", json={"values": {}, "confirm": True}, headers=h)
        assert r.status_code == 404
    acct = {"S01": {"capital_inr": 200_000, "max_trades_per_day": 1, "gap_buffer_pct_of_stop": 25}}
    r = client.put("/api/v1/settings/strategies", json={"values": {"accounts": acct}}, headers=h)
    assert r.status_code == 428  # confirm required
    r = client.put("/api/v1/settings/strategies", json={"values": {"accounts": {"S01": {"max_trades_per_day": 3}}},
                                                       "confirm": True}, headers=h)
    assert r.status_code == 422  # above the spec ceiling for a book strategy
    r = client.put("/api/v1/settings/strategies", json={"values": {"accounts": acct}, "confirm": True}, headers=h)
    assert r.status_code == 200 and r.json()["version"] == 2
    assert r.json()["config"]["strategies"]["accounts"]["S01"]["capital_inr"] == 200_000
    r = client.put("/api/v1/settings/alerts", json={"values": {"telegram_enabled": False}}, headers=h)
    assert r.json()["version"] == 3
    assert client.put("/api/v1/settings/app", json={"values": {}}, headers=h).status_code == 404

    audit = client.get("/api/v1/audit").json()
    changes = [a for a in audit if a["action"] == "SETTINGS_CHANGED"]
    assert changes[-1]["details"]["changed"] == {"accounts": {"old": {}, "new": acct}}


def test_strategy_catalogue_lists_all_fifteen_with_stats(client):
    _login(client)
    r = client.get("/api/v1/strategies")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [s["strategy_id"] for s in body["strategies"]] == [f"S{i:02d}" for i in range(1, 16)]
    assert body["signal_stats_days"] == 90
    s11 = next(s for s in body["strategies"] if s["strategy_id"] == "S11")
    assert s11["params"]["min_leg1_pct"] is not None and "CURRENT_DAY_HIGH" in s11["required_levels"]
    assert set(s11["signals"]) == {"confirmed", "rejected", "research", "last_date"}


def test_strategy_builder_crud_enable_and_archive(client):
    csrf = _login(client)
    h = {"X-CSRF-Token": csrf}
    definition = {"direction": "LONG", "conditions": [
        {"kind": "compare", "left": {"type": "candle", "field": "close"}, "op": ">", "right": {"type": "level",
                                                                                              "name": "pdh"}}]}
    bad = client.post("/api/v1/custom-strategies", json={"name": "Bad", "definition": {"direction": "LONG",
                                                                                       "conditions": []}}, headers=h)
    assert bad.status_code == 422
    r = client.post("/api/v1/custom-strategies", json={"name": "PDH break", "definition": definition}, headers=h)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert sid == "C001" and r.json()["summary"] == ["candle close is above Previous day high"]
    dup = client.post("/api/v1/custom-strategies", json={"name": "pdh BREAK", "definition": definition}, headers=h)
    assert dup.status_code == 409

    cat = client.get("/api/v1/strategies").json()["strategies"]
    mine = next(s for s in cat if s["strategy_id"] == sid)
    assert mine["custom"]["summary"] and mine["enabled"] is False and len(cat) == 16

    on = client.put("/api/v1/settings/strategies", json={"values": {"enabled": [sid]}, "confirm": True}, headers=h)
    assert on.status_code == 200, on.text

    plan = {"modes": ["BUY_OPTIONS"], "strike_selection": "ITM1"}
    up = client.put(f"/api/v1/custom-strategies/{sid}", json={"name": "PDH break", "definition": {
        **definition, "max_signals_per_day": 2, "options": plan}}, headers=h)
    assert up.status_code == 200 and up.json()["version"] == 2 and up.json()["id"] == f"{sid}v2"
    assert up.json()["option_trade"] == "buy ITM1 call; nearest expiry"
    assert up.json()["definition"]["options"]["spread_width_strikes"] == 1
    v2 = f"{sid}v2"
    same = client.put(f"/api/v1/custom-strategies/{v2}", json={"name": "PDH break", "definition": up.json()[
        "definition"]}, headers=h)
    assert same.status_code == 200 and same.json()["id"] == v2  # nothing changed: no new version

    # Every version is a strategy of its own: version 1 is unchanged and still enabled, version 2 starts off.
    v1 = client.get(f"/api/v1/custom-strategies/{sid}").json()
    assert v1["version"] == 1 and v1["definition"]["max_signals_per_day"] == 1
    cat = {s["strategy_id"]: s for s in client.get("/api/v1/strategies").json()["strategies"]}
    assert cat[sid]["enabled"] and not cat[v2]["enabled"] and cat[v2]["custom"]["version"] == 2
    assert cat[v2]["custom"]["base_id"] == sid and len(cat) == 17
    both = client.put("/api/v1/settings/strategies", json={"values": {"enabled": [sid, v2]}, "confirm": True},
                      headers=h)
    assert both.status_code == 200, both.text
    v3 = client.put(f"/api/v1/custom-strategies/{sid}", json={"name": "PDH break v1 tweak", "definition": {
        **definition, "max_signals_per_day": 3}}, headers=h)  # edit of version 1 -> version 3
    assert v3.status_code == 200 and v3.json()["id"] == f"{sid}v3"
    hist = client.get(f"/api/v1/custom-strategies/{sid}/versions").json()
    assert hist["latest_version"] == 3 and [v["id"] for v in hist["versions"]] == [sid, v2, f"{sid}v3"]
    assert client.get(f"/api/v1/custom-strategies/{sid}v9").status_code == 404

    drop = client.delete(f"/api/v1/custom-strategies/{sid}v3", headers=h)
    assert drop.status_code == 200 and drop.json()["strategy_archived"] is False
    assert client.get(f"/api/v1/custom-strategies/{sid}v3").status_code == 404
    assert client.get(f"/api/v1/custom-strategies/{sid}").status_code == 200

    pv = client.post("/api/v1/custom-strategies/preview", json={"definition": definition, "underlying": "NIFTY",
                                                                "date": "2026-12-18"}, headers=h)
    assert pv.status_code == 200 and "signals" in pv.json()

    bt = client.post("/api/v1/backtests", json={"start_date": "2026-12-14", "end_date": "2026-12-12",
                                                "strategies": [sid]}, headers=h)
    assert bt.status_code == 422 and "unknown strategies" not in bt.text  # id accepted; only the dates are wrong

    gone = client.delete(f"/api/v1/custom-strategies/{sid}", headers=h)
    assert gone.status_code == 200 and gone.json()["strategy_archived"] is False
    last = client.delete(f"/api/v1/custom-strategies/{v2}", headers=h)
    assert last.status_code == 200 and last.json()["strategy_archived"] is True
    on_now = client.get("/api/v1/settings").json()["config"]["strategies"]["enabled"]
    assert sid not in on_now and v2 not in on_now
    assert all(not s["strategy_id"].startswith(sid) for s in client.get("/api/v1/strategies").json()["strategies"])
    assert client.get(f"/api/v1/custom-strategies/{sid}").status_code == 404


def test_multi_leg_option_strategy_crud_and_enable(client):
    """Spec §10.7: a multi-leg strategy is built, versioned, listed and can be switched on and backtested."""
    h = {"X-CSRF-Token": _login(client)}
    definition = {"kind": "option_legs", "underlying": "BANKNIFTY", "strategy_type": "STBT",
                  "entry_time": "15:10", "exit_time": "09:30",
                  "legs": [{"position": "SELL", "option_type": "CE"}, {"position": "SELL", "option_type": "PE"}],
                  "overall_stop_loss": {"mode": "MAX_AMOUNT", "value": 4000}}
    r = client.post("/api/v1/custom-strategies", json={"name": "STBT straddle", "definition": definition}, headers=h)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["kind"] == "option_legs" and r.json()["direction"] == "BOTH"
    assert r.json()["summary"][1] == "Leg 1: Sell 1 lot weekly call, ATM strike"
    assert r.json()["definition"]["entry_time"] == "15:10:00"

    mine = next(s for s in client.get("/api/v1/strategies").json()["strategies"] if s["strategy_id"] == sid)
    assert mine["runnable"] is True and mine["status"] == "READY" and mine["emits_signals"] is False

    on = client.put("/api/v1/settings/strategies", json={"values": {"enabled": [sid]}, "confirm": True}, headers=h)
    assert on.status_code == 200, on.text
    off = client.put("/api/v1/settings/strategies", json={"values": {"enabled": []}, "confirm": True}, headers=h)
    assert off.status_code == 200
    bt = client.post("/api/v1/backtests", json={"start_date": "2026-12-14", "end_date": "2026-12-12",
                                                "strategies": [sid]}, headers=h)
    assert bt.status_code == 422 and "unknown strategies" not in bt.text  # id accepted; only the dates are wrong
    pv = client.post("/api/v1/custom-strategies/preview", json={"definition": definition, "underlying": "NIFTY",
                                                                "date": "2026-12-18"}, headers=h)
    assert pv.status_code == 422 and "not previewed" in pv.text

    up = client.put(f"/api/v1/custom-strategies/{sid}", json={"name": "STBT straddle", "definition": {
        **definition, "legs": [{"position": "SELL", "option_type": "CE", "lots": 2}]}}, headers=h)
    assert up.status_code == 200 and up.json()["id"] == f"{sid}v2", up.text
    for v in (sid, f"{sid}v2"):
        assert client.delete(f"/api/v1/custom-strategies/{v}", headers=h).status_code == 200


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
def test_options_and_risk_pipeline(client):
    """Confirmed signal -> option setups -> risk decisions stored; detail and status routes (spec §10-§11)."""
    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy import select

    from app.db.models import Instrument, InstrumentVersion, OptionSetupRow, RiskEvent, StrategySignal
    from app.db.session import session_scope
    from app.options.service import pending_signals, prepare_signal
    from app.risk.engine import Health

    now = datetime(2026, 12, 21, 4, 1, tzinfo=UTC)  # 09:31 IST
    expiry = date(2026, 12, 22)
    rows = []
    with session_scope() as db:
        for k in (25600, 25650, 25700, 25750, 25800):
            for ot in ("CE", "PE"):
                sym = f"NSE:NIFTY26D22{k}{ot}"
                inst = Instrument(contract_key=f"NSE:NIFTY:OPT:{expiry}:{k}:{ot}", exchange="NSE", underlying="NIFTY",
                                  instrument_type="OPT", expiry=expiry, strike=Decimal(k), option_type=ot)
                db.add(inst)
                db.flush()
                db.add(InstrumentVersion(instrument_id=inst.id, provider="FYERS", provider_symbol=sym, lot_size=65,
                                         tick_size=Decimal("0.05"), valid_from=date(2026, 12, 1)))
                tv = 60 - 0.3 * abs(k - 25710)
                price = (max(25710 - k, 0) if ot == "CE" else max(k - 25710, 0)) + tv
                rows.append({"strike_price": k, "option_type": ot, "symbol": sym, "bid": round(price, 1),
                             "ask": round(price, 1) + 0.5, "ltp": price, "oi": 2_000_000, "volume": 5_000_000})
        sig = StrategySignal(dedupe_key="test|NIFTY|S01@0.2.0|LONG|x", trading_date=date(2026, 12, 21),
                             underlying="NIFTY", strategy_id="S01", strategy_ids=["S01"],
                             rule_versions={"S01": "0.2.0"},
                             status="CONFIRMED", direction="LONG", candle_ts=now - timedelta(minutes=6),
                             candle_number=3, entry=Decimal("25710"), stop=Decimal("25690"),
                             targets=[{"name": "2R", "price": "25750", "r_multiple": "2"}], reason_codes=[], flags=[],
                             explanation="test", payload={}, mode="LIVE", research=False, context_version="1.1.0",
                             settings_version=1)
        db.add(sig)
        db.flush()
        payload = {"s": "ok", "data": {"optionsChain": [{"strike_price": -1, "option_type": "", "ltp": 25710}, *rows]}}
        assert [s.id for s in pending_signals(db, date(2026, 12, 21))] == [sig.id]
        decisions = prepare_signal(db, sig, lambda und, exp, n: payload, now=now,
                                   health=Health(True, True, True, True))
        assert len(decisions) == 2  # BUY_OPTIONS then DEFINED_RISK_SELLING
        sig_id = sig.id
        assert pending_signals(db, date(2026, 12, 21)) == []
        setups = db.scalars(select(OptionSetupRow).where(OptionSetupRow.signal_id == sig_id)).all()
        assert {s.structure for s in setups} == {"LONG_CALL", "BULL_PUT_SPREAD"}
        assert all(s.valid for s in setups) and all(s.risk_per_lot > 0 for s in setups)
        events = db.scalars(select(RiskEvent).where(RiskEvent.signal_id == sig_id)).all()
        assert len(events) == 2
        # S01 is not enabled in Settings, so nothing may be allowed.
        assert not any(e.allowed for e in events)
        assert all("STRATEGY_NOT_ENABLED" in e.reasons for e in events)
    _login(client)
    r = client.get(f"/api/v1/signals/{sig_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["option_setups"]) == 2 and len(body["risk_events"]) == 2
    assert body["option_setups"][0]["per_lot"]["risk"]
    r = client.get("/api/v1/risk/status")
    assert r.status_code == 200 and r.json()["lots_per_trade"] == 1 and "per_trade_cap" not in r.json()
    assert isinstance(r.json()["accounts"], list) and "start_capital" in r.json()["total"]


def test_paper_trading_pipeline(client):
    """Approved setup -> paper entry; live quotes -> stop exit at the bid; alerts; pause; restart recovery
    (spec §13, §14.1, §19 Phase 6)."""
    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy import select

    from app.db.models import (
        Alert,
        DailyRiskState,
        OptionSetupRow,
        PaperFill,
        PaperOrder,
        PaperPosition,
        RiskEvent,
        StrategySignal,
    )
    from app.db.session import session_scope
    from app.options.service import prepare_signal
    from app.paper.alerts import deliver_pending
    from app.paper.service import monitor, set_paused
    from app.risk.engine import Health
    from app.settings.service import update_section

    now = datetime(2026, 12, 21, 4, 21, tzinfo=UTC)  # 09:51 IST
    ok = Health(True, True, True, True)
    rows = []
    for k in (25600, 25650, 25700, 25750, 25800):
        for ot in ("CE", "PE"):
            tv = 60 - 0.3 * abs(k - 25710)
            price = (max(25710 - k, 0) if ot == "CE" else max(k - 25710, 0)) + tv
            rows.append({"strike_price": k, "option_type": ot, "symbol": f"NSE:NIFTY26D22{k}{ot}",
                         "bid": round(price, 1), "ask": round(price, 1) + 0.5, "ltp": price, "oi": 2_000_000,
                         "volume": 5_000_000})
    chain = {"s": "ok", "data": {"optionsChain": [{"strike_price": -1, "option_type": "", "ltp": 25710}, *rows]}}

    def signal(key):
        return StrategySignal(dedupe_key=key, trading_date=date(2026, 12, 21), underlying="NIFTY",
                              strategy_id="S01", strategy_ids=["S01"], rule_versions={"S01": "0.2.0"},
                              status="CONFIRMED", direction="LONG", candle_ts=now - timedelta(minutes=6),
                              candle_number=7, entry=Decimal("25710"), stop=Decimal("25690"),
                              targets=[{"name": "2R", "price": "25750", "r_multiple": "2"}], reason_codes=[],
                              flags=[], explanation="test", payload={}, mode="LIVE", research=False,
                              context_version="1.1.0", settings_version=1)

    with session_scope() as db:
        update_section(db, "strategies", {"enabled": ["S01"]}, "test")
        update_section(db, "alerts", {"telegram_enabled": True}, "test")
        db.get(DailyRiskState, (date(2026, 12, 21), "S01")).start_capital = Decimal(10_000_000)  # room for one lot
        sig = signal("test|NIFTY|S01@0.2.0|LONG|paper")
        db.add(sig)
        db.flush()
        decisions = prepare_signal(db, sig, lambda und, exp, n: chain, now=now, health=ok)
        assert decisions[0].allowed, decisions[0].reasons
        pos = db.scalar(select(PaperPosition).where(PaperPosition.signal_id == sig.id))
        assert pos.status == "OPEN" and pos.structure == "LONG_CALL" and pos.lots >= 1
        day = db.get(DailyRiskState, (date(2026, 12, 21), "S01"))
        assert day.opened_trades == 1 and day.open_risk == pos.planned_risk
        leg = pos.legs[0]
        stop = Decimal(pos.stop_premium)
        pos_id = pos.id

        quotes = {"s": "ok", "d": [{"n": leg["symbol"], "s": "ok", "v": {"bid": float(stop - 5),
                                                                         "ask": float(stop - Decimal("4.5"))}}]}
        out = monitor(db, lambda syms: quotes, now + timedelta(minutes=2), feed_ok=True, market_open=True)
        assert out["closed"] == [{"id": str(pos_id), "reason": "STOP"}]
        pos = db.get(PaperPosition, pos_id)
        assert pos.status == "CLOSED" and pos.legs[0]["exit"] == str(stop - 5 - Decimal("0.05"))
        assert pos.net_pnl < 0 and pos.net_pnl == pos.gross_pnl - pos.charges
        day = db.get(DailyRiskState, (date(2026, 12, 21), "S01"))
        assert day.open_risk == 0 and day.capital_in_use == 0 and day.realized_pnl == pos.gross_pnl
        orders = db.scalars(select(PaperOrder).where(PaperOrder.position_id == pos_id)).all()
        assert sorted(o.intent for o in orders) == ["ENTRY", "EXIT"]
        assert len(db.scalars(select(PaperFill).where(PaperFill.order_id.in_([o.id for o in orders]))).all()) == 2
        kinds = {a.kind for a in db.scalars(select(Alert).where(Alert.trading_date == date(2026, 12, 21)))}
        assert {"SETUP_APPROVED", "PAPER_ENTRY", "PAPER_EXIT"} <= kinds
        setup_alert = db.scalar(select(Alert).where(Alert.kind == "SETUP_APPROVED"))
        assert setup_alert.message.startswith("PAPER TRADE IDEA — NOT EXECUTED")
        sent: list[str] = []
        assert deliver_pending(db, sender=sent.append)["sent"] >= 3 and len(sent) >= 3

        # Pause: no new entry, the risk engine says why.
        set_paused(db, True, "test")
        sig2 = signal("test|NIFTY|S01@0.2.0|LONG|paused")
        db.add(sig2)
        db.flush()
        d2 = prepare_signal(db, sig2, lambda und, exp, n: chain, now=now + timedelta(minutes=3), health=ok)
        assert not any(d.allowed for d in d2) and "MANUAL_PAUSE" in d2[0].reasons
        set_paused(db, False, "test")

        # Restart recovery: a position left open on an earlier day closes on its last quote, flagged.
        setup_row = db.scalar(select(OptionSetupRow).where(OptionSetupRow.signal_id == sig2.id))
        ev = db.scalar(select(RiskEvent).where(RiskEvent.option_setup_id == setup_row.id))
        db.add(DailyRiskState(trading_date=date(2026, 12, 18), strategy_id="S01", start_capital=100000, opened_trades=1,
                              realized_pnl=0, unrealized_pnl=0, charges=0, open_risk=400, capital_in_use=6000,
                              locks=[], manual_pause=False))
        old = PaperPosition(trading_date=date(2026, 12, 18), signal_id=sig2.id, option_setup_id=setup_row.id,
                            risk_event_id=ev.id, account="S01", underlying="NIFTY", strategy_ids=["S01"],
                            direction="LONG",
                            structure="LONG_CALL", mode="BUY_OPTIONS", status="OPEN", expiry=date(2026, 12, 22),
                            lots=1, lot_size=65, quantity=65, legs=[leg | {"entry": "90"}], stop_premium=80,
                            target_premium=110, planned_risk=400, capital=6000,
                            opened_at=now - timedelta(days=3), unrealized_pnl=0, flags=[],
                            last_quotes={leg["contract_key"]: {"bid": "95", "ask": "95.5",
                                                               "quote_ts": (now - timedelta(days=3)).isoformat()}},
                            payload={})
        db.add(old)
        db.flush()
        out = monitor(db, None, now + timedelta(minutes=4))
        assert {"id": str(old.id), "reason": "RECOVERY_CLOSE"} in out["closed"]
        assert "LAST_QUOTE_CLOSE" in old.flags and old.net_pnl is not None
        assert db.get(DailyRiskState, (date(2026, 12, 18), "S01")).open_risk == 0

    csrf = _login(client)
    h = {"X-CSRF-Token": csrf}
    st = client.get("/api/v1/paper/status").json()
    assert st["mode"] == "LIVE_PAPER" and st["banner"] == "PAPER MODE — NO REAL ORDERS ARE SENT"
    assert client.post("/api/v1/paper/pause", headers=h).json()["mode"] == "PAUSED"
    assert client.post("/api/v1/paper/resume", headers=h).json()["mode"] == "LIVE_PAPER"
    closed = client.get("/api/v1/paper/positions?status=CLOSED").json()["positions"]
    assert str(pos_id) in [p["id"] for p in closed]
    detail = client.get(f"/api/v1/paper/positions/{pos_id}").json()
    assert len(detail["orders"]) == 2 and detail["orders"][0]["fill"]["price"]
    j = client.get("/api/v1/paper/journal?date=2026-12-21").json()
    assert any(e["position"] and e["position"]["id"] == str(pos_id) for e in j["entries"])
    assert client.get("/api/v1/alerts?date=2026-12-21").json()["alerts"]
    tg = client.get("/api/v1/integrations/telegram/status").json()
    assert tg["configured"] is False
    assert client.post("/api/v1/integrations/telegram/test", headers=h).status_code == 409
    assert client.post(f"/api/v1/paper/positions/{pos_id}/close", headers=h).status_code == 409


def test_paper_trailing_stop(client, monkeypatch):
    """Rulebook §2.9.1: a close beyond R1 trails the stop to the level behind it; the repriced option stop is
    then hit; no exit at the 2R premium (spec v1.8)."""
    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal
    from types import SimpleNamespace

    from sqlalchemy import select

    from app.context.bars import Bar
    from app.db.models import Alert, DailyRiskState, PaperPosition, StrategySignal
    from app.db.session import session_scope
    from app.options.service import prepare_signal
    from app.paper.service import monitor
    from app.risk.engine import Health
    from app.settings.service import update_section

    now = datetime(2026, 12, 21, 4, 41, tzinfo=UTC)  # 10:11 IST
    rows = []
    for k in (25600, 25650, 25700, 25750, 25800):
        for ot in ("CE", "PE"):
            tv = 60 - 0.3 * abs(k - 25710)
            price = (max(25710 - k, 0) if ot == "CE" else max(k - 25710, 0)) + tv
            rows.append({"strike_price": k, "option_type": ot, "symbol": f"NSE:NIFTY26D22{k}{ot}",
                         "bid": round(price, 1), "ask": round(price, 1) + 0.5, "ltp": price, "oi": 2_000_000,
                         "volume": 5_000_000})
    chain = {"s": "ok", "data": {"optionsChain": [{"strike_price": -1, "option_type": "", "ltp": 25710}, *rows]}}
    sctx = SimpleNamespace(pivots={"daily": {"pp": Decimal(25680), "r1": Decimal(25740), "r2": Decimal(25800),
                                             "s1": Decimal(25600)}},
                           cpr_top=Decimal(25700), cpr_bottom=Decimal(25660))
    candles = [Bar(now - timedelta(minutes=6), Decimal(25710), Decimal(25712), Decimal(25705), Decimal(25711)),
               Bar(now - timedelta(minutes=1), Decimal(25711), Decimal(25752), Decimal(25710), Decimal(25750))]
    monkeypatch.setattr("app.strategies.service.build_context", lambda db, und, d: (candles, sctx, []))

    with session_scope() as db:
        day = db.get(DailyRiskState, (date(2026, 12, 21), "S01"))
        if day is not None:  # earlier tests used the day's two trades
            day.opened_trades, day.locks = 0, []
        update_section(db, "execution", {"paper_paused": False}, "test")
        sig = StrategySignal(dedupe_key="test|NIFTY|S01@0.2.0|LONG|trail", trading_date=date(2026, 12, 21),
                             underlying="NIFTY", strategy_id="S01", strategy_ids=["S01"],
                             rule_versions={"S01": "0.2.0"}, status="CONFIRMED", direction="LONG",
                             candle_ts=now - timedelta(minutes=6), candle_number=11, entry=Decimal("25710"),
                             stop=Decimal("25690"), targets=[{"name": "2R", "price": "25750", "r_multiple": "2"}],
                             reason_codes=[], flags=[], explanation="test", payload={}, mode="LIVE",
                             research=False, context_version="1.1.0", settings_version=1)
        db.add(sig)
        db.flush()
        d = prepare_signal(db, sig, lambda und, exp, n: chain, now=now, health=Health(True, True, True, True))
        assert d[0].allowed and d[0].lots == 1, d[0].reasons
        pos = db.scalar(select(PaperPosition).where(PaperPosition.signal_id == sig.id))
        assert pos.payload["target_exit"] is False
        leg, first_stop, target = pos.legs[0], Decimal(pos.stop_premium), Decimal(pos.target_premium)

        def quotes(bid):
            return lambda syms: {"s": "ok", "d": [{"n": leg["symbol"], "s": "ok",
                                                   "v": {"bid": float(bid), "ask": float(bid + Decimal("0.5"))}}]}

        # The candle that closed at 10:15 above R1 trails the stop to the CPR top (25700); 2R premium: no exit.
        out = monitor(db, quotes(target + 5), now + timedelta(minutes=5))
        assert str(pos.id) not in [c["id"] for c in out["closed"]]
        assert pos.payload["spot_stop"] == "25700" and Decimal(pos.stop_premium) > first_stop
        assert db.scalar(select(Alert).where(Alert.kind == "PAPER_TRAIL", Alert.payload["position_id"].astext
                                             == str(pos.id))) is not None
        between = (first_stop + Decimal(pos.stop_premium)) / 2
        out = monitor(db, quotes(between.quantize(Decimal("0.05"))), now + timedelta(minutes=6))
        assert {"id": str(pos.id), "reason": "STOP"} in out["closed"]


def test_backtest_api_spot_study(client, monkeypatch):
    """POST validates and queues; the task runs a spot-only study over seeded candles (spec §12, §15)."""
    from app.worker import tasks

    monkeypatch.setattr(tasks.run_backtest, "delay", lambda rid: tasks.run_backtest.run(rid))
    h = {"X-CSRF-Token": _login(client)}
    bad = client.post("/api/v1/backtests", json={"start_date": "2026-12-18", "end_date": "2026-12-01",
                                                  "underlyings": ["NIFTY"]}, headers=h)
    assert bad.status_code == 422
    over = client.post("/api/v1/backtests", json={"start_date": "2026-12-01", "end_date": "2026-12-18",
                                                   "underlyings": ["NIFTY"], "strategies": ["S01"],
                                                   "accounts": {"S01": {"max_trades_per_day": 5}}}, headers=h)
    assert over.status_code == 422  # above the spec ceiling for a book strategy
    r = client.post("/api/v1/backtests", json={"start_date": "2026-12-14", "end_date": "2026-12-18",
                                                "underlyings": ["NIFTY"], "mode": "UNDERLYING_SIGNAL_BACKTEST"},
                    headers=h)
    assert r.status_code == 202, r.text
    run_id = r.json()["id"]
    detail = client.get(f"/api/v1/backtests/{run_id}").json()
    assert detail["status"] == "DONE", detail.get("error")
    assert detail["mode"] == "UNDERLYING_SIGNAL_BACKTEST"
    assert detail["coverage"]["spot"]["days_with_candles"] == 5
    assert "overall" in detail["metrics"] and detail["versions"] and detail["assumptions"]
    assert any("Spot signal study" in a for a in detail["assumptions"])
    assert client.get(f"/api/v1/backtests/{run_id}/trades").status_code == 200
    assert run_id in [b["id"] for b in client.get("/api/v1/backtests").json()["backtests"]]
    assert client.get("/api/v1/backtests/00000000-0000-0000-0000-000000000000").status_code == 404


def test_premium_breakout_paper_cycle(client):
    """Spec §13.2: 09:20 selection from the live chain (expiry-day contract skipped), entry when the last price
    reaches 1.5x, overnight hold past square-off and restart recovery, a late selection recorded as missed, the
    09:25 time exit on the next session, and the cycles API."""
    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy import select

    from app.db.models import (
        CustomStrategy,
        CustomStrategyVersion,
        DailyRiskState,
        Instrument,
        InstrumentVersion,
        PaperPosition,
        PremiumCycle,
    )
    from app.db.session import session_scope
    from app.paper.premium import run
    from app.paper.service import monitor
    from app.settings.service import get_active, update_section

    day, nxt, expiry = date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 29)
    at = lambda d, h, m, s=0: datetime(d.year, d.month, d.day, h, m, s, tzinfo=UTC) - timedelta(hours=5, minutes=30)  # noqa: E731
    ltp = {(26000, "CE"): 95, (26100, "CE"): 62, (26200, "CE"): 40, (25800, "PE"): 80, (25700, "PE"): 52,
           (25600, "PE"): 30}
    sym = lambda k, ot: f"NSE:NIFTY26D29{k}{ot}"  # noqa: E731
    rows = [{"strike_price": k, "option_type": ot, "symbol": sym(k, ot), "bid": p - 0.5, "ask": p + 0.5, "ltp": p,
             "oi": 1_000_000, "volume": 2_000_000} for (k, ot), p in ltp.items()]
    chain = {"s": "ok", "data": {"optionsChain": [{"strike_price": -1, "option_type": "", "ltp": 25950}, *rows]}}
    asked: list[date] = []

    def fetch_chain(und, exp, n):
        asked.append(exp)
        return chain

    def quotes(ce_ltp, ce_bid, pe_ltp=60):
        def f(symbols):
            book = {sym(26100, "CE"): (ce_ltp, ce_bid, ce_bid + 0.5), sym(25700, "PE"): (pe_ltp, pe_ltp - 0.5,
                                                                                         pe_ltp + 0.5)}
            return {"s": "ok", "d": [{"n": s, "s": "ok", "v": {"lp": book[s][0], "bid": book[s][1],
                                                               "ask": book[s][2]}} for s in symbols if s in book]}
        return f

    with session_scope() as db:
        for (k, ot) in ltp:
            inst = Instrument(contract_key=f"NSE:NIFTY:OPT:{expiry}:{k}:{ot}", exchange="NSE", underlying="NIFTY",
                              instrument_type="OPT", expiry=expiry, strike=Decimal(k), option_type=ot)
            db.add(inst)
            db.flush()
            db.add(InstrumentVersion(instrument_id=inst.id, provider="FYERS", provider_symbol=sym(k, ot), lot_size=65,
                                     tick_size=Decimal("0.05"), valid_from=day))
        db.add(CustomStrategy(id="C900", name="BTST test", description="", direction="BOTH", version=1,
                              definition={"kind": "premium_breakout"}, archived=False, created_by="test"))
        db.flush()
        db.add(CustomStrategyVersion(strategy_id="C900", version=1, name="BTST test", description="",
                                     direction="BOTH", definition={"kind": "premium_breakout"}, archived=False,
                                     created_by="test"))
        db.flush()
        update_section(db, "strategies", {"enabled": ["C900"]}, "test")
        _, config = get_active(db)

        assert run(db, fetch_chain, None, at(day, 9, 19), config, live=True, active=True)["selected"] == []
        run(db, fetch_chain, None, at(day, 9, 20, 3), config, live=True, active=True)
        run(db, fetch_chain, None, at(day, 9, 20, 8), config, live=True, active=True)  # no second selection
        cyc = db.scalar(select(PremiumCycle).where(PremiumCycle.strategy_id == "C900"))
        assert asked == [expiry]  # 2026-12-22 contracts expire that day: skipped
        assert cyc.status == "ACTIVE" and cyc.expiry == expiry
        assert Decimal(cyc.sides["CE"]["strike"]) == 26100 and Decimal(cyc.sides["CE"]["trigger"]) == 93
        assert Decimal(cyc.sides["PE"]["strike"]) == 25700 and Decimal(cyc.sides["PE"]["trigger"]) == 78

        # 10:00: the call's last price reaches 93 -> bought at the ask plus one tick; the put has not moved
        run(db, fetch_chain, quotes(93.5, 93.0), at(day, 10, 0), config, live=True, active=True)
        pos = db.scalar(select(PaperPosition).where(PaperPosition.cycle_id == cyc.id))
        assert pos.status == "OPEN" and pos.structure == "LONG_CE" and pos.lots == 1 and pos.quantity == 65
        assert pos.legs[0]["entry"] == "93.55" and Decimal(pos.stop_premium) == Decimal("46.75")
        assert db.get(DailyRiskState, (day, "C900")).opened_trades == 1  # the strategy's own account
        assert pos.account == "C900"
        assert cyc.sides["CE"]["state"] == "OPEN"

        # held past square-off, through the night, and not force-closed by restart recovery the next morning
        for now in (at(day, 15, 25), at(nxt, 9, 16), at(nxt, 9, 24, 50)):
            out = monitor(db, quotes(100, 99.5), now, feed_ok=True, market_open=True)
            assert out["closed"] == [] and pos.status == "OPEN"
        assert monitor(db, quotes(100, 99.5), at(day, 22, 0), feed_ok=False, market_open=False)["closed"] == []

        # the next session's selection came too late: recorded as missed, never taken at a later price
        out = run(db, fetch_chain, quotes(100, 99.5), at(nxt, 9, 23), config, live=True, active=True)
        late = db.scalar(select(PremiumCycle).where(PremiumCycle.trading_date == nxt))
        assert late.status == "NO_TRADE" and late.reasons == ["SELECTION_MISSED"]
        assert cyc.sides["PE"]["state"] == "DONE" and cyc.sides["PE"]["reason"] == "ENTRY_NOT_TRIGGERED"

        out = monitor(db, quotes(105, 104.5), at(nxt, 9, 25, 2), feed_ok=True, market_open=True)
        assert out["closed"] == [{"id": str(pos.id), "reason": "TIME_EXIT"}]
        assert pos.legs[0]["exit"] == "104.45" and pos.net_pnl == pos.gross_pnl - pos.charges
        run(db, fetch_chain, None, at(nxt, 9, 26), config, live=True, active=True)
        assert cyc.status == "DONE" and cyc.sides["CE"]["reason"] == "TIME_EXIT"
        update_section(db, "strategies", {"enabled": []}, "test")

    _login(client)
    r = client.get("/api/v1/paper/cycles", params={"date": "2026-12-22"})
    assert r.status_code == 200 and r.json()["cycles"][0]["sides"]["CE"]["state"] == "DONE"
    r = client.get("/api/v1/paper/positions")
    assert any(p["cycle_id"] and p["signal_id"] is None for p in r.json()["positions"])


def test_option_legs_paper_cycle(client):
    """Spec §10.7: legs selected at the entry time from the live chain (strike types), entered together at the
    bid/ask, a hedged sold leg's margin, the overall target closing every leg, the paper monitor leaving them alone,
    and an intraday time exit."""
    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy import select

    from app.db.models import (
        CustomStrategy,
        CustomStrategyVersion,
        DailyRiskState,
        Instrument,
        InstrumentVersion,
        PaperPosition,
        PremiumCycle,
    )
    from app.db.session import session_scope
    from app.paper.legs import run
    from app.paper.service import monitor
    from app.settings.service import get_active, update_section

    day, expiry = date(2027, 1, 4), date(2027, 1, 5)
    at = lambda d, h, m, s=0: datetime(d.year, d.month, d.day, h, m, s, tzinfo=UTC) - timedelta(hours=5, minutes=30)  # noqa: E731
    base = {(26000, "CE"): 120, (26100, "CE"): 80, (26200, "CE"): 50, (26000, "PE"): 110, (25900, "PE"): 75,
            (25800, "PE"): 45}
    sym = lambda k, ot: f"NSE:NIFTY2715{k}{ot}"  # noqa: E731
    chain = {"s": "ok", "data": {"optionsChain": [{"strike_price": -1, "option_type": "", "ltp": 26020}, *[
        {"strike_price": k, "option_type": ot, "symbol": sym(k, ot), "bid": p - 0.5, "ask": p + 0.5, "ltp": p,
         "oi": 1000, "volume": 1000} for (k, ot), p in base.items()]]}}

    def quotes(**moves):
        def f(symbols):
            px = {sym(k, ot): moves.get(f"{ot}{k}", p) for (k, ot), p in base.items()}
            return {"s": "ok", "d": [{"n": s, "s": "ok", "v": {"lp": px[s], "bid": px[s] - 0.5, "ask": px[s] + 0.5}}
                                     for s in symbols if s in px]}
        return f

    fly = {"kind": "option_legs", "entry_time": "09:20", "exit_time": "15:15",
           "legs": [{"position": "SELL", "option_type": "CE", "stop_loss": {"unit": "PCT", "value": 30}},
                    {"position": "SELL", "option_type": "PE"},
                    {"position": "BUY", "option_type": "CE", "strike": {"mode": "STRIKE_TYPE", "strike_type": "OTM2"}}],
           "overall_target": {"mode": "MAX_AMOUNT", "value": 1000}}
    one = {"kind": "option_legs", "entry_time": "09:20", "exit_time": "15:00",
           "legs": [{"strike": {"mode": "STRIKE_TYPE", "strike_type": "OTM1"}}]}
    with session_scope() as db:
        for (k, ot) in base:
            inst = Instrument(contract_key=f"NSE:NIFTY:OPT:{expiry}:{k}:{ot}", exchange="NSE", underlying="NIFTY",
                              instrument_type="OPT", expiry=expiry, strike=Decimal(k), option_type=ot)
            db.add(inst)
            db.flush()
            db.add(InstrumentVersion(instrument_id=inst.id, provider="FYERS", provider_symbol=sym(k, ot), lot_size=65,
                                     tick_size=Decimal("0.05"), valid_from=day))
        for sid, d in (("C901", fly), ("C902", one)):
            db.add(CustomStrategy(id=sid, name=f"legs {sid}", description="", direction="BOTH", version=1,
                                  definition=d, archived=False, created_by="test"))
            db.flush()
            db.add(CustomStrategyVersion(strategy_id=sid, version=1, name=f"legs {sid}", description="",
                                         direction="BOTH", definition=d, archived=False, created_by="test"))
        db.flush()
        update_section(db, "strategies", {"enabled": ["C901", "C902"],
                                          "accounts": {"C901": {"capital_inr": 1_000_000}}}, "test")
        _, config = get_active(db)

        assert run(db, lambda u, e, n: chain, quotes(), at(day, 9, 19), config, live=True, active=True)[
            "selected"] == []
        run(db, lambda u, e, n: chain, quotes(), at(day, 9, 20, 3), config, live=True, active=True)
        cyc = db.scalar(select(PremiumCycle).where(PremiumCycle.strategy_id == "C901"))
        assert cyc.status == "ACTIVE" and cyc.definition["kind"] == "option_legs"
        assert [Decimal(cyc.sides[k]["strike"]) for k in ("L1", "L2", "L3")] == [26000, 26000, 26200]
        assert all(cyc.sides[k]["state"] == "OPEN" for k in ("L1", "L2", "L3"))
        legs = {p.payload["leg"]: p for p in db.scalars(select(PaperPosition).where(PaperPosition.cycle_id == cyc.id))}
        assert legs["L1"].legs[0]["entry"] == "119.45" and legs["L1"].structure == "SHORT_CE"  # bid - 1 tick
        assert legs["L3"].legs[0]["entry"] == "50.55"  # ask + 1 tick
        assert Decimal(legs["L1"].stop_premium) == Decimal("155.30")  # 119.45 x 1.3, rounded up to the tick
        assert Decimal(legs["L1"].capital) == 200 * 65  # hedged by the bought 26200 call
        assert Decimal(legs["L2"].capital) == Decimal(26020) * 65 * Decimal("0.15")  # unhedged
        row = db.get(DailyRiskState, (day, "C901"))
        assert row.opened_trades == 1  # three legs entered together: one trade

        assert monitor(db, quotes(), at(day, 10, 0), feed_ok=True, market_open=True)["closed"] == []
        run(db, None, quotes(), at(day, 10, 0), config, live=True, active=True)
        assert all(p.status == "OPEN" for p in legs.values()) and legs["L1"].unrealized_pnl < 0

        # 11:00: the sold premiums fall; combined profit (bid/ask) 1,745.25 >= 1,000 -> every leg out
        run(db, None, quotes(CE26000=100, PE26000=95, CE26200=45), at(day, 11, 0), config, live=True, active=True)
        assert {k: p.exit_reason for k, p in legs.items()} == {k: "OVERALL_TARGET" for k in ("L1", "L2", "L3")}
        assert legs["L1"].legs[0]["exit"] == "100.55" and cyc.status == "DONE"
        assert cyc.sides["OVERALL"]["exit"] == "OVERALL_TARGET"
        assert sum(Decimal(p.gross_pnl) for p in legs.values()) == Decimal("1735.50")  # (18.90 + 13.90 - 6.10) x 65

        solo = db.scalar(select(PremiumCycle).where(PremiumCycle.strategy_id == "C902"))
        pos = db.scalar(select(PaperPosition).where(PaperPosition.cycle_id == solo.id))
        assert Decimal(pos.legs[0]["strike"]) == 26100 and pos.status == "OPEN"
        run(db, None, quotes(), at(day, 15, 0, 2), config, live=True, active=True)
        assert pos.exit_reason == "TIME_EXIT" and pos.legs[0]["exit"] == "79.45" and solo.status == "DONE"
        update_section(db, "strategies", {"enabled": []}, "test")

    _login(client)
    r = client.get("/api/v1/paper/cycles", params={"date": "2027-01-04"})
    assert {c["strategy_id"]: c["kind"] for c in r.json()["cycles"]} == {"C901": "option_legs", "C902": "option_legs"}


def test_option_legs_backtest_runs_and_reports(client, monkeypatch):
    """Spec §10.7: an options backtest replays a multi-leg strategy; a contract-day with no stored candles is
    recorded as NO_OPTION_DATA (nothing fetched here: no FYERS session), never filled in."""
    from app.worker import tasks

    monkeypatch.setattr(tasks.run_backtest, "delay", lambda rid: tasks.run_backtest.run(rid))
    h = {"X-CSRF-Token": _login(client)}
    r = client.post("/api/v1/custom-strategies", json={"name": "Legs backtest", "definition": {
        "kind": "option_legs", "legs": [{"position": "SELL"}, {"position": "SELL", "option_type": "PE"}],
        "overall_stop_loss": {"mode": "MAX_AMOUNT", "value": 2000}}}, headers=h)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    r = client.post("/api/v1/backtests", json={"start_date": "2026-12-14", "end_date": "2026-12-18",
                                                "underlyings": ["NIFTY"], "strategies": [sid],
                                                "accounts": {sid: {"capital_inr": 2_000_000}}}, headers=h)
    assert r.status_code == 202, r.text
    detail = client.get(f"/api/v1/backtests/{r.json()['id']}").json()
    assert detail["status"] == "DONE", detail.get("error")
    rep = detail["metrics"]["option_legs"][sid]
    assert rep["cycles"] == 5 and rep["legs_entered"] == 0 and rep["not_entered"]
    assert any("Multi-leg option strategies" in a for a in detail["assumptions"])
    assert detail["metrics"]["accounts"][sid]["capital_inr"] == 2_000_000
    assert client.delete(f"/api/v1/custom-strategies/{sid}", headers=h).status_code == 200


def test_backtest_switch_is_separate_from_paper_trading(client):
    """v1.14: a strategy is on for backtest unless switched off; a run refuses one that is off, and a run with
    none picked takes every strategy that is on. The paper switch is untouched."""
    h = {"X-CSRF-Token": _login(client)}
    r = client.put("/api/v1/settings/strategies", json={"values": {"backtest_disabled": ["S02"]}, "confirm": True},
                   headers=h)
    assert r.status_code == 200, r.text
    cat = {s["strategy_id"]: s for s in client.get("/api/v1/strategies").json()["strategies"]}
    assert cat["S02"]["backtest_enabled"] is False and cat["S01"]["backtest_enabled"] is True
    assert cat["S02"]["enabled"] is False  # paper trading is its own switch
    off = client.post("/api/v1/backtests", json={"start_date": "2026-12-14", "end_date": "2026-12-18",
                                                 "strategies": ["S01", "S02"]}, headers=h)
    assert off.status_code == 422 and "switched off for backtest" in off.text
    bad = client.put("/api/v1/settings/strategies", json={"values": {"backtest_disabled": ["X99"]}, "confirm": True},
                     headers=h)
    assert bad.status_code == 422
    assert client.put("/api/v1/settings/strategies", json={"values": {"backtest_disabled": []}, "confirm": True},
                      headers=h).status_code == 200


def test_backtest_configs_are_per_strategy(client):
    """v1.15: each strategy keeps its own backtest inputs; saving one keeps the others, and runs can be listed
    per strategy."""
    h = {"X-CSRF-Token": _login(client)}
    a = client.put("/api/v1/backtests/configs/S01", json={"start_date": "2026-11-02", "end_date": "2026-11-27",
                                                          "underlyings": ["NIFTY"]}, headers=h)
    assert a.status_code == 200, a.text
    b = client.put("/api/v1/backtests/configs/S03", json={"mode": "UNDERLYING_SIGNAL_BACKTEST",
                                                          "account": {"capital_inr": 200000}}, headers=h)
    assert b.status_code == 200, b.text
    cfg = client.get("/api/v1/backtests/configs").json()
    assert cfg["configs"]["S01"]["underlyings"] == ["NIFTY"]
    assert cfg["configs"]["S03"]["account"]["capital_inr"] == 200000
    assert cfg["default"]["mode"] == "OPTIONS"
    assert client.put("/api/v1/backtests/configs/S01", json={"start_date": "2026-11-27", "end_date": "2026-11-02"},
                      headers=h).status_code == 422
    assert client.put("/api/v1/backtests/configs/X99", json={}, headers=h).status_code == 404
    run = client.post("/api/v1/backtests", json={"start_date": "2026-11-02", "end_date": "2026-11-06",
                                                 "strategies": ["S03"], "mode": "UNDERLYING_SIGNAL_BACKTEST"},
                      headers=h)
    assert run.status_code == 202, run.text
    mine = client.get("/api/v1/backtests?strategy=S03").json()["backtests"]
    assert run.json()["id"] in {r["id"] for r in mine}
    assert all("S03" in r["strategies"] for r in mine)
    assert run.json()["id"] not in {r["id"] for r in client.get("/api/v1/backtests?strategy=S09").json()["backtests"]}


def test_lockout_after_repeated_failures(client):
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"username": "owner", "password": "wrong-password-x"})
    r = client.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    assert r.status_code == 423

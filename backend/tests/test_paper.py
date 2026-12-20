"""Phase 6: paper engine exits, fills, P&L and quote parsing (spec §13)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from app.core.clock import IST
from app.paper import engine as E
from app.paper.service import parse_quotes

NOW = datetime(2026, 12, 21, 5, 0, tzinfo=UTC)  # 10:30 IST
SQ = datetime(2026, 12, 21, 15, 20, tzinfo=IST)
P = E.ExitParams(square_off=SQ, slippage_ticks=1, max_quote_age_s=15, last_quote_after=timedelta(minutes=10))
TICK = D("0.05")

LONG = E.PositionState("BUY_OPTIONS", 65, (E.LegState("C1", "NSE:NIFTY26D2225700CE", "BUY", TICK, D("100")),),
                       stop=D("90"), target=D("120"))
SPREAD = E.PositionState("DEFINED_RISK_SELLING", 65, (
    E.LegState("S", "NSE:NIFTY26D2225700PE", "SELL", TICK, D("80")),
    E.LegState("L", "NSE:NIFTY26D2225650PE", "BUY", TICK, D("55"))), None, None)


def q(bid, ask, at=NOW):
    return E.Quote(None if bid is None else D(str(bid)), None if ask is None else D(str(ask)), at)


def test_long_option_stop_fills_at_bid_not_stop_level():
    plan = E.check_exit(LONG, {"C1": q(86.5, 87)}, NOW, P)
    assert plan.reason == E.STOP
    assert plan.fills[0].side == "SELL" and plan.fills[0].price == D("86.45")  # bid 86.50 less one tick


def test_long_option_target_and_no_exit_between():
    assert E.check_exit(LONG, {"C1": q(121, 121.5)}, NOW, P).reason == E.TARGET
    assert E.check_exit(LONG, {"C1": q(100, 100.5)}, NOW, P) is None


def test_stale_or_one_sided_quote_never_triggers_an_exit():
    old = NOW - timedelta(seconds=30)
    assert E.check_exit(LONG, {"C1": q(80, 81, at=old)}, NOW, P) is None
    assert E.check_exit(LONG, {"C1": q(80, None)}, NOW, P) is None
    assert E.check_exit(LONG, {}, NOW, P) is None


def test_spread_has_no_stop_and_closes_at_square_off():
    assert E.check_exit(SPREAD, {"S": q(150, 151), "L": q(10, 11)}, NOW, P) is None
    at = SQ.astimezone(UTC)
    plan = E.check_exit(SPREAD, {"S": q(70, 70.5, at), "L": q(50, 50.5, at)}, at, P)
    assert plan.reason == E.SQUARE_OFF
    fills = {f.contract_key: f for f in plan.fills}
    assert (fills["S"].side, fills["S"].price) == ("BUY", D("70.55"))  # ask + 1 tick
    assert (fills["L"].side, fills["L"].price) == ("SELL", D("49.95"))  # bid - 1 tick


def test_square_off_waits_for_quotes_then_uses_last_quote_flagged():
    at = SQ.astimezone(UTC)
    last = {"C1": q(95, 95.5, at - timedelta(minutes=1))}
    assert E.check_exit(LONG, {}, at + timedelta(minutes=5), P, last) is None
    plan = E.check_exit(LONG, {}, at + timedelta(minutes=10), P, last)
    assert plan.reason == E.SQUARE_OFF and E.LAST_QUOTE_CLOSE in plan.flags
    assert plan.fills[0].price == D("94.95")


def test_settle_long_and_spread_with_charges():
    long_plan = E.check_exit(LONG, {"C1": q(86.5, 87)}, NOW, P)
    s = E.settle(LONG, long_plan.fills, date(2026, 12, 21), D("20"))
    assert s.gross == (D("86.45") - D("100")) * 65
    assert s.charges.brokerage == D("40") and s.net == s.gross - s.charges.total
    at = SQ.astimezone(UTC)
    sp = E.check_exit(SPREAD, {"S": q(70, 70.5, at), "L": q(50, 50.5, at)}, at, P)
    s2 = E.settle(SPREAD, sp.fills, date(2026, 12, 21), D("20"))
    assert s2.gross == ((D("80") - D("70.55")) + (D("49.95") - D("55"))) * 65
    assert s2.charges.brokerage == D("80")  # four orders


def test_mark_to_market_needs_every_leg():
    assert E.mark_to_market(LONG, {"C1": q(104, 104.5)}) == D("4") * 65
    assert E.mark_to_market(SPREAD, {"S": q(70, 71)}) is None
    assert E.mark_to_market(SPREAD, {"S": q(70, 71), "L": q(50, 51)}) == ((D(80) - D(71)) + (D(50) - D(55))) * 65


def test_forced_exit_requires_two_sided_quotes():
    assert E.forced_exit(LONG, {"C1": q(None, 99)}, E.EMERGENCY_STOP, P) is None
    assert E.forced_exit(LONG, {"C1": q(98, 99)}, E.EMERGENCY_STOP, P).reason == E.EMERGENCY_STOP


def test_quote_round_trip():
    x = q(1.5, 2)
    assert E.Quote.from_dict(x.as_dict()) == x


def test_parse_fyers_quotes_treats_zero_as_missing():
    payload = {"s": "ok", "d": [
        {"n": "NSE:A", "s": "ok", "v": {"bid": 10.5, "ask": 10.6, "lp": 10.55, "tt": "1691020800"}},
        {"n": "NSE:B", "s": "ok", "v": {"bid": 0, "ask": 7.1}},
        {"n": "NSE:C", "s": "error", "v": {"bid": 1, "ask": 2}},
        {"n": "NSE:X", "s": "ok", "v": {"bid": 1, "ask": 2}}]}
    out = parse_quotes(payload, {"NSE:A": "A", "NSE:B": "B", "NSE:C": "C"}, NOW)
    assert out["A"] == E.Quote(D("10.5"), D("10.6"), NOW)  # stamped with the fetch time, not `tt`
    assert out["B"].bid is None and out["B"].ask == D("7.1")
    assert "C" not in out and "X" not in out
    assert parse_quotes({"s": "error"}, {}, NOW) == {}


def test_no_order_endpoint_is_reachable_from_paper_code():
    """CLAUDE.md: V1 never calls FYERS order or transaction endpoints."""
    import inspect

    import app.paper.alerts
    import app.paper.engine
    import app.paper.service

    banned = ("place_order", "modify_order", "cancel_order", "exit_positions", "place_basket_orders",
              "convert_position", "orderbook", "tradebook")
    for mod in (app.paper.engine, app.paper.service, app.paper.alerts):
        src = inspect.getsource(mod)
        assert not any(b in src for b in banned), mod.__name__

"""Premium-breakout paper engine: pure rules (spec §13.2). The full cycle runs in test_integration_api."""

from datetime import date, datetime, time
from decimal import Decimal as D

from app.core.clock import IST
from app.paper import premium as P
from app.strategies.custom import PremiumBreakout

DAY = date(2026, 12, 22)


def defn(**kw) -> PremiumBreakout:
    return PremiumBreakout.model_validate({"kind": "premium_breakout"} | kw)


def at(d: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(d, time(h, m), tzinfo=IST)


def test_entry_window_same_session():
    d = defn()
    assert P.entry_window(d, DAY, at(DAY, "09:19"), time(15, 20)) == "LATER"
    assert P.entry_window(d, DAY, at(DAY, "09:20"), time(15, 20)) == "OPEN"
    assert P.entry_window(d, DAY, at(DAY, "15:29"), time(15, 20)) == "OPEN"  # overnight: entries until 15:30
    assert P.entry_window(d, DAY, at(DAY, "15:31"), time(15, 20)) == "CLOSED"
    assert P.entry_window(d, DAY, at(date(2026, 12, 23), "09:16"), time(15, 20)) == "CLOSED"


def test_entry_window_intraday_ends_at_square_off_and_until_exit_carries_over():
    d = defn(policy={"holding": "INTRADAY", "square_off": "15:00"})
    assert P.entry_window(d, DAY, at(DAY, "15:01"), time(15, 20)) == "CLOSED"
    d = defn(entry_validity="UNTIL_EXIT")
    assert P.entry_window(d, DAY, at(DAY, "15:45"), time(15, 20)) == "LATER"
    assert P.entry_window(d, DAY, at(date(2026, 12, 23), "09:16"), time(15, 20)) == "OPEN"
    assert P.entry_window(d, DAY, at(date(2026, 12, 23), "09:25"), time(15, 20)) == "CLOSED"


def test_size_fixed_risk_budget_and_capital():
    assert P.size(defn(), D(90), D(45), 65, D(100_000)) == (1, None)
    assert P.size(defn(policy={"holding": "OVERNIGHT", "lots": 3}), D(90), D(45), 65, D(100_000)) == (3, None)
    rb = defn(policy={"holding": "OVERNIGHT", "sizing": "RISK_BUDGET", "risk_budget_inr": 6000, "lots": 5})
    assert P.size(rb, D(90), D(45), 65, D(100_000)) == (2, None)  # 6,000 / (45 x 65)
    rb = defn(policy={"holding": "OVERNIGHT", "sizing": "RISK_BUDGET", "risk_budget_inr": 1000})
    assert P.size(rb, D(90), D(45), 65, D(100_000)) == (0, P.RISK_BUDGET_TOO_SMALL)
    assert P.size(defn(), D(90), D(45), 65, D(5000)) == (0, P.CAPITAL_EXCEEDED)


def test_stop_rounds_down_to_the_tick():
    assert P.stop_for(defn(), D("93.55"), D("0.05")) == D("46.75")


def test_exit_due_at():
    over = {"policy": {"holding": "OVERNIGHT", "exit_next_day_at": "09:25:00"}}
    assert P.exit_due_at(over, DAY, DAY, time(15, 20)) is None
    assert P.exit_due_at(over, DAY, date(2026, 12, 24), time(15, 20)) == at(date(2026, 12, 24), "09:25")
    intra = {"policy": {"holding": "INTRADAY", "square_off": "15:00:00"}}
    assert P.exit_due_at(intra, DAY, DAY, time(15, 20)) == at(DAY, "15:00")
    assert P.exit_due_at({"policy": {"holding": "INTRADAY"}}, DAY, DAY, time(15, 20)) == at(DAY, "15:20")


def test_ltp_quotes_treat_zero_as_missing():
    payload = {"s": "ok", "d": [{"n": "A", "s": "ok", "v": {"lp": 93.5, "bid": 0, "ask": 94}},
                                {"n": "B", "s": "error", "v": {}}]}
    assert P.ltp_quotes(lambda syms: payload, ["A", "B"]) == {"A": (D("93.5"), None, D(94))}


def test_no_order_endpoint_in_premium_engine():
    import inspect

    src = inspect.getsource(P)
    assert not any(b in src for b in ("place_order", "modify_order", "cancel_order", "exit_positions",
                                      "place_basket_orders", "convert_position", "orderbook", "tradebook"))

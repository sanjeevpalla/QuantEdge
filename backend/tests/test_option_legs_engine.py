"""Multi-leg option strategies: the rules both engines share and the backtest replay (spec §10.7). The paper cycle
runs in test_integration_api."""

from datetime import date, datetime, time
from decimal import Decimal as D

from app.backtest import legs as B
from app.backtest.sim import OptBar, SimParams
from app.core.clock import IST
from app.options import legs as R
from app.options.chain import ContractInfo
from app.options.setups import SetupParams
from app.strategies.option_legs import OptionLegs, StrikeCriteria

DAY = date(2026, 12, 17)  # Thursday
NEXT = date(2026, 12, 18)
EXPIRY = date(2026, 12, 22)
SIM = SimParams(setup=SetupParams(brokerage_per_order=D(0)), spread_pct=D(0), slippage_ticks=0)
STRIKES = [D(k) for k in range(26000, 27050, 50)]


def legs(**kw) -> OptionLegs:
    return OptionLegs.model_validate({"kind": "option_legs", "legs": [{}]} | kw)


# ---- expiry ------------------------------------------------------------------------------------------------------
def test_expiries_weekly_monthly_and_the_overnight_roll():
    listed = [date(2026, 12, 22), date(2026, 12, 29), date(2027, 1, 5), date(2027, 1, 26), date(2027, 2, 23)]
    assert R.resolve_expiry("WEEKLY", listed, DAY, False) == date(2026, 12, 22)
    assert R.resolve_expiry("NEXT_WEEKLY", listed, DAY, False) == date(2026, 12, 29)
    assert R.resolve_expiry("MONTHLY", listed, DAY, False) == date(2026, 12, 29)  # last listed of December
    assert R.resolve_expiry("NEXT_MONTHLY", listed, DAY, False) == date(2027, 1, 26)
    expiry_day = date(2026, 12, 22)
    assert R.resolve_expiry("WEEKLY", listed, expiry_day, False) == expiry_day
    assert R.resolve_expiry("WEEKLY", listed, expiry_day, True) == date(2026, 12, 29)  # BTST/STBT roll
    flagged = {date(2026, 12, 29), date(2027, 1, 26)}
    assert R.resolve_expiry("MONTHLY", listed, date(2026, 12, 30), False, flagged) == date(2027, 1, 26)
    assert R.resolve_expiry("NEXT_MONTHLY", listed[:2], DAY, False) is None


# ---- strike ------------------------------------------------------------------------------------------------------
def test_strike_types_count_listed_strikes_from_atm():
    spot = D("26512")
    assert R.strike_by_type(STRIKES, spot, "CE", "ATM") == D(26500)
    assert R.strike_by_type(STRIKES, spot, "CE", "OTM2") == D(26600)
    assert R.strike_by_type(STRIKES, spot, "CE", "ITM2") == D(26400)
    assert R.strike_by_type(STRIKES, spot, "PE", "OTM2") == D(26400)
    assert R.strike_by_type(STRIKES, spot, "PE", "ITM3") == D(26650)
    assert R.strike_by_type(STRIKES, spot, "CE", "OTM10") == D(27000)
    assert R.strike_by_type(STRIKES[:12], spot, "CE", "OTM10") is None  # the chain does not reach that far
    assert R.strike_by_type(STRIKES, D(26525), "CE", "ATM") == D(26500)  # a tie goes to the lower strike


def chain(ot: str) -> list[R.Priced]:
    # call premiums fall as the strike rises
    return [R.Priced(k, ot, max(D(400) - (k - D(26000)) * D("0.4"), D("0.5")), 100) for k in STRIKES]


def test_premium_criteria():
    c = chain("CE")
    rng = R.pick_strike(StrikeCriteria(mode="PREMIUM_RANGE", premium_low=50, premium_high=75), "CE", STRIKES,
                        D(26500), c)
    assert (rng.strike, rng.premium) == (D(26850), D(60))  # nearest 62.5
    gte = R.pick_strike(StrikeCriteria(mode="PREMIUM_GTE", premium=100), "CE", STRIKES, D(26500), c)
    assert (gte.strike, gte.premium) == (D(26750), D(100))
    lte = R.pick_strike(StrikeCriteria(mode="PREMIUM_LTE", premium=101), "CE", STRIKES, D(26500), c)
    assert (lte.strike, lte.premium) == (D(26750), D(100))
    none = R.pick_strike(StrikeCriteria(mode="PREMIUM_RANGE", premium_low=401, premium_high=500), "CE", STRIKES,
                         D(26500), c)
    assert none.reason in (R.NO_ELIGIBLE_CONTRACT, R.SELECTION_DATA_INCOMPLETE)


def test_premium_criteria_never_guess_beyond_the_stored_contracts():
    short = [q for q in chain("CE") if q.strike <= D(26500)]  # stops at 200
    p = R.pick_strike(StrikeCriteria(mode="PREMIUM_GTE", premium=150), "CE", STRIKES, D(26500), short)
    assert p.reason == R.SELECTION_DATA_INCOMPLETE  # a strike further out could be nearer 150
    p = R.pick_strike(StrikeCriteria(mode="PREMIUM_RANGE", premium_low=50, premium_high=75), "CE", STRIKES,
                      D(26500), short)
    assert p.reason == R.SELECTION_DATA_INCOMPLETE
    # stored contracts end at 70: eligible, but a strike further out could be nearer 62.5 (the BTST 9:20 rule)
    ends_at_70 = [q for q in chain("CE") if q.premium >= 70]
    p = R.pick_strike(StrikeCriteria(mode="PREMIUM_RANGE", premium_low=50, premium_high=75), "CE", STRIKES,
                      D(26500), ends_at_70)
    assert p.reason == R.SELECTION_DATA_INCOMPLETE
    assert R.pick_strike(StrikeCriteria(), "CE", STRIKES, None, []).reason == R.NO_SPOT


# ---- exits and capital -------------------------------------------------------------------------------------------
def test_exit_levels_by_side():
    d = legs(legs=[{"target": {"unit": "PCT", "value": 50}, "stop_loss": {"unit": "POINTS", "value": 20}},
                   {"position": "SELL", "target": {"unit": "PCT", "value": 50}, "stop_loss": {"unit": "PCT",
                                                                                            "value": 30}}])
    assert R.exit_levels(d.legs[0], D("100.03"), D("0.05")) == (D("150.05"), D("80.00"))
    assert R.exit_levels(d.legs[1], D(100), D("0.05")) == (D(50), D(130))
    assert R.leg_exit_hit("BUY", D(150), D(80), D(80)) == R.STOP
    assert R.leg_exit_hit("SELL", D(50), D(130), D(49)) == R.TARGET
    assert R.leg_exit_hit("SELL", D(50), D(130), D(100)) is None


def test_margin_hedged_and_naked():
    e = EXPIRY
    sized = [R.Sized(0, "SELL", "CE", e, D(26600), 65, D(80), None),
             R.Sized(1, "BUY", "CE", e, D(26800), 65, D(30), None),
             R.Sized(2, "SELL", "PE", e, D(26400), 65, D(70), D(91))]
    b = R.book(sized, D(26500))
    assert b[0] == R.LegBook(D(200) * 65, D(200) * 65)  # spread: strike width x quantity
    assert b[1] == R.LegBook(D(30) * 65, D(30) * 65)
    assert b[2].capital == D(26500) * 65 * R.NAKED_MARGIN_PCT / 100 and b[2].risk == D(21) * 65


def test_overall_exits():
    d = legs(overall_stop_loss={"mode": "MAX_AMOUNT", "value": 3000}, overall_target={"mode": "PREMIUM_PCT",
                                                                                      "value": 40})
    assert R.overall_hit(d, D(-3000), D(10000)) == R.OVERALL_STOP
    assert R.overall_hit(d, D(3999), D(10000)) is None
    assert R.overall_hit(d, D(4000), D(10000)) == R.OVERALL_TARGET


def test_due():
    intra, btst = legs(exit_time="15:00"), legs(strategy_type="BTST", exit_time="09:25")
    assert R.due(intra, DAY, DAY) == datetime(2026, 12, 17, 15, 0, tzinfo=IST)
    assert R.due(btst, DAY, DAY) is None
    assert R.due(btst, DAY, NEXT) == datetime(2026, 12, 18, 9, 25, tzinfo=IST)


# ---- backtest replay ---------------------------------------------------------------------------------------------
def bar(day: date, hhmm: str, o, h, low, c) -> OptBar:
    hh, mm = map(int, hhmm.split(":"))
    return OptBar(datetime.combine(day, time(hh, mm), tzinfo=IST), D(str(o)), D(str(h)), D(str(low)), D(str(c)), 10,
                  None)


def info(ot="CE", strike="26500", lot=65) -> ContractInfo:
    return ContractInfo(f"NSE:NIFTY:OPT:{EXPIRY}:{strike}:{ot}", "SYM", "NIFTY", EXPIRY, D(strike), ot, lot, D("0.05"))


CP = B.CycleParams(SIM, 10, D(10_000_000), D(26500))


def trades(rs):
    return {r.payload["leg"]: r for r in rs if r.outcome == "TRADE"}


def test_btst_920_two_momentum_legs():
    d = legs(strategy_type="BTST", entry_time="09:20", exit_time="09:25", stop_cancels_waiting=True,
             legs=[{"option_type": ot, "strike": {"mode": "PREMIUM_RANGE", "premium_low": 50, "premium_high": 75},
                    "stop_loss": {"unit": "PCT", "value": 50}, "momentum": {"move": "PCT_UP", "value": 50}}
                   for ot in ("CE", "PE")])
    ce = B.LegData(info("CE"), D(60), [bar(DAY, "09:15", 58, 61, 57, 60), bar(DAY, "09:20", 60, 92, 59, 88),
                                       bar(DAY, "09:25", 95, 100, 90, 98)],
                   [bar(NEXT, "09:15", 120, 130, 110, 125), bar(NEXT, "09:25", 126, 127, 120, 121)])
    pe = B.LegData(info("PE"), D(64), [bar(DAY, "09:15", 66, 66, 63, 64), bar(DAY, "09:20", 64, 65, 50, 52),
                                       bar(DAY, "09:25", 52, 53, 40, 41)], [])
    rs = B.run_cycle("C010", d, DAY, NEXT, {1: ce, 2: pe}, {}, CP)
    t = trades(rs)
    assert set(t) == {"L1"}  # the put never rose 50%
    ce_t = t["L1"]
    assert D(ce_t.payload["entry_level"]) == 90 and D(ce_t.payload["stop"]) == 45  # touched inside 09:20
    assert ce_t.exit_reason == R.TIME_EXIT and D(ce_t.payload["exits"][0]["price"]) == 126
    assert ce_t.gross == D(36) * 65 and ce_t.payload["held_overnight"] is True
    assert [r.reasons for r in rs if r.outcome == "REJECTED"] == [[R.ENTRY_NOT_TRIGGERED]]


def test_short_straddle_overall_target_on_closes():
    d = legs(entry_time="09:20", exit_time="15:15", overall_target={"mode": "PREMIUM_PCT", "value": 20},
             legs=[{"position": "SELL"}, {"position": "SELL", "option_type": "PE"}])
    ce = B.LegData(info("CE"), D(100), [bar(DAY, "09:20", 100, 102, 95, 96), bar(DAY, "09:25", 96, 97, 80, 82)], [])
    pe = B.LegData(info("PE"), D(100), [bar(DAY, "09:20", 100, 101, 90, 92), bar(DAY, "09:25", 92, 93, 75, 78)], [])
    t = trades(B.run_cycle("C011", d, DAY, None, {1: ce, 2: pe}, {}, CP))
    # entry 100 + 100; at 09:25 closes 82 + 78: profit 40 x 65 = 20% of 200 x 65
    assert {k: v.exit_reason for k, v in t.items()} == {"L1": R.OVERALL_TARGET, "L2": R.OVERALL_TARGET}
    assert t["L1"].gross == D(18) * 65 and t["L2"].gross == D(22) * 65
    assert "OVERALL_ON_CLOSE" in t["L1"].payload["flags"] and t["L1"].structure == "SHORT_CE"


def test_sell_leg_stop_and_a_missing_leg():
    d = legs(entry_time="09:20", legs=[{"position": "SELL", "stop_loss": {"unit": "PCT", "value": 30}}, {}])
    ce = B.LegData(info("CE"), D(100), [bar(DAY, "09:20", 100, 101, 99, 100), bar(DAY, "09:25", 120, 140, 118, 135)],
                   [])
    rs = B.run_cycle("C012", d, DAY, None, {1: ce}, {2: (R.NO_STRIKE, EXPIRY)}, CP)
    assert {r.payload["leg"]: r.reasons for r in rs} == {"L2": [R.NO_STRIKE], "L1": [R.LEG_NOT_SELECTED]}
    rs = B.run_cycle("C012", legs(entry_time="09:20", legs=d.legs[:1]), DAY, None, {1: ce}, {}, CP)
    t = trades(rs)["L1"]
    assert t.exit_reason == R.STOP and D(t.payload["exits"][0]["price"]) == 130  # high 140 crossed 130
    assert t.gross == D(-30) * 65


def test_trade_limit_and_capital():
    d = legs(entry_time="09:20", legs=[{}])
    ce = B.LegData(info("CE"), D(100), [bar(DAY, "09:20", 100, 101, 99, 100)], [])
    rs = B.run_cycle("C013", d, DAY, None, {1: ce}, {}, B.CycleParams(SIM, 10, D(1000), D(26500)))
    assert rs[0].reasons == [R.CAPITAL_EXCEEDED]
    rs = B.run_cycle("C013", d, DAY, None, {1: ce}, {}, B.CycleParams(SIM, 0, D(1_000_000), D(26500)))
    assert rs[0].reasons == [R.TRADE_LIMIT_REACHED]


def test_no_order_endpoint_in_the_legs_engines():
    import inspect

    from app.paper import legs as P

    for m in (P, B, R):
        src = inspect.getsource(m)
        assert not any(b in src for b in ("place_order", "modify_order", "cancel_order", "exit_positions",
                                          "place_basket_orders", "convert_position", "orderbook", "tradebook"))

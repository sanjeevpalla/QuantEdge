"""Premium-breakout (BTST) strategy kind and its backtest replay (spec §10.6, §12.6)."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.backtest import btst as B
from app.backtest.sim import OptBar, SimParams
from app.core.clock import IST
from app.options.chain import ContractInfo
from app.options.setups import SetupParams
from app.strategies.config import load_shared
from app.strategies.custom import Definition, PremiumBreakout, PremiumStrategy, build, parse_definition

DAY = date(2026, 12, 17)  # Thursday
NEXT = date(2026, 12, 18)  # Friday
MONDAY = date(2026, 12, 21)
EXPIRY = date(2026, 12, 22)
# zero spread and slippage, so fills equal the price levels and the arithmetic stays visible
SIM = SimParams(setup=SetupParams(brokerage_per_order=D(0)), spread_pct=D(0), slippage_ticks=0)


def defn(**kw) -> PremiumBreakout:
    return PremiumBreakout.model_validate({"kind": "premium_breakout"} | kw)


def q(strike, ot, premium, volume=100, oi=None) -> B.Quote:
    return B.Quote(D(strike), ot, D(str(premium)), datetime(2026, 12, 17, 3, 45, tzinfo=IST), volume, oi)


def bar(day: date, hhmm: str, o, h, low, c) -> OptBar:
    hh, mm = map(int, hhmm.split(":"))
    return OptBar(datetime.combine(day, time(hh, mm), tzinfo=IST), D(str(o)), D(str(h)), D(str(low)), D(str(c)), 10,
                  None)


def info(ot="CE", strike="26500", lot=65) -> ContractInfo:
    return ContractInfo(f"NSE:NIFTY:OPT:{EXPIRY}:{strike}:{ot}", "SYM", "NIFTY", EXPIRY, D(strike), ot, lot, D("0.05"))


def side(ot: str, premium, day_bars, next_bars=(), strike="26500") -> B.SideData:
    sel = B.Selection(q(strike, ot, premium), None, 5, 1)
    return B.SideData(info(ot, strike), sel, list(day_bars), list(next_bars))


def cycle(d, sides, next_day=NEXT, capital=D(1_000_000), max_trades=2, rejected=None):
    cp = B.CycleParams(SIM, max_trades, time(15, 20), capital)
    return B.run_cycle("C002", d, DAY, next_day, EXPIRY, sides, rejected or {}, cp)


def trades(rs):
    return [r for r in rs if r.outcome == "TRADE"]


# ---- definition ----------------------------------------------------------------------------------------------
def test_defaults_are_the_document_baseline():
    d = defn()
    assert (d.premium_min, d.premium_max, d.premium_target) == (D(50), D(75), D("62.5"))
    assert (d.entry_multiplier, d.stop_multiplier, d.selection_time) == (D("1.5"), D("0.5"), time(9, 20))
    assert d.policy.holding == "OVERNIGHT" and d.policy.exit_next_day_at == time(9, 25)
    assert d.direction == "BOTH" and d.expiry_min_days() == 1  # an expiry-day contract is skipped


@pytest.mark.parametrize("kw", [
    {"premium_target": 80},  # outside the band
    {"selection_time": "09:22"},  # not a 5-minute candle close
    {"selection_time": "09:15"},  # before the first candle closes
    {"entry_validity": "UNTIL_EXIT", "policy": {"holding": "INTRADAY"}},
    {"sides": ["CE", "CE"]},
    {"stop_multiplier": 1},
    {"policy": {"sizing": "RISK_BUDGET"}},  # no budget
])
def test_invalid_definitions(kw):
    with pytest.raises(ValidationError):
        defn(**kw)


def test_old_definitions_without_kind_still_parse_as_signal():
    raw = {"direction": "LONG", "conditions": [{"kind": "pattern", "pattern": "green"}]}
    assert isinstance(parse_definition(raw), Definition)
    assert isinstance(parse_definition({"kind": "premium_breakout", "sides": ["PE"]}), PremiumBreakout)
    s = build("C009", "BTST", 1, {"kind": "premium_breakout"}, load_shared(), DAY, "owner")
    assert isinstance(s, PremiumStrategy) and s.config.status == "READY" and s.scan([], None) == []


@pytest.mark.parametrize("und", ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"])
def test_premium_strategy_accepts_the_four_indices(und):
    assert parse_definition({"kind": "premium_breakout", "underlying": und}).underlying == und


def test_premium_strategy_rejects_an_unknown_index():
    with pytest.raises(ValidationError):
        parse_definition({"kind": "premium_breakout", "underlying": "SENSEX"})


# ---- selection -----------------------------------------------------------------------------------------------
def test_band_edges_are_inclusive_and_nearest_target_wins():
    d = defn()
    assert B.select([q(1, "CE", 50), q(2, "CE", 30)], "CE", d).quote.premium == D(50)
    assert B.select([q(1, "CE", 75), q(2, "CE", 40)], "CE", d).quote.premium == D(75)
    s = B.select([q(1, "CE", "49.95"), q(2, "CE", "75.05"), q(3, "CE", 20)], "CE", d)
    assert s.quote is None and s.reason == B.NO_ELIGIBLE_CONTRACT
    s = B.select([q(1, "CE", 90), q(2, "CE", 70), q(3, "CE", 58), q(4, "CE", 30)], "CE", d)
    assert s.quote.premium == D(58) and s.eligible == 2  # |58-62.5| < |70-62.5|


def test_tie_breaks_on_volume_then_lower_strike():
    d = defn()
    pe = [q(26000, "PE", 60, volume=5), q(26100, "PE", 65, volume=50), q(26300, "PE", 120)]
    assert B.select(pe, "PE", d).quote.strike == D(26100)
    pe = [q(26000, "PE", 60, volume=5), q(26100, "PE", 65, volume=5), q(26300, "PE", 120)]
    assert B.select(pe, "PE", d).quote.strike == D(26000)


def test_sides_are_independent():
    d = defn()
    quotes = [q(26500, "CE", 62), q(26600, "CE", 30), q(26000, "PE", 10)]
    assert B.select(quotes, "CE", d).quote.strike == D(26500)
    assert B.select(quotes, "PE", d).reason == B.NO_ELIGIBLE_CONTRACT


def test_selection_incomplete_when_stored_contracts_stop_above_target():
    # the furthest out-of-the-money call stored is still priced above 62.5: a further strike could be nearer
    s = B.select([q(26400, "CE", 120), q(26500, "CE", 70)], "CE", defn())
    assert s.quote is None and s.reason == B.SELECTION_DATA_INCOMPLETE


# ---- cycle ---------------------------------------------------------------------------------------------------
def test_entry_at_trigger_stop_from_fill_and_next_day_time_exit():
    d = defn(sides=["CE"])
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 70, 60, 68), bar(DAY, "10:00", 85, 92, 84, 91),
                         bar(DAY, "15:25", 100, 104, 99, 102)],
              [bar(NEXT, "09:15", 110, 115, 105, 112), bar(NEXT, "09:20", 112, 118, 111, 117),
               bar(NEXT, "09:25", 120, 121, 118, 119)])
    (t,) = trades(cycle(d, {"CE": ce}))
    assert t.payload["trigger"] == "90.0"  # exactly 1.5 x the frozen 60
    assert t.entry_ts == datetime.combine(DAY, time(10, 0), tzinfo=IST)
    assert D(t.payload["entries"][0]["price"]) == 90 and t.payload["stop"] == "45.00"
    assert t.exit_reason == "TIME_EXIT" and t.payload["held_overnight"] and t.payload["exit_date"] == "2026-12-18"
    assert t.exit_ts == datetime.combine(NEXT, time(9, 25), tzinfo=IST)
    assert t.gross == (D(120) - D(90)) * 65 and t.lots == 1


def test_gap_through_the_trigger_fills_at_the_open():
    d = defn(sides=["CE"])
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 66, 60, 65), bar(DAY, "09:25", 95, 99, 94, 98)],
              [bar(NEXT, "09:25", 100, 101, 99, 100)])
    (t,) = trades(cycle(d, {"CE": ce}))
    assert t.payload["entry_level"] == "95" and t.payload["entry_gap"] and "ENTRY_GAP" in t.payload["flags"]
    assert t.payload["stop"] == "47.50"


def test_overnight_gap_below_the_stop_loses_more_than_half():
    d = defn(sides=["CE"])
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90), bar(DAY, "15:25", 80, 82, 79, 80)],
              [bar(NEXT, "09:15", 30, 33, 28, 31), bar(NEXT, "09:25", 32, 33, 31, 32)])
    (t,) = trades(cycle(d, {"CE": ce}))
    assert t.exit_reason == "STOP" and t.payload["exit_level"] == "30" and "STOP_GAP" in t.payload["flags"]
    assert t.gross == (D(30) - D(90)) * 65 and t.overrun == (D(45) - D(30)) * 65


def test_entry_candle_reaching_the_stop_is_ambiguous_and_counted_as_stopped():
    d = defn(sides=["CE"])
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 92, 40, 50)], [bar(NEXT, "09:25", 50, 51, 49, 50)])
    (t,) = trades(cycle(d, {"CE": ce}))
    assert t.exit_reason == "STOP" and "AMBIGUOUS_BAR" in t.payload["flags"] and t.payload["exit_level"] == "45.00"


def test_one_stop_a_day_blocks_the_other_side_with_strategy_scope():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90), bar(DAY, "09:30", 60, 61, 40, 41)], strike="26500")
    pe = side("PE", 60, [bar(DAY, "09:20", 60, 61, 59, 60), bar(DAY, "09:30", 60, 61, 59, 60),
                         bar(DAY, "11:00", 85, 95, 84, 94)], [bar(NEXT, "09:25", 96, 97, 95, 96)], strike="26000")
    rs = cycle(defn(), {"CE": ce, "PE": pe})
    assert [t.payload["side"] for t in trades(rs)] == ["CE"]
    assert any(r.reasons == [B.DAY_STOP_LIMIT] and r.payload["side"] == "PE" for r in rs)
    rs = cycle(defn(stop_scope="PER_SIDE"), {"CE": ce, "PE": pe})
    assert sorted(t.payload["side"] for t in trades(rs)) == ["CE", "PE"]


def test_untriggered_entry_expires_at_the_close_or_stays_live_until_the_exit():
    day_bars = [bar(DAY, "09:20", 61, 70, 60, 68), bar(DAY, "15:25", 70, 72, 69, 71)]
    next_bars = [bar(NEXT, "09:15", 95, 99, 94, 98), bar(NEXT, "09:25", 100, 101, 99, 100)]
    rs = cycle(defn(sides=["CE"]), {"CE": side("CE", 60, day_bars, next_bars)})
    assert not trades(rs) and rs[0].reasons == [B.ENTRY_NOT_TRIGGERED]
    rs = cycle(defn(sides=["CE"], entry_validity="UNTIL_EXIT"), {"CE": side("CE", 60, day_bars, next_bars)})
    (t,) = trades(rs)
    assert "ENTRY_NEXT_SESSION" in t.payload["flags"] and t.payload["entry_level"] == "95"
    assert t.exit_ts == datetime.combine(NEXT, time(9, 25), tzinfo=IST)


def test_holiday_moves_the_exit_to_the_next_trading_day():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90)], [bar(MONDAY, "09:25", 99, 100, 98, 99)])
    (t,) = trades(cycle(defn(sides=["CE"]), {"CE": ce}, next_day=MONDAY))
    assert t.exit_ts == datetime.combine(MONDAY, time(9, 25), tzinfo=IST)


def test_intraday_policy_squares_off_the_same_day():
    d = defn(sides=["CE"], policy={"holding": "INTRADAY", "square_off": "15:00"})
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90), bar(DAY, "15:00", 99, 100, 98, 99)],
              [bar(NEXT, "09:25", 150, 151, 149, 150)])
    (t,) = trades(cycle(d, {"CE": ce}, next_day=None))
    assert t.exit_reason == "SQUARE_OFF" and t.payload["exit_level"] == "99" and not t.payload["held_overnight"]


def test_trade_limit_and_risk_budget_sizing():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90)], [bar(NEXT, "09:25", 99, 100, 98, 99)])
    pe = side("PE", 60, [bar(DAY, "09:30", 61, 91, 60, 90)], [bar(NEXT, "09:25", 99, 100, 98, 99)], strike="26000")
    rs = cycle(defn(policy={"holding": "OVERNIGHT"}), {"CE": ce, "PE": pe}, max_trades=1)  # the account's limit
    assert len(trades(rs)) == 1 and any(r.reasons == [B.TRADE_LIMIT_REACHED] for r in rs)
    # risk per lot = (90 - 45) x 65 = 2,925: a 6,000 budget buys 2 lots, capped by policy.lots = 5
    d = defn(sides=["CE"], policy={"holding": "OVERNIGHT", "sizing": "RISK_BUDGET", "risk_budget_inr": 6000,
                                   "lots": 5})
    (t,) = trades(cycle(d, {"CE": ce}))
    assert t.lots == 2 and t.payload["quantity"] == 130
    d = defn(sides=["CE"], policy={"holding": "OVERNIGHT", "sizing": "RISK_BUDGET", "risk_budget_inr": 1000})
    rs = cycle(d, {"CE": ce})
    assert rs[0].reasons == [B.RISK_BUDGET_TOO_SMALL]


def test_capital_must_cover_the_premium():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90)], [bar(NEXT, "09:25", 99, 100, 98, 99)])
    rs = cycle(defn(sides=["CE"]), {"CE": ce}, capital=D(5000))  # 90 x 65 = 5,850
    assert rs[0].reasons == [B.CAPITAL_EXCEEDED]


def test_report_counts_sides_and_flags():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90)], [bar(NEXT, "09:15", 30, 33, 28, 31)])
    rs = cycle(defn(), {"CE": ce}, rejected={"PE": (B.NO_ELIGIBLE_CONTRACT, None)})
    r = B.report(rs, {"NIFTY": {NEXT: D("-1.2")}})["C002"]
    assert r["entries"] == 1 and r["not_entered"] == {B.NO_ELIGIBLE_CONTRACT: 1} and r["stop_gaps"] == 1
    assert list(r["by_overnight_index_gap"]) == ["gap down (<-0.25%)"] and r["losses_beyond_stop"] == 1


def test_no_bar_after_the_exit_time_closes_on_the_last_price():
    ce = side("CE", 60, [bar(DAY, "09:20", 61, 91, 60, 90), bar(DAY, "15:25", 95, 96, 94, 95)], [])
    (t,) = trades(cycle(defn(sides=["CE"]), {"CE": ce}))
    assert t.exit_reason == "TIME_EXIT" and "EXIT_ON_LAST_PRICE" in t.payload["flags"]
    assert t.exit_ts == datetime.combine(DAY, time(15, 25), tzinfo=IST) and t.payload["exit_level"] == "95"
    (t,) = trades(cycle(defn(sides=["CE"]), {"CE": ce}, next_day=None))
    assert t.exit_reason == "DATA_END"


def test_selection_premium_bar_time():
    assert B._ist(DAY, time(9, 20)) - timedelta(minutes=5) == datetime(2026, 12, 17, 9, 15, tzinfo=IST)


def test_every_version_has_its_own_strategy_id():
    from app.settings.schema import is_strategy_id
    from app.strategies.custom import split_id, version_id

    assert [version_id("C002", n) for n in (1, 2, 17)] == ["C002", "C002v2", "C002v17"]
    assert split_id("C002") == ("C002", 1) and split_id("C002v17") == ("C002", 17)
    for bad in ("C002v1", "C002v0", "C002v02", "C02", "C002v123456", "S01"):
        assert split_id(bad) is None
    assert is_strategy_id("C002v3") and not is_strategy_id("C002v1") and len(version_id("C999", 99999)) == 10


def test_backtest_takes_an_account_per_strategy():
    from app.backtest.runner import BacktestRequest

    r = BacktestRequest(start_date=DAY, end_date=DAY, strategies=["S01", "C002"],
                        accounts={"C002": {"capital_inr": 300_000, "max_trades_per_day": 4}})
    assert r.account("C002").capital_inr == 300_000 and r.account("S01").capital_inr == 100_000
    for bad in ({"S01": {"max_trades_per_day": 3}}, {"S02": {}}):  # spec ceiling; a strategy not in the run
        with pytest.raises(ValidationError):
            BacktestRequest(start_date=DAY, end_date=DAY, strategies=["S01"], accounts=bad)
    old = BacktestRequest.model_validate({"start_date": DAY, "end_date": DAY, "strategies": ["S01", "S04"],
                                          "capital_inr": 200_000, "max_trades_per_day": 1})  # stored before v1.11
    assert [(old.account(s).capital_inr, old.account(s).max_trades_per_day) for s in ("S01", "S04")] == [
        (200_000, 1), (200_000, 1)]


def test_a_stored_policy_trade_limit_is_ignored():
    """Spec v1.11: the daily trade limit belongs to the strategy's account, not to its definition."""
    d = parse_definition({"kind": "premium_breakout", "policy": {"holding": "OVERNIGHT", "max_trades_per_day": 2}})
    assert not hasattr(d.policy, "max_trades_per_day") and d.policy.holding == "OVERNIGHT"

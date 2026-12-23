"""Phase 5: backtest reference data, contract discovery, event-driven simulation and metrics (spec §12)."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.backtest import sim as SIM
from app.backtest.contracts import ExpiryCalendar, contract_info, strikes_from_symbols, window
from app.backtest.metrics import compute, split_days
from app.backtest.reference import lot_size
from app.context.bars import Bar
from app.core.clock import IST
from app.options.setups import SetupParams
from app.risk.engine import DayRisk, RiskLimits

DAY = date(2026, 12, 15)
EXP = date(2026, 12, 22)


def ist(h, m, d=DAY):
    return datetime.combine(d, time(h, m), tzinfo=IST)


# ---- reference and contracts --------------------------------------------------------------------------------
def test_lot_sizes_are_dated_by_expiry_and_unknown_before_the_first_entry():
    assert lot_size("NIFTY", date(2026, 1, 6)) == 65
    assert lot_size("NIFTY", date(2025, 12, 23)) == 75 and lot_size("NIFTY", date(2025, 12, 30)) == 75
    assert lot_size("NIFTY", date(2025, 1, 2)) == 75 and lot_size("NIFTY", date(2024, 12, 19)) == 25
    assert lot_size("NIFTY", date(2025, 1, 30)) == 25  # monthly that kept the old lot
    assert lot_size("NIFTY", date(2024, 11, 28)) == 25 and lot_size("NIFTY", date(2024, 5, 2)) == 25
    assert lot_size("NIFTY", date(2024, 4, 25)) == 50 and lot_size("NIFTY", date(2021, 7, 29)) == 50
    assert lot_size("NIFTY", date(2021, 7, 22)) == 75 and lot_size("NIFTY", date(2018, 10, 25)) == 75
    assert lot_size("NIFTY", date(2018, 9, 27)) is None  # before the first entry
    assert lot_size("BANKNIFTY", date(2026, 1, 27)) == 30 and lot_size("BANKNIFTY", date(2025, 12, 30)) == 35
    assert lot_size("BANKNIFTY", date(2025, 7, 31)) == 35 and lot_size("BANKNIFTY", date(2025, 5, 29)) == 30
    assert lot_size("BANKNIFTY", date(2025, 6, 26)) is None  # sources disagree
    assert lot_size("BANKNIFTY", date(2025, 1, 29)) == 15 and lot_size("BANKNIFTY", date(2023, 7, 27)) == 15
    assert lot_size("BANKNIFTY", date(2023, 7, 20)) == 25 and lot_size("BANKNIFTY", date(2020, 7, 30)) == 25
    assert lot_size("BANKNIFTY", date(2020, 7, 23)) == 20 and lot_size("BANKNIFTY", date(2018, 11, 1)) == 20
    assert lot_size("BANKNIFTY", date(2018, 10, 25)) == 40 and lot_size("BANKNIFTY", date(2018, 10, 11)) == 40
    assert lot_size("BANKNIFTY", date(2018, 10, 4)) is None  # before the first entry
    assert lot_size("FINNIFTY", date(2021, 1, 14)) == 40 and lot_size("FINNIFTY", date(2024, 7, 23)) == 40
    assert lot_size("FINNIFTY", date(2024, 7, 30)) == 25 and lot_size("FINNIFTY", date(2025, 1, 28)) == 25
    assert lot_size("FINNIFTY", date(2025, 2, 25)) == 65 and lot_size("FINNIFTY", date(2026, 1, 27)) == 60
    assert lot_size("FINNIFTY", date(2020, 12, 31)) is None
    assert lot_size("MIDCPNIFTY", date(2022, 1, 25)) == 75 and lot_size("MIDCPNIFTY", date(2024, 7, 29)) == 50
    assert lot_size("MIDCPNIFTY", date(2025, 2, 24)) == 120 and lot_size("MIDCPNIFTY", date(2025, 6, 26)) == 120
    assert lot_size("MIDCPNIFTY", date(2025, 7, 31)) == 140 and lot_size("MIDCPNIFTY", date(2026, 1, 27)) == 120
    assert contract_info("NIFTY", date(2018, 9, 27), D(25000), "CE", "X") is None


def test_strikes_from_weekly_and_monthly_symbols():
    weekly = strikes_from_symbols("NIFTY", date(2026, 12, 15), False,
                                  ["NSE:NIFTY26D1525700CE", "NSE:NIFTY26D1525700PE", "NSE:NIFTY26D2225700CE"])
    assert weekly == {(D(25700), "CE"): "NSE:NIFTY26D1525700CE", (D(25700), "PE"): "NSE:NIFTY26D1525700PE"}
    monthly = strikes_from_symbols("BANKNIFTY", date(2026, 11, 23), True, ["NSE:BANKNIFTY26NOV60000CE"])
    assert monthly == {(D(60000), "CE"): "NSE:BANKNIFTY26NOV60000CE"}


def test_calendar_nearest_and_strike_window():
    cal = ExpiryCalendar("NIFTY", (date(2026, 12, 15), date(2026, 12, 22)), frozenset())
    assert cal.nearest(date(2026, 12, 15)) == date(2026, 12, 15)
    assert cal.nearest(date(2026, 12, 15), 1) == date(2026, 12, 22)
    assert cal.nearest(date(2026, 12, 23)) is None
    assert window([D(k) for k in range(25500, 26001, 50)], D(25710), 1) == [D(25650), D(25700), D(25750)]


# ---- simulator fixtures -------------------------------------------------------------------------------------
P = SIM.SimParams(setup=SetupParams(min_volume=1, max_quote_age_seconds=10**9), option_modes=("BUY_OPTIONS",))
LIMITS = RiskLimits(max_trades=2, lots_per_trade=1)


def timeline():
    return SIM._timeline(DAY)


def spot_bars(price=25710):
    return [Bar(t, D(price), D(price), D(price), D(price)) for t in timeline()]


def flat(premium):
    return [SIM.OptBar(t, D(premium), D(premium), D(premium), D(premium), 1000, 1_000_000) for t in timeline()]


def market(ce_overrides=None, strikes=(25650, 25700, 25750)):
    contracts, bars = {}, {}
    keys = []
    for k in strikes:
        info = contract_info("NIFTY", EXP, D(k), "CE", f"NSE:NIFTY26D22{k}CE")
        contracts[info.contract_key] = info
        tv = 100 - 0.3 * abs(k - 25710)
        bars[info.contract_key] = flat(round(max(25710 - k, 0) + tv, 1))
        keys.append(info.contract_key)
    atm = contract_info("NIFTY", EXP, D(25700), "CE", "x").contract_key
    for ts, bar in (ce_overrides or {}).items():
        bars[atm] = [bar(b) if b.ts == ts else b for b in bars[atm]]
    m = SIM.DayMarket(spot={"NIFTY": spot_bars()}, contracts=contracts, bars=bars)
    for t in timeline():
        m.windows[("NIFTY", t, P.min_days_to_expiry, P.setup.spread_width_strikes)] = (EXP, keys, [])
    return m, atm


def sig(h=9, m=20, key="k1", stop="25690", target="25750"):
    return SIM.SignalIn(key, "NIFTY", ("S01",), "LONG", ist(h, m), D(25710), D(stop), D(target) if target else None)


def run(signals, m, limits=LIMITS, p=P):
    return SIM.simulate_day(DAY, signals, m, DayRisk(DAY, D(10_000_000)), limits, p)


def bar_with(**kw):
    return lambda b: replace(b, **{k: D(v) for k, v in kw.items()})


# ---- simulator ----------------------------------------------------------------------------------------------
def test_target_exit_and_pnl_accounting():
    m, atm = market({ist(9, 30): bar_with(high=1000)})
    (res,), risk = run([sig()], m)
    assert res.outcome == "TRADE" and res.exit_reason == "TARGET" and res.lots >= 1
    assert res.entry_ts == ist(9, 25) and res.exit_ts == ist(9, 30)
    entry, exit_ = res.payload["entries"][0], res.payload["exits"][0]
    qty = res.lots * 65
    assert res.gross == (D(exit_["price"]) - D(entry["price"])) * qty
    assert res.net == res.gross - res.charges and res.r_multiple == (res.net / res.planned_risk).quantize(D("0.001"))
    assert risk.opened_trades == 1 and risk.open_risk == 0
    assert res.payload["trigger_model"] == "OPTION_PREMIUM"


def test_stop_exit_at_stop_level():
    m, atm = market({ist(9, 35): bar_with(low=1)})
    (res,), _ = run([sig()], m)
    assert res.exit_reason == "STOP" and D(res.payload["exits"][0]["mid"]) == D(res.payload["stop_premium"])
    assert res.net < 0


def test_gap_through_stop_fills_at_open_and_counts_the_overrun():
    m, atm = market({ist(9, 35): bar_with(open=5, high=5, low=5, close=5)})
    (res,), risk = run([sig()], m)
    assert res.exit_reason == "STOP" and D(res.payload["exits"][0]["mid"]) == 5
    assert res.overrun > 0 and -res.gross > res.planned_risk
    assert risk.realized_pnl == res.gross  # the full realised loss counts


def test_stop_and_target_in_one_bar_takes_the_stop():
    m, atm = market({ist(9, 30): bar_with(low=1, high=1000)})
    (res,), _ = run([sig()], m)
    assert res.exit_reason == "STOP"


def test_square_off_when_nothing_hits():
    m, _ = market()
    (res,), _ = run([sig()], m)
    assert res.exit_reason == "SQUARE_OFF" and res.exit_ts == ist(15, 20)


def test_missing_option_data_is_rejected_not_invented():
    m, atm = market()
    m.bars = {k: [] for k in m.bars}
    (res,), _ = run([sig()], m)
    assert res.outcome == "REJECTED" and "NO_OPTION_DATA" in res.reasons


def test_unknown_lot_size_rejects():
    m, _ = market()
    for k in list(m.windows):
        m.windows[k] = (EXP, [], [])
    (res,), _ = run([sig()], m)
    assert res.reasons == [SIM.LOT_SIZE_UNKNOWN]


def test_two_trade_limit_across_the_day():
    m, _ = market()
    out, risk = run([sig(9, 20, "a"), sig(9, 30, "b"), sig(9, 40, "c")], m)
    rejected = [r for r in out if r.outcome == "REJECTED"]
    assert risk.opened_trades == 2 and len(rejected) == 1 and "TRADE_LIMIT_REACHED" in rejected[0].reasons


def test_premium_over_capital_is_rejected():
    m, _ = market()
    (res,), _ = SIM.simulate_day(DAY, [sig()], m, DayRisk(DAY, D(1_000)), LIMITS, P)
    assert res.outcome == "REJECTED" and "CAPITAL_EXCEEDED" in res.reasons


def test_simulation_is_deterministic():
    m1, _ = market({ist(9, 35): bar_with(low=1)})
    m2, _ = market({ist(9, 35): bar_with(low=1)})
    a, _ = run([sig(9, 20, "a"), sig(9, 30, "b")], m1)
    b, _ = run([sig(9, 30, "b"), sig(9, 20, "a")], m2)  # input order must not matter
    assert [(r.signal.key, r.outcome, r.net, r.exit_reason) for r in a] == \
           [(r.signal.key, r.outcome, r.net, r.exit_reason) for r in b]


def test_signal_after_square_off_is_rejected():
    m, _ = market()
    (res,), _ = run([sig(15, 15)], m)
    assert res.reasons == ["AFTER_SQUARE_OFF"]


# ---- spot study ---------------------------------------------------------------------------------------------
def test_spot_study_stop_first_and_label():
    bars = spot_bars()
    bars = [replace(b, low=D(25680), high=D(25760)) if b.ts == ist(9, 30) else b for b in bars]
    (res,) = SIM.simulate_spot_day(DAY, [sig()], {"NIFTY": bars}, 2, P)
    assert res.exit_reason == "STOP" and res.net == D(25690) - D(25710)
    assert res.r_multiple == D("-1.000") and res.payload["label"] == SIM.SPOT_STUDY_LABEL


def test_spot_study_target():
    bars = [replace(b, high=D(25760)) if b.ts == ist(10, 0) else b for b in spot_bars()]
    (res,) = SIM.simulate_spot_day(DAY, [sig()], {"NIFTY": bars}, 2, P)
    assert res.exit_reason == "TARGET" and res.r_multiple == D("2.000")


# ---- metrics ------------------------------------------------------------------------------------------------
def _trade(net, d, key):
    s = replace(sig(key=key), candle_ts=ist(9, 20, d))
    return SIM.TradeResult(s, "TRADE", [], structure="SPOT", gross=D(net), net=D(net), r_multiple=D(net) / 10,
                           entry_ts=s.entry_ts, exit_reason="TARGET" if net > 0 else "STOP")


def test_metrics_summary_drawdown_and_rejections():
    days = [DAY + timedelta(days=i) for i in range(4)]
    res = [_trade(20, days[0], "a"), _trade(-10, days[1], "b"), _trade(-10, days[2], "c"), _trade(30, days[3], "d"),
           SIM.TradeResult(sig(key="e"), "REJECTED", ["RISK_OVER_TRADE_CAP", "BELOW_ONE_LOT"])]
    m = compute(res, days, spot_only=True, splits=split_days(days))
    o = m["overall"]
    assert o["trades"] == 4 and o["net_pnl"] == "30.00" and o["win_rate_pct"] == "50.00"
    assert o["profit_factor"] == "2.50" and o["expectancy"] == "7.50"
    assert m["max_drawdown"] == "20.00" and m["max_consecutive_losses"] == 2
    assert m["rejections_by_reason"]["RISK_OVER_TRADE_CAP"] == 1
    assert m["equity_curve"][-1]["cumulative"] == "30.00"
    assert set(m["splits"]) == {"train", "validation", "test"}


def test_metrics_spec_12_2_extras():
    """v1.15: wins and losses, gross profit and loss, streaks, best trade, return and utilisation on the starting
    capital, holding time and results by instrument."""
    days = [DAY + timedelta(days=i) for i in range(4)]
    res = [_trade(20, days[0], "a"), _trade(30, days[1], "b"), _trade(-10, days[2], "c"), _trade(5, days[3], "d")]
    for t in res:
        t.exit_ts = t.entry_ts + timedelta(minutes=30)
    m = compute(res, days, spot_only=True)
    o = m["overall"]
    assert (o["wins"], o["losses"], o["gross_profit"], o["gross_loss"]) == (3, 1, "55.00", "-10.00")
    assert m["max_consecutive_wins"] == 2 and m["best_trade"] == "30.00" and m["avg_holding_minutes"] == 30.0
    assert m["trading_days"] == 4 and m["days_traded"] == 4 and "return_pct" not in m  # spot: no capital
    assert m["by"]["instrument"]["NIFTY SPOT"]["trades"] == 4


def test_backtest_config_validates():
    from app.settings.schema import BacktestConfig, StrategiesSection

    assert BacktestConfig().mode == "OPTIONS" and BacktestConfig().account is None
    with pytest.raises(ValueError):
        BacktestConfig(start_date=date(2026, 2, 1), end_date=date(2026, 1, 1))
    with pytest.raises(ValueError):
        StrategiesSection(backtests={"X99": {}})
    with pytest.raises(ValueError):  # a book strategy keeps the spec trade ceiling in its backtest account too
        StrategiesSection(backtests={"S01": {"account": {"max_trades_per_day": 5}}})
    assert StrategiesSection(backtests={"C001": {"underlyings": ["NIFTY"]}}).backtests["C001"].underlyings == ["NIFTY"]


def test_split_days_are_chronological():
    days = [DAY + timedelta(days=i) for i in range(10)]
    s = split_days(days)
    assert s["train"] == (days[0], days[5]) and s["validation"] == (days[6], days[7])
    assert s["test"] == (days[8], days[9])


def test_rate_limiter_spaces_requests():
    from app.broker.fyers.history import RateLimiter
    t = [0.0]
    slept = []
    lim = RateLimiter(per_second=2, per_minute=3, clock=lambda: t[0],
                      sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(4):
        lim.acquire()
    assert slept[0] == pytest.approx(1.0)  # third call waits out the 1-second window
    assert t[0] == pytest.approx(60.0)  # fourth call waits out the 60-second window


def test_rate_limited_reply_is_retried_then_returned():
    from app.broker.fyers.history import RateLimiter, call_limited
    lim = RateLimiter(clock=lambda: 0.0, sleep=lambda s: None)
    replies = iter([{"s": "error", "message": "You've reached your API request limit."}, {"s": "ok", "candles": []}])
    assert call_limited(lim, lambda: next(replies), waits=(0.0,)) == {"s": "ok", "candles": []}
    always = {"s": "error", "code": 429, "message": "x"}
    assert call_limited(lim, lambda: always, waits=(0.0, 0.0)) == always


# ---- rulebook 0.18: pivot trailing stop, no fixed target exit ------------------------------------------------
from app.risk.trailing import option_stop, trail_levels, trail_stop  # noqa: E402

LEVELS = [D(25600), D(25680), D(25700), D(25740), D(25800)]  # S1, P, TC, R1, R2
TRAIL = replace(P, trailing=True, use_target_exit=False)


def test_trail_stop_steps_behind_crossed_pivots_and_never_loosens():
    assert trail_stop("LONG", D(25710), D(25690), D(25720), LEVELS) == D(25690)  # nothing crossed
    assert trail_stop("LONG", D(25710), D(25690), D(25745), LEVELS) == D(25700)  # over R1 -> TC
    assert trail_stop("LONG", D(25710), D(25700), D(25805), LEVELS) == D(25740)  # over R2 -> R1
    assert trail_stop("LONG", D(25710), D(25740), D(25745), LEVELS) == D(25740)  # never back
    assert trail_stop("SHORT", D(25710), D(25730), D(25670), LEVELS) == D(25700)  # under P -> TC
    assert trail_stop("SHORT", D(25710), D(25700), D(25590), LEVELS) == D(25680)  # under S1 -> P


def test_trail_levels_from_pivots_and_cpr():
    lv = trail_levels({"pp": D(25680), "r1": D(25740), "s1": D(25600)}, D(25700), D(25660), ["pp", "r1", "cpr_top"])
    assert lv == [D(25680), D(25700), D(25740)]


def test_option_stop_rises_with_the_spot_stop():
    args = dict(strike=D(25700), call=True, expiry=EXP, iv=0.15, rate=0.065, now=ist(10, 0),
                half_spread=D("0.5"), tick=D("0.05"))
    assert option_stop(spot_stop=D(25740), **args) > option_stop(spot_stop=D(25700), **args)


def _trail_market(overrides=None):
    m, atm = market(overrides)
    m.spot["NIFTY"] = [replace(b, close=D(25750), high=D(25750)) if b.ts == ist(9, 30) else b
                       for b in m.spot["NIFTY"]]
    m.trail_levels = {"NIFTY": LEVELS}
    return m, atm


def test_no_target_exit_and_stop_trails_after_a_close_beyond_r1():
    m, _ = _trail_market({ist(9, 30): bar_with(high=1000)})  # would have hit the 2R premium
    (res,), _ = run([sig()], m, p=TRAIL)
    assert res.exit_reason == "SQUARE_OFF"
    assert res.payload["trail"][0]["spot_stop"] == "25700"
    assert D(res.payload["final_stop_premium"]) > D(res.payload["stop_premium"])


def test_trailed_stop_is_hit_from_the_next_bar():
    m, _ = _trail_market()
    (first,), _ = run([sig()], m, p=TRAIL)
    old, new = D(first.payload["stop_premium"]), D(first.payload["final_stop_premium"])
    between = (old + new) / 2
    m2, _ = _trail_market({ist(9, 40): bar_with(low=between)})
    (res,), _ = run([sig()], m2, p=TRAIL)
    assert res.exit_reason == "STOP" and res.exit_ts == ist(9, 40)
    m3, _ = _trail_market({ist(9, 40): bar_with(low=between)})
    (plain,), _ = run([sig()], m3, p=replace(TRAIL, trailing=False))
    assert plain.exit_reason == "SQUARE_OFF"  # without trailing the original stop is never reached



def _spot(m, ts, **kw):
    m.spot["NIFTY"] = [replace(b, **{k: D(v) for k, v in kw.items()}) if b.ts == ts else b for b in m.spot["NIFTY"]]


def test_index_trigger_ignores_an_option_dip_while_the_index_holds():
    m, _ = market({ist(9, 35): bar_with(low=1)})  # the option prints through its stop; the index never moves
    (opt,), _ = run([sig()], m)
    assert opt.exit_reason == "STOP"
    for model in ("UNDERLYING_TOUCH", "UNDERLYING_CLOSE"):
        m, _ = market({ist(9, 35): bar_with(low=1)})
        (res,), _ = run([sig()], m, p=replace(P, trigger_model=model))
        assert res.exit_reason == "SQUARE_OFF" and res.payload["trigger_model"] == model


def test_index_touch_sells_at_the_option_bar_low():
    m, atm = market({ist(9, 40): bar_with(low=80)})
    _spot(m, ist(9, 40), low=25689)  # trades 1 point through the 25690 stop
    (res,), _ = run([sig()], m, p=replace(P, trigger_model="UNDERLYING_TOUCH"))
    assert res.exit_reason == "STOP" and res.exit_ts == ist(9, 40) and D(res.payload["exits"][0]["mid"]) == 80


def test_index_touch_gap_sells_at_the_option_open():
    m, atm = market({ist(9, 40): bar_with(open=70, low=60)})
    _spot(m, ist(9, 40), open=25680, low=25675)
    (res,), _ = run([sig()], m, p=replace(P, trigger_model="UNDERLYING_TOUCH"))
    assert res.exit_reason == "STOP" and D(res.payload["exits"][0]["mid"]) == 70


def test_index_close_needs_a_close_beyond_and_sells_next_open():
    m, _ = market({ist(9, 45): bar_with(open=75)})
    _spot(m, ist(9, 40), low=25680)  # a wick through the stop, closing back above: no exit
    _spot(m, ist(9, 50), low=25680, close=25685)  # closes beyond
    (res,), _ = run([sig()], m, p=replace(P, trigger_model="UNDERLYING_CLOSE"))
    assert res.exit_reason == "STOP" and res.exit_ts == ist(9, 55)
    m, _ = market({ist(9, 45): bar_with(open=75)})
    _spot(m, ist(9, 40), close=25685)
    (res,), _ = run([sig()], m, p=replace(P, trigger_model="UNDERLYING_CLOSE"))
    assert res.exit_ts == ist(9, 45) and D(res.payload["exits"][0]["mid"]) == 75


def test_index_trigger_uses_the_trailed_spot_stop():
    m, _ = _trail_market()
    _spot(m, ist(9, 45), low=25699)  # below the trailed stop 25700, above the original 25690
    (res,), _ = run([sig()], m, p=replace(TRAIL, trigger_model="UNDERLYING_TOUCH"))
    assert res.exit_reason == "STOP" and res.exit_ts == ist(9, 45)

def test_spot_study_trailing_and_no_target():
    bars = spot_bars()
    bars = [replace(b, close=D(25750), high=D(25760)) if b.ts == ist(9, 30) else b for b in bars]
    bars = [replace(b, low=D(25695)) if b.ts == ist(9, 45) else b for b in bars]
    (res,) = SIM.simulate_spot_day(DAY, [sig()], {"NIFTY": bars}, 2, TRAIL, {"NIFTY": LEVELS})
    assert res.exit_reason == "STOP" and res.net == D(25700) - D(25710)
    assert res.payload["trail"][0]["spot_stop"] == "25700"
    (plain,) = SIM.simulate_spot_day(DAY, [sig()], {"NIFTY": bars}, 2, replace(TRAIL, trailing=False))
    assert plain.exit_reason == "SQUARE_OFF"  # 2R reached at 09:30 is not an exit


def test_data_span_flags_a_request_past_the_stored_history():
    from app.backtest.runner import data_span

    # Recorded span (new runs): asked from 2025-01-01, data only from 2026-07-23.
    cov = {"spot": {"days_with_candles": 102, "days_missing": [], "weekdays_requested": 512,
                    "first_day": "2026-07-23", "last_day": "2026-12-18"}}
    s = data_span(date(2025, 1, 1), date(2026, 12, 19), date(2026, 12, 21), ["NIFTY"], cov)
    assert s["partial"] and s["data_from"] == "2026-07-23" and s["weekdays_without_data"] == 410
    # Whole period held, Friday end, run on Sunday: not partial.
    s = data_span(date(2026, 7, 23), date(2026, 12, 18), date(2026, 12, 20), ["NIFTY"], cov)
    assert not s["partial"]
    # Older runs: reconstructed from days_missing; a day missing for one index only still has data.
    old = {"spot": {"days_with_candles": 2, "days_missing": ["NIFTY:2026-12-14", "BANKNIFTY:2026-12-14",
                                                           "NIFTY:2026-12-15"]}}
    s = data_span(date(2026, 12, 14), date(2026, 12, 16), date(2026, 12, 17), ["NIFTY", "BANKNIFTY"], old)
    assert (s["data_from"], s["data_to"]) == ("2026-12-15", "2026-12-16")
    # No data at all.
    none = {"spot": {"days_with_candles": 0, "days_missing": ["NIFTY:2025-01-01"]}}
    assert data_span(date(2025, 1, 1), date(2025, 1, 1), date(2026, 12, 21), ["NIFTY"], none)["partial"]


# ---- provider daily limit: stop instead of sending (and recording) thousands of refused requests --------------
DAILY = {"s": "error", "code": 429,
         "message": "You've reached the Standard plan limit of 5,000 requests/day. Upgrade to Prime."}


def test_daily_limit_reply_raises_without_retrying():
    from app.broker.fyers.history import ProviderLimitReached, RateLimiter, call_limited
    calls = []
    lim = RateLimiter(clock=lambda: 0.0, sleep=lambda s: None)
    with pytest.raises(ProviderLimitReached, match="requests/day"):
        call_limited(lim, lambda: (calls.append(1), DAILY)[1], waits=(0.0, 0.0))
    assert len(calls) == 1


def test_per_minute_limit_replies_are_retried():
    from app.broker.fyers.history import RateLimiter, call_limited, is_rate_limited
    assert is_rate_limited({"s": "error", "message": "Too many requests. Please try again later."})
    assert is_rate_limited({"s": "error", "message": "You've reached the Standard plan limit of 50 requests/minute."})
    lim = RateLimiter(clock=lambda: 0.0, sleep=lambda s: None)
    busy = {"s": "error", "message": "Too many requests. Please try again later."}
    replies = iter([busy, {"s": "ok", "candles": []}])
    assert call_limited(lim, lambda: next(replies), waits=(0.0,)) == {"s": "ok", "candles": []}


def test_options_backfill_stops_at_the_daily_limit(monkeypatch):
    import app.backtest.data as data
    from app.broker.fyers.history import ProviderLimitReached

    class Cal:
        expiries = [DAY + timedelta(days=3)]
        monthly: set = set()

    syms = {(D(k), ot): f"S{k}{ot}" for k in (100, 200) for ot in ("CE", "PE")}
    monkeypatch.setattr(data, "spot_ranges", lambda *a: {DAY: (D(150), D(150))})
    monkeypatch.setattr(data, "calendar", lambda *a, **k: Cal)
    monkeypatch.setattr(data, "contract_symbols", lambda *a: syms)
    monkeypatch.setattr(data, "get_or_create", lambda db, spec: SimpleNamespace(id=spec.contract_key))
    calls = []

    def ingest(*a, **k):
        calls.append(a[4])
        if len(calls) == 2:
            raise ProviderLimitReached("limit of 5,000 requests/day")
        return SimpleNamespace(requests_made=1, error=None, statuses={DAY.isoformat(): "COMPLETE"})

    monkeypatch.setattr(data, "ingest_range", ingest)
    db = SimpleNamespace(commit=lambda: None)
    client = SimpleNamespace(get_contract_history=None, get_history=None)
    out = data.backfill_options(db, client, "NIFTY", DAY, DAY, DAY + timedelta(days=10), log=lambda m: None)
    assert len(calls) == 2  # nothing is requested after the limit
    assert out["requests"] == 1 and out["contracts"] == 4
    assert "requests/day" in out["stopped"]


def test_futures_backfill_covers_each_contract_life_and_stops_at_the_daily_limit(monkeypatch):
    import app.backtest.data as data
    from app.broker.fyers.history import ProviderLimitReached

    e1, e2, e3 = date(2024, 1, 25), date(2024, 2, 29), date(2024, 3, 28)
    syms = {e1: "NSE:NIFTY24JANFUT", e2: "NSE:NIFTY24FEBFUT", e3: "NSE:NIFTY24MARFUT"}
    monkeypatch.setattr(data, "calendar", lambda *a, **k: None)
    monkeypatch.setattr(data, "futures_symbols", lambda *a: syms)
    monkeypatch.setattr(data, "get_or_create", lambda db, spec: SimpleNamespace(id=spec.contract_key))
    calls = []

    def ingest(db, fetch, provider, iid, sym, tf, a, b, raw):
        calls.append((sym, a, b))
        if sym.endswith("MARFUT"):
            raise ProviderLimitReached("limit of 5,000 requests/day")
        return SimpleNamespace(requests_made=1, error=None, statuses={a.isoformat(): "COMPLETE"})

    monkeypatch.setattr(data, "ingest_range", ingest)
    db = SimpleNamespace(commit=lambda: None, scalars=lambda q: [e1, e2, e3])
    client = SimpleNamespace(get_contract_history=None, get_history=None)
    out = data.backfill_futures(db, client, "NIFTY", date(2023, 11, 1), date(2024, 3, 15), date(2024, 12, 1),
                                log=lambda m: None)
    assert calls[0] == ("NSE:NIFTY24JANFUT", date(2023, 11, 1), e1)  # clipped to the requested start
    assert calls[1] == ("NSE:NIFTY24FEBFUT", e2 - timedelta(days=data.FUTURES_LIFE_DAYS), e2)
    assert calls[2][2] == date(2024, 3, 15)  # clipped to the requested end
    assert out["requests"] == 2 and "requests/day" in out["stopped"]


def test_weekly_symbols_parse_even_when_the_calendar_flags_the_expiry_monthly():
    from app.backtest.data import contract_symbols
    syms = ["NSE:FINNIFTY2111412500CE", "NSE:FINNIFTY2111412500PE"]
    row = SimpleNamespace(symbols=syms)
    db = SimpleNamespace(scalars=lambda q: SimpleNamespace(first=lambda: row))
    out = contract_symbols(db, None, "FINNIFTY", date(2021, 1, 14), True, date(2026, 12, 22))
    assert out == {(D(12500), "CE"): syms[0], (D(12500), "PE"): syms[1]}


# ---- strategy builder: a strategy's own option plan ---------------------------------------------------------
def test_signal_option_plan_picks_its_own_strike():
    m, atm = market({ist(9, 30): bar_with(high=1000)})
    own = SIM.SignalOptions(("BUY_OPTIONS",), "ITM1", "ATM", P.setup.spread_width_strikes, P.min_days_to_expiry)
    (res,), _ = run([replace(sig(), strategy_ids=("C001",), options=own)], m)
    assert res.outcome == "TRADE" and "25650" in res.payload["entries"][0]["contract_key"]  # ITM1 call
    (base,), _ = run([sig()], market({ist(9, 30): bar_with(high=1000)})[0])
    assert "25700" in base.payload["entries"][0]["contract_key"]  # the run's ATM default


def test_signal_option_plan_uses_its_own_expiry_rule():
    m, _ = market()
    later = SIM.SignalOptions(("BUY_OPTIONS",), "ATM", "ATM", P.setup.spread_width_strikes, 3)
    (res,), _ = run([replace(sig(), options=later)], m)
    assert res.outcome == "REJECTED" and res.reasons == ["NO_EXPIRY"]  # no contracts prepared for that rule


def test_live_signals_use_a_custom_strategy_option_plan():
    from types import SimpleNamespace

    from app.options.service import with_strategy_options
    from app.settings.schema import AppConfig

    plan = {"modes": ["DEFINED_RISK_SELLING"], "strike_selection": "OTM1", "spread_short_strike": "OTM1",
            "spread_width_strikes": 2, "min_days_to_expiry": 1}
    rows = {("C001", 1): SimpleNamespace(definition={}), ("C001", 2): SimpleNamespace(definition={"options": plan}),
            ("C002", 1): SimpleNamespace(definition={})}
    db = SimpleNamespace(get=lambda _model, key: rows.get(key))
    base = AppConfig()

    cfg, src = with_strategy_options(db, SimpleNamespace(strategy_ids=["C001v2"], strategy_id="C001v2"), base)
    o = cfg.options
    assert src == "STRATEGY:C001v2" and o.modes == ["DEFINED_RISK_SELLING"] and o.default_strike_selection == "OTM1"
    assert (o.spread_short_strike, o.spread_width_strikes, o.min_days_to_expiry) == ("OTM1", 2, 1)
    assert base.options.modes == ["BUY_OPTIONS", "DEFINED_RISK_SELLING"]  # Settings untouched
    for ids in (["C001"], ["C002"], ["S01"], ["C001v2", "S01"]):  # each version its own plan; book; merged
        cfg, src = with_strategy_options(db, SimpleNamespace(strategy_ids=ids, strategy_id=ids[0]), base)
        assert src == "SETTINGS" and cfg is base

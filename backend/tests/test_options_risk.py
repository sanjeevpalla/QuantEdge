"""Phase 4: charges, pricing, chain parsing, setups and the risk engine (spec §18.1)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.options import setups as S
from app.options.chain import ChainSnapshot, ContractInfo, OptionQuote, parse_fyers_chain, select_expiry
from app.options.charges import order_charges, schedule_for
from app.options.pricing import bs_price, implied_vol
from app.risk import engine as R

NOW = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)  # 09:30 IST, Monday
EXP = date(2026, 12, 22)
P = S.SetupParams()


def contract(strike, ot, lot=65, und="NIFTY", exp=EXP):
    return ContractInfo(f"NSE:{und}:OPT:{exp}:{strike}:{ot}", f"NSE:{und}X{strike}{ot}", und, exp, D(strike), ot,
                        lot, D("0.05"))


def quote(strike, ot, bid, ask, oi=1_000_000, vol=1_000_000, ts=NOW, lot=65):
    return OptionQuote(contract(strike, ot, lot), None if bid is None else D(str(bid)),
                       None if ask is None else D(str(ask)), D(str(ask or 0)), oi, vol, ts)


def chain(spot=25710, quotes=None):
    if quotes is None:
        quotes = []
        for k in (25600, 25650, 25700, 25750, 25800):
            tv = 60 - 0.3 * abs(k - spot)  # time value falls away from the money
            c, p = max(spot - k, 0) + tv, max(k - spot, 0) + tv
            quotes += [quote(k, "CE", round(c, 1), round(c, 1) + 0.5), quote(k, "PE", round(p, 1), round(p, 1) + 0.5)]
    return ChainSnapshot("NIFTY", EXP, D(spot), NOW, tuple(quotes), "TEST")


# ---- charges ------------------------------------------------------------------------------------------------
def test_charges_one_lot_round_trip_after_april_2026():
    c = order_charges(D("6500"), D("5200"), 2, D("20"), date(2026, 12, 21))  # buy 100 x 65, sell 80 x 65
    assert c.brokerage == 40
    assert c.stt == D("7.80")  # 0.15% of 5200
    assert c.stamp == D("0.195")  # 0.003% of 6500
    turnover = D("11700")
    gst = (40 + turnover * D("0.0355299") / 100 + turnover * D("0.009") / 100 + turnover * 10 / 10_000_000
           + turnover * D("0.01") / 10_000_000) * D("0.18")
    assert abs(c.gst - gst) < D("0.0001")
    assert c.total > c.brokerage and not c.approximate


def test_charges_use_the_rate_in_force_on_the_trade_date():
    assert schedule_for(date(2026, 3, 31))[0].stt_sell_pct == D("0.10")
    assert schedule_for(date(2026, 4, 1))[0].stt_sell_pct == D("0.15")
    assert schedule_for(date(2023, 1, 2))[1] is True  # older than every schedule: flagged approximate


# ---- pricing ------------------------------------------------------------------------------------------------
def test_implied_vol_round_trip_and_put_call_monotonic():
    t = 2 / 365
    price = bs_price(25700, 25700, t, 0.12, 0.065, True)
    assert abs(implied_vol(price, 25700, 25700, t, 0.065, True) - 0.12) < 1e-4
    assert bs_price(25600, 25700, t, 0.12, 0.065, True) < price  # call loses value as spot falls
    assert implied_vol(0.01, 25700, 25000, t, 0.065, True) is None  # below intrinsic: unpriceable


# ---- chain --------------------------------------------------------------------------------------------------
FYERS_PAYLOAD = {"s": "ok", "code": 200, "data": {"optionsChain": [
    {"strike_price": -1, "option_type": "", "ltp": 25728.55, "symbol": "NSE:NIFTY50-INDEX"},
    {"strike_price": 25650, "option_type": "PE", "bid": 57.8, "ask": 58.35, "ltp": 58.35, "oi": 3844230,
     "volume": 186068350, "symbol": "NSE:NIFTY26D2225650PE"},
    {"strike_price": 25650, "option_type": "CE", "bid": 0, "ask": 180.85, "ltp": 179.55, "oi": 1348815,
     "volume": 158643290, "symbol": "NSE:NIFTY26D2225650CE"},
    {"strike_price": 25700, "option_type": "CE", "bid": 150, "ask": 151, "symbol": "NSE:UNKNOWN"}]}}


def test_parse_fyers_chain_maps_symbols_and_never_treats_zero_as_a_price():
    contracts = {"NSE:NIFTY26D2225650PE": contract(25650, "PE"), "NSE:NIFTY26D2225650CE": contract(25650, "CE")}
    snap = parse_fyers_chain(FYERS_PAYLOAD, contracts, "NIFTY", EXP, NOW)
    assert snap.spot == D("25728.55")
    assert len(snap.quotes) == 2 and snap.unmapped_symbols == ("NSE:UNKNOWN",)
    ce = snap.quote(D(25650), "CE")
    assert ce.bid is None and ce.mid is None  # zero bid = missing


def test_parse_fyers_chain_error():
    with pytest.raises(ValueError):
        parse_fyers_chain({"s": "error", "message": "token expired"}, {}, "NIFTY", EXP, NOW)


def test_select_expiry_nearest_listed():
    listed = [date(2026, 12, 22), date(2026, 12, 29)]
    assert select_expiry(listed, date(2026, 12, 21)) == date(2026, 12, 22)
    assert select_expiry(listed, date(2026, 12, 22)) == date(2026, 12, 22)  # expiry day itself is eligible
    assert select_expiry(listed, date(2026, 12, 22), min_days_to_expiry=1) == date(2026, 12, 29)
    assert select_expiry(listed, date(2026, 12, 30)) is None


@pytest.mark.parametrize(("policy", "ot", "expected"), [
    ("ATM", "CE", 25700), ("ITM1", "CE", 25650), ("OTM1", "CE", 25750),
    ("ITM1", "PE", 25750), ("OTM1", "PE", 25650)])
def test_strike_selection(policy, ot, expected):
    assert S._strike_for(chain(), policy, ot) == expected


# ---- liquidity ----------------------------------------------------------------------------------------------
def test_liquidity_reasons():
    assert S.liquidity_reasons(None, P, NOW, True) == [S.CONTRACT_NOT_LISTED]
    assert S.liquidity_reasons(quote(25700, "CE", None, 60), P, NOW, True) == [S.NO_BID_ASK]
    stale = quote(25700, "CE", 60, 60.5, ts=NOW - timedelta(seconds=30))
    assert S.QUOTE_STALE in S.liquidity_reasons(stale, P, NOW, True)
    assert S.SPREAD_TOO_WIDE in S.liquidity_reasons(quote(25700, "CE", 50, 60), P, NOW, True)
    assert S.LOW_OPEN_INTEREST in S.liquidity_reasons(quote(25700, "CE", 60, 60.5, oi=10), P, NOW, True)
    assert S.LOW_VOLUME in S.liquidity_reasons(quote(25700, "CE", 60, 60.5, vol=10), P, NOW, True)
    assert S.PREMIUM_OUT_OF_RANGE in S.liquidity_reasons(quote(25700, "CE", 5, 5.05), P, NOW, True)
    assert S.liquidity_reasons(quote(25700, "CE", 60, 60.5), P, NOW, True) == []


# ---- long option --------------------------------------------------------------------------------------------
def test_long_call_stop_is_repriced_with_buffer_and_ticks():
    st = S.build_long_option(chain(), "LONG", D("25690"), D("25750"), P, NOW)
    assert st.valid, st.reasons
    assert st.structure == "LONG_CALL" and st.legs[0].quote.contract.strike == 25700
    assert st.entry_premium == D("67.55")  # ask 67.50 + 1 tick
    assert st.stop_premium < st.entry_premium and (st.stop_premium / D("0.05")) % 1 == 0
    distance = st.entry_premium - st.stop_premium
    assert st.risk_per_unit == distance * D("1.2")  # 20% gap buffer (spec §11.2)
    assert st.target_premium > st.entry_premium
    assert st.risk_for(1) == st.risk_per_unit * 65 + st.charges_for(1).total
    assert st.capital_for(1) == st.entry_premium * 65 + st.charges_for(1).total
    assert st.pricing["iv_source"] == "BID"


def test_long_put_for_bearish_signal():
    st = S.build_long_option(chain(), "SHORT", D("25730"), None, P, NOW)
    assert st.structure == "LONG_PUT" and st.valid
    assert st.breakeven == D(25700) - st.entry_premium


def test_stop_inside_spread_is_rejected():
    now_basis = replace(P, reprice_at_square_off=False)
    st = S.build_long_option(chain(), "LONG", D("25709.9"), None, now_basis, NOW)  # 0.1-point spot stop
    assert S.STOP_INSIDE_SPREAD in st.reasons


def test_target_is_priced_now_and_no_reward_is_rejected():
    st = S.build_long_option(chain(), "LONG", D("25690"), D("25750"), P, NOW)
    nb = replace(P, reprice_at_square_off=False)
    now_basis = S.build_long_option(chain(), "LONG", D("25690"), D("25750"), nb, NOW)
    assert st.target_premium == now_basis.target_premium  # the target never loses time value to square-off
    assert st.stop_premium <= now_basis.stop_premium  # the stop does
    tiny = S.build_long_option(chain(), "LONG", D("25690"), D("25700.5"), P, NOW)  # target inside the spread
    assert S.NO_OPTION_REWARD in tiny.reasons


def test_long_option_without_quote_is_rejected():
    st = S.build_long_option(chain(quotes=[]), "LONG", D("25690"), None, P, NOW)
    assert st.reasons == [S.CONTRACT_NOT_LISTED]


# ---- credit spread ------------------------------------------------------------------------------------------
def test_bull_put_spread_width_based_max_loss():
    st = S.build_credit_spread(chain(), "LONG", P, NOW)
    assert st.valid, st.reasons
    short, long_ = st.legs
    assert (short.side, short.quote.contract.strike, long_.quote.contract.strike) == ("SELL", 25700, 25650)
    credit = short.fill - long_.fill
    assert st.entry_premium == credit and st.risk_per_unit == D(50) - credit
    assert st.breakeven == D(25700) - credit and st.max_profit_per_unit == credit
    assert st.margin_per_lot == D(50) * 65


def test_bear_call_spread_strikes():
    st = S.build_credit_spread(chain(), "SHORT", P, NOW)
    assert [leg.quote.contract.strike for leg in st.legs] == [25700, 25750]
    assert st.structure == "BEAR_CALL_SPREAD"


# ---- risk engine --------------------------------------------------------------------------------------------
LIMITS = R.RiskLimits.from_pcts(D(100_000), 0.5, 1.0, 2, 10)
OK = R.Health(True, True, True, True)
DAY = R.DayRisk(date(2026, 12, 21), D(100_000))


def cheap_setup(risk_per_unit="2", entry="20"):
    """A long call whose one-lot risk is about ₹130 plus charges."""
    st = S.build_long_option(chain(), "LONG", D("25690"), None, P, NOW)
    st.entry_premium = D(entry)
    st.risk_per_unit = D(risk_per_unit)
    st._charge_basis = (D(entry) * 65, (D(entry) - D(risk_per_unit)) * 65, 2)
    return st


def test_limits_from_capital():
    assert (LIMITS.per_trade_cap, LIMITS.daily_loss_limit) == (D(500), D(1000))


def test_sizes_whole_lots_within_the_trade_cap():
    st = cheap_setup()
    d = R.evaluate(st, DAY, LIMITS, OK, D(100_000))
    assert d.allowed and d.lots >= 1 and d.risk_inr <= 500
    assert st.risk_for(d.lots + 1) > 500 or d.lots == LIMITS.max_lots


def test_one_lot_over_the_cap_is_rejected_not_rounded():
    st = cheap_setup(risk_per_unit="10")  # 650 per lot
    d = R.evaluate(st, DAY, LIMITS, OK, D(100_000))
    assert not d.allowed and R.RISK_OVER_TRADE_CAP in d.reasons and R.BELOW_ONE_LOT in d.reasons


def test_spread_over_cap_has_its_own_reason():
    st = S.build_credit_spread(chain(), "LONG", P, NOW)
    d = R.evaluate(st, DAY, LIMITS, OK, D(100_000))
    assert R.SPREAD_MAX_LOSS_OVER_CAP in d.reasons  # 50-point width x 65 is far above ₹500


def test_shared_daily_budget_after_a_loss():
    day = replace(DAY, opened_trades=1, realized_pnl=D(-700))
    assert day.remaining_daily_risk(LIMITS) == 300
    d = R.evaluate(cheap_setup(risk_per_unit="4"), day, LIMITS, OK, D(100_000))  # ~₹300+ per lot
    assert d.lots <= 1 and (not d.allowed or d.risk_inr <= 300)


def test_open_risk_reduces_the_budget_and_profits_do_not_enlarge_it():
    assert replace(DAY, open_risk=D(450)).remaining_daily_risk(LIMITS) == 550
    assert replace(DAY, realized_pnl=D(5000)).remaining_daily_risk(LIMITS) == 1000


def test_trade_limit_lock():
    day = replace(DAY, opened_trades=2)
    d = R.evaluate(cheap_setup(), day, LIMITS, OK, D(100_000))
    assert not d.allowed and d.state == R.RiskState.TRADE_LIMIT_REACHED and R.TRADE_LIMIT in d.reasons


def test_daily_lock_is_sticky_for_the_day():
    day = replace(DAY, realized_pnl=D(-1000)).with_locks(LIMITS)
    assert R.RiskState.DAILY_RISK_LOCKED in day.locked
    recovered = replace(day, unrealized_pnl=D(2000))
    assert recovered.state(LIMITS, OK) == R.RiskState.DAILY_RISK_LOCKED
    assert not R.evaluate(cheap_setup(), recovered, LIMITS, OK, D(100_000)).allowed


def test_charges_count_toward_the_daily_loss():
    day = replace(DAY, realized_pnl=D(-950), charges=D(60))
    assert day.state(LIMITS, OK) == R.RiskState.DAILY_RISK_LOCKED


def test_data_guard_and_manual_pause():
    bad = R.Health(feed_ok=False, broker_ok=True, master_ok=True, market_open=True)
    d = R.evaluate(cheap_setup(), DAY, LIMITS, bad, D(100_000))
    assert d.state == R.RiskState.DATA_GUARD and R.FEED_UNHEALTHY in d.reasons and not d.allowed
    paused = replace(DAY, manual_pause=True)
    assert R.evaluate(cheap_setup(), paused, LIMITS, OK, D(100_000)).state == R.RiskState.MANUAL_PAUSE


def test_capital_limit_reduces_lots():
    st = cheap_setup(entry="500")  # 32,500 premium per lot
    d = R.evaluate(st, DAY, LIMITS, OK, D(70_000))
    assert d.allowed and d.lots == 2
    d = R.evaluate(st, replace(DAY, capital_in_use=D(60_000)), LIMITS, OK, D(70_000))
    assert not d.allowed and R.CAPITAL_EXCEEDED in d.reasons


def test_invalid_setup_and_disabled_strategy_are_rejected():
    st = S.build_long_option(chain(quotes=[]), "LONG", D("25690"), None, P, NOW)
    d = R.evaluate(st, DAY, LIMITS, OK, D(100_000), strategy_enabled=False)
    assert not d.allowed and R.SETUP_INVALID in d.reasons and R.STRATEGY_NOT_ENABLED in d.reasons


def test_stop_overrun_counts_in_full():
    d = R.evaluate(cheap_setup(), DAY, LIMITS, OK, D(100_000))
    day = R.record_open(DAY, d)
    assert day.opened_trades == 1 and day.open_risk == d.risk_inr
    day, overrun = R.record_close(day, planned_loss=d.risk_inr, realized_pnl=-(d.risk_inr + 200), charges=D(0),
                                  released_risk=d.risk_inr, released_capital=d.capital_inr)
    assert overrun == 200 and day.realized_pnl == -(d.risk_inr + 200) and day.open_risk == 0


def test_rejected_decision_cannot_open():
    d = R.evaluate(cheap_setup(risk_per_unit="10"), DAY, LIMITS, OK, D(100_000))
    with pytest.raises(ValueError):
        R.record_open(DAY, d)


def test_square_off_repricing_counts_time_decay():
    """Repricing at square-off includes the theta the position can lose before the stop is hit."""
    at_sq = S.build_long_option(chain(), "LONG", D("25690"), None, P, NOW)
    at_now = S.build_long_option(chain(), "LONG", D("25690"), None, replace(P, reprice_at_square_off=False), NOW)
    assert at_sq.stop_premium < at_now.stop_premium


def test_after_square_off_the_stop_is_repriced_at_now_not_earlier():
    """Run after the day's square-off time (e.g. a weekend CLI check), the exit time is capped at now, so the
    modelled stop can never sit above the entry because of time value 'regained'."""
    late = datetime(2026, 12, 21, 11, 0, tzinfo=UTC)  # 16:30 IST, after the 15:20 square-off
    st = S.build_long_option(replace(chain(), fetched_at=late,
                                     quotes=tuple(replace(q, quote_ts=late) for q in chain().quotes)),
                             "LONG", D("25705"), None, P, late)
    assert st.pricing["t_exit_years"] == st.pricing["t_now_years"]
    assert st.stop_premium < st.entry_premium

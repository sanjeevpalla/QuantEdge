"""Multi-leg option strategy definitions (spec §10.7): validation and summary. No engine yet."""

from datetime import date, time
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.strategies.config import load_shared
from app.strategies.custom import RUNNABLE_KINDS, OptionLegsStrategy, build, kind_of, parse_definition
from app.strategies.option_legs import OptionLegs, legs_summary

BTST_920 = {  # the owner's "BTST 9-20" strategy, built from the generic legs
    "kind": "option_legs", "underlying": "NIFTY", "strategy_type": "BTST", "entry_time": "09:20",
    "exit_time": "09:25",
    "legs": [{"lots": 1, "position": "BUY", "option_type": ot, "expiry": "WEEKLY",
              "strike": {"mode": "PREMIUM_RANGE", "premium_low": 50, "premium_high": 75},
              "stop_loss": {"unit": "PCT", "value": 50}, "momentum": {"move": "PCT_UP", "value": 50}}
             for ot in ("CE", "PE")],
}


def legs(**kw) -> dict:
    return {"kind": "option_legs", "legs": [{}], **kw}


def test_btst_920_is_expressible_and_summarised():
    d = parse_definition(BTST_920)
    assert isinstance(d, OptionLegs) and d.overnight and len(d.legs) == 2
    s = legs_summary(d)
    assert s[0].startswith("BTST (buy today, sell tomorrow) on NIFTY: enter at 09:20, exit at 09:25 on the next")
    assert "next expiry is used" in s[0]
    assert s[1] == ("Leg 1: Buy 1 lot weekly call, premium ₹50-₹75 (nearest the middle); enter when its premium "
                    "rises 50%; stop loss 50%")


def test_a_short_straddle_with_overall_exits():
    sells = [{"position": "SELL", "option_type": "CE"}, {"position": "SELL", "option_type": "PE"}]
    d = parse_definition(legs(legs=sells,
                              overall_stop_loss={"mode": "MAX_AMOUNT", "value": 3000},
                              overall_target={"mode": "PREMIUM_PCT", "value": 40},
                              overall_momentum={"move": "POINTS_DOWN", "value": 10}))
    s = legs_summary(d)
    assert "Leg 2: Sell 1 lot weekly put, ATM strike" in s
    assert s[-3:] == ["Enter all legs when their combined premium falls 10 points",
                      "Overall stop loss: exit every leg at a combined loss of ₹3,000",
                      "Overall target: exit every leg at a combined profit of 40% of the total premium"]


def test_strike_criteria_keep_only_their_own_fields():
    d = parse_definition(legs(legs=[{"strike": {"mode": "PREMIUM_GTE", "premium": 100, "strike_type": "OTM2"}}]))
    st = d.legs[0].strike
    assert (st.premium, st.strike_type, st.premium_low) == (Decimal(100), None, None)
    assert parse_definition(legs(legs=[{"strike": {"mode": "STRIKE_TYPE", "strike_type": "ITM10"}}])).legs[0] \
        .strike.text() == "ITM10 strike"


@pytest.mark.parametrize("bad", [
    legs(legs=[]),
    legs(legs=[{}] * 11),
    legs(strategy_type="INTRADAY", entry_time="10:00", exit_time="09:30"),
    legs(entry_time="09:00"),
    legs(exit_time="15:45"),
    legs(legs=[{"strike": {"mode": "PREMIUM_RANGE", "premium_low": 80, "premium_high": 60}}]),
    legs(legs=[{"strike": {"mode": "PREMIUM_LTE"}}]),
    legs(legs=[{"strike": {"mode": "STRIKE_TYPE", "strike_type": "OTM11"}}]),
    legs(legs=[{"position": "BUY", "stop_loss": {"unit": "PCT", "value": 100}}]),
    legs(legs=[{"position": "SELL", "target": {"unit": "PCT", "value": 100}}]),
    legs(legs=[{"momentum": {"move": "PCT_DOWN", "value": 100}}]),
    legs(legs=[{"momentum": {"move": "PCT_UP", "value": 10}}], overall_momentum={"move": "PCT_UP", "value": 10}),
    legs(legs=[{"lots": 0}]),
    legs(underlying="SENSEX"),
    legs(legs=[{"expiry": "QUARTERLY"}]),
])
def test_invalid_definitions_are_refused(bad):
    with pytest.raises(ValidationError):
        parse_definition(bad)


def test_overnight_exit_may_be_before_the_entry_time():
    d = parse_definition(legs(strategy_type="STBT", entry_time="15:10", exit_time="09:30",
                              legs=[{"position": "SELL"}]))
    assert d.overnight and d.exit_time == time(9, 30)


def test_built_as_a_runnable_strategy():
    s = build("C010", "BTST legs", 1, BTST_920, load_shared(), date(2026, 12, 23), "owner")
    assert isinstance(s, OptionLegsStrategy) and s.config.status == "READY" and s.scan([], None) == []
    assert kind_of(BTST_920) == "option_legs" and kind_of({}) == "signal" and "option_legs" in RUNNABLE_KINDS


def test_stop_cancels_waiting_is_summarised():
    d = parse_definition(BTST_920 | {"stop_cancels_waiting": True})
    assert legs_summary(d)[-1] == "After a stop loss, legs still waiting to enter are cancelled for the day"

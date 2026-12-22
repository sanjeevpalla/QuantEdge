"""Strategy builder: rule definitions evaluated through the shared engine."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.strategies.config import load_shared
from app.strategies.custom import Definition, _ema, _rsi, build, describe
from app.strategies.engine import run_day
from app.strategies.types import Direction, Status
from tests.strategy_helpers import D, bars, ctx, flat

SHARED = load_shared()


def strat(definition: dict, sid: str = "C001"):
    from datetime import date

    return build(sid, "Test", 1, definition, SHARED, date(2026, 12, 22), "owner")


CLOSE = {"type": "candle", "field": "close"}
PDH = {"type": "level", "name": "pdh"}
CPR_BOTTOM = {"type": "level", "name": "cpr_bottom"}

BREAK_PDH = {"direction": "LONG", "conditions": [{"kind": "compare", "left": CLOSE, "op": ">", "right": PDH}]}


def day_breaking_pdh_at(k: int):
    """Quiet below PDH (20000) until candle k, which closes at 20030; later candles stay above."""
    rows = flat(19950, k - 1) + [(19960, 20035, 19955, 20030)] + flat(20040, 75 - k)
    return bars(rows)


def triggers(s, candles, c=None):
    return [e for e in s.scan(candles, c or ctx()) if e.is_trigger]


def test_condition_triggers_once_on_the_first_qualifying_candle():
    t = triggers(strat(BREAK_PDH), day_breaking_pdh_at(10))
    assert len(t) == 1
    e = t[0]
    assert e.candle_number == 10 and e.status == Status.CONFIRMED and e.direction == Direction.LONG
    assert e.entry == D(20030)
    assert e.stop == D("19948.99")  # below the trigger candle's low (19955) minus 0.03% of entry (6.01)
    assert e.targets[0].price == e.entry + (e.entry - e.stop) * 2  # shared 2R reference


def test_window_start_moves_the_trigger_to_the_first_candle_inside_it():
    d = {**BREAK_PDH, "window": {"start": "10:00", "end": "15:00"}}
    t = triggers(strat(d), day_breaking_pdh_at(3))  # qualifies from 09:30; window opens with the 09:55 candle
    assert [e.candle_number for e in t] == [9]


def test_crosses_above_needs_a_cross_and_max_signals_caps_the_day():
    rows = flat(19950, 5) + [(19960, 20035, 19955, 20030)] + flat(19950, 5) + [(19960, 20035, 19955, 20030)] \
        + flat(19950, 63)
    cross = {"direction": "LONG", "max_signals_per_day": 1,
             "conditions": [{"kind": "compare", "left": CLOSE, "op": "crosses_above", "right": PDH}]}
    assert [e.candle_number for e in triggers(strat(cross), bars(rows))] == [6]
    assert [e.candle_number for e in triggers(strat({**cross, "max_signals_per_day": 2}), bars(rows))] == [6, 12]


def test_pattern_and_percent_stop_short():
    rows = flat(19950, 9) + [(19960, 19962, 19865, 19870)] + flat(19870, 65)  # strong red candle 10, below CPR
    d = {"direction": "SHORT", "stop": {"type": "percent", "value": "0.3"},
         "conditions": [{"kind": "pattern", "pattern": "strong_red"},
                        {"kind": "compare", "left": CLOSE, "op": "<", "right": CPR_BOTTOM}]}
    (e,) = triggers(strat(d), bars(rows))
    assert e.candle_number == 10 and e.direction == Direction.SHORT
    assert e.stop == D("19935.57")  # 19870 + 0.3% (59.61) + buffer 0.03% (5.96)


def test_stop_too_wide_is_rejected_like_the_book_strategies():
    d = {**BREAK_PDH, "stop": {"type": "percent", "value": "1"}}
    (e,) = triggers(strat(d), day_breaking_pdh_at(10))
    assert e.status == Status.REJECTED and "STOP_TOO_WIDE" in e.reason_codes


def test_missing_values_make_a_condition_false():
    d = {"direction": "LONG", "conditions": [{"kind": "compare", "left": CLOSE, "op": ">",
                                             "right": {"type": "indicator", "name": "ema", "period": 200}}]}
    assert triggers(strat(d), day_breaking_pdh_at(10)) == []  # 75 candles and no prior sessions: no EMA 200


def test_cross_index_off_by_default_and_on_when_asked():
    c = ctx(other=None)
    assert triggers(strat(BREAK_PDH), day_breaking_pdh_at(10), c)[0].status == Status.CONFIRMED
    blocked = triggers(strat({**BREAK_PDH, "cross_index": "CONFIRM"}), day_breaking_pdh_at(10), c)[0]
    assert blocked.status == Status.REJECTED and "CROSS_INDEX_DATA_MISSING" in blocked.reason_codes


def test_custom_strategy_runs_in_the_engine_when_enabled():
    s = strat(BREAK_PDH)
    live = run_day("NIFTY", day_breaking_pdh_at(10), ctx(), {"C001": s}, enabled=["C001"])
    assert [(x.strategy_ids, x.status, x.research) for x in live] == [(("C001",), "CONFIRMED", False)]
    assert "C001@1.0.1" in live[0].dedupe_key
    assert run_day("NIFTY", day_breaking_pdh_at(10), ctx(), {"C001": s}, enabled=[]) == []


def test_definition_validation():
    with pytest.raises(ValidationError):
        Definition.model_validate({"direction": "LONG", "conditions": []})
    with pytest.raises(ValidationError):
        Definition.model_validate({**BREAK_PDH, "conditions": [{"kind": "compare", "left": CLOSE, "op": ">",
                                                                "right": {"type": "level", "name": "nope"}}]})
    with pytest.raises(ValidationError):
        Definition.model_validate({**BREAK_PDH, "window": {"start": "14:00", "end": "10:00"}})
    with pytest.raises(ValidationError):
        Definition.model_validate({**BREAK_PDH, "stop": {"type": "level"}})
    assert describe(Definition.model_validate(BREAK_PDH)) == ["candle close is above Previous day high"]


def test_indicators_match_known_values():
    xs = [Decimal(x) for x in range(1, 11)]
    assert _ema(xs, 3)[2] == 2 and _ema(xs, 3)[3] == 3  # SMA seed 2, then (4 + 2) / 2
    assert _rsi(xs, 3)[3] == 100  # only gains


def test_option_plan_validation_and_text():
    from app.strategies.custom import option_text

    plan = {"modes": ["BUY_OPTIONS", "DEFINED_RISK_SELLING"], "strike_selection": "ITM1", "min_days_to_expiry": 2}
    d = Definition.model_validate({**BREAK_PDH, "options": plan})
    assert option_text(d.options, "LONG") == \
        "buy ITM1 call, else bull put spread (short ATM, 1 strike wide); expiry at least 2 days away"
    assert option_text(None, "LONG") == "Settings defaults"
    with pytest.raises(ValidationError):
        Definition.model_validate({**BREAK_PDH, "options": {"modes": ["BUY_OPTIONS", "BUY_OPTIONS"]}})
    with pytest.raises(ValidationError):
        Definition.model_validate({**BREAK_PDH, "options": {"modes": []}})

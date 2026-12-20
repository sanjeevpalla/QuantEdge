"""Strategy contract, engine rules (rulebook §3, spec §9.1) and rulebook loading."""

from dataclasses import replace
from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from app.strategies.base import Strategy
from app.strategies.config import RULEBOOK_DIR, StrategyConfig, load_shared, load_strategy_configs
from app.strategies.engine import run_day
from app.strategies.registry import build_strategies
from app.strategies.types import (
    CONFLICTING_SIGNALS,
    CROSS_INDEX_DATA_MISSING,
    DATA_INCOMPLETE,
    DUPLICATE_SETUP,
    Direction,
    Status,
)
from tests import test_strategy_levels as L
from tests import test_strategy_opening as O
from tests import test_strategy_reference as R
from tests.strategy_helpers import (
    bars,
    ctx,
    flat,
    k_at,
    only_trigger,
    other_for_short,
    pivots,
    run,
    triggers,
)

# One positive fixture per strategy: (strategy, candles, context)
POSITIVE = [
    ("S01", bars([(19990, 20045, 19985, 20040)]), ctx()),
    ("S02", bars([O.ODR_C1, *flat(20060, 3), O.ODR_TRIGGER]), ctx(**O.ODR_CTX)),
    ("S03", bars([O.PPT_LONG]), ctx(pdh=20150)),
    ("S04", bars([(20080, 20090, 20040, 20045), *flat(20040, 1), (20030, 20035, 19980, 19985)]), ctx(**O.ES_CTX)),
    ("S05", bars([(19740, 19810, 19730, 19805)]), ctx()),
    ("S06", bars([*L.RALLY, L.BEAR_PIN_AT_ZONE]), ctx(virgin_cprs=(L.VZ,), other=other_for_short())),
    ("S07", R.rcr_day(k_at(11, 0)), ctx(other=other_for_short())),
    ("S08", R.gcr_day(k_at(10, 45)), ctx()),
    ("S09", bars([O.GUR_C1]), ctx(pivots=O.GUR_PIVOTS, other=other_for_short())),
    ("S10", bars([*L.FILL, L.MARUBOZU]), L.gdr_ctx()),
    ("S11", bars([*L.M_UP, L.M_PIN]), ctx(**L.M_CTX)),
    ("S12", bars(L.mirror([*L.M_UP, L.M_PIN])), ctx(**L.W_CTX)),
    ("S13", bars([*L.INTO_CPR, L.BREAKDOWN]), ctx(other=other_for_short())),
    ("S14", R.rcbo_day(k_at(14, 0)), ctx()),
    ("S15", R.gcbo_day(k_at(14, 30)), ctx(other=other_for_short())),
]


@pytest.mark.parametrize("sid,candles,c", POSITIVE, ids=[p[0] for p in POSITIVE])
def test_every_strategy_has_a_confirmed_fixture(strategies, sid, candles, c):
    assert only_trigger(run(strategies, sid, candles, c)).status == Status.CONFIRMED


@pytest.mark.parametrize("sid,candles,c", POSITIVE, ids=[p[0] for p in POSITIVE])
def test_no_look_ahead(strategies, sid, candles, c):
    """The evaluation at candle k depends only on candles 1..k (rulebook §6 item 6)."""
    full = run(strategies, sid, candles, c)
    assert len(full) == len(candles)
    for k in range(1, len(candles) + 1):
        assert run(strategies, sid, candles[:k], c)[-1] == full[k - 1]


@pytest.mark.parametrize("sid,candles,c", POSITIVE, ids=[p[0] for p in POSITIVE])
def test_missing_other_index_rejects(strategies, sid, candles, c):
    ev = only_trigger(run(strategies, sid, candles, replace(c, other=None)))
    assert ev.status == Status.REJECTED and CROSS_INDEX_DATA_MISSING in ev.reason_codes


def test_evaluate_returns_the_latest_candle(strategies):
    sid, candles, c = POSITIVE[1]
    assert strategies[sid].evaluate(candles, c).status == Status.CONFIRMED
    assert strategies[sid].evaluate(candles[:3], c).status == Status.CANDIDATE


def test_missing_candle_stops_evaluation(strategies):
    candles = bars([O.ODR_C1, *flat(20060, 3), O.ODR_TRIGGER])
    gapped = candles[:2] + candles[3:]
    evs = run(strategies, "S02", gapped, ctx(**O.ODR_CTX))
    assert not triggers(evs) and all(DATA_INCOMPLETE in e.reason_codes for e in evs[2:])


# ---- engine ---------------------------------------------------------------------------------------------------


def test_same_direction_signals_merge_with_the_widest_stop(strategies):
    c = ctx(pdh=19940)
    signals = run_day("NIFTY", bars([O.PPT_LONG]), c, strategies, enabled={"S01", "S03"})
    assert len(signals) == 1
    s = signals[0]
    assert s.status == "CONFIRMED" and s.strategy_ids == ("S01", "S03") and "MERGED" in s.flags
    assert s.evaluation.strategy_id == "S03" and len(s.merged) == 1  # PPT's CPR stop is wider than OD's PDH stop
    assert s.dedupe_key.startswith("2026-12-15|NIFTY|S01@0.2.0+S03@0.2.0|LONG|")


def test_disabled_strategies_do_not_run_unless_research(strategies):
    candles, c = bars([O.PPT_LONG]), ctx(pdh=19940)
    assert run_day("NIFTY", candles, c, strategies, enabled=set()) == []
    research = run_day("NIFTY", candles, c, strategies, enabled=set(), research=True)
    assert research and all(s.research for s in research)
    assert all("MERGED" not in s.flags for s in research)  # research signals are never merged


def test_gap_up_rejection_suppresses_evening_star(strategies):
    rows = [O.GUR_C1, *flat(20100, 6), (20010, 20015, 19985, 19990)]
    c = ctx(pivots=O.GUR_PIVOTS, other=other_for_short())
    signals = {s.strategy_ids: s for s in run_day("NIFTY", bars(rows), c, strategies, enabled={"S04", "S09"})}
    assert signals[("S09",)].status == "CONFIRMED"
    assert signals[("S04",)].status == "SUPPRESSED" and DUPLICATE_SETUP in signals[("S04",)].reason_codes


def test_rejected_gap_up_rejection_leaves_evening_star_eligible(strategies):
    rows = [(20160, 20260, 20120, 20125), *flat(20100, 6), (20010, 20015, 19985, 19990)]
    c = ctx(pivots=pivots(daily={"pp": 19900, "r1": 20140, "r2": 20280}), other=other_for_short())
    signals = {s.strategy_ids: s for s in run_day("NIFTY", bars(rows), c, strategies, enabled={"S04", "S09"})}
    assert signals[("S09",)].status == "REJECTED" and signals[("S04",)].status == "CONFIRMED"


class _Fixed(Strategy):
    """Test double that confirms on candle 1 in a fixed direction."""

    def __init__(self, sid: str, direction: Direction, base: Strategy):
        self.strategy_id = sid
        self.config, self.shared, self.p, self.version = base.config, base.shared, base.p, base.version
        self.config = base.config.model_copy(update={"strategy_id": sid})
        self.direction = direction

    def _scan(self, candles, c):
        b = candles[0]
        out = [self.ev(b, Status.CONFIRMED, direction=self.direction, entry=b.close,
                       stop=b.low if self.direction == Direction.LONG else b.high)]
        return out + [self.ev(x, Status.NO_SETUP) for x in candles[1:]]


def test_opposite_signals_on_the_same_candle_cancel(strategies):
    fake = {"S01": _Fixed("S01", Direction.LONG, strategies["S01"]),
            "S03": _Fixed("S03", Direction.SHORT, strategies["S03"])}
    signals = run_day("NIFTY", bars([(100, 110, 90, 105)]), ctx(), fake, enabled={"S01", "S03"})
    assert {s.status for s in signals} == {"SUPPRESSED"}
    assert all(CONFLICTING_SIGNALS in s.reason_codes for s in signals)


# ---- rulebook loading -----------------------------------------------------------------------------------------


def test_rulebook_loads_all_fifteen_ready_and_disabled():
    configs = load_strategy_configs()
    assert sorted(configs) == [f"S{i:02d}" for i in range(1, 16)]
    assert all(c.status == "READY" and c.enabled is False for c in configs.values())
    assert load_shared().stop.max_distance_pct == Decimal("0.60")


def _yaml(sid="S01"):
    path = next(RULEBOOK_DIR.glob(f"{sid.lower()}_*.yaml"))
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_unknown_keys_are_rejected():
    data = _yaml()
    data["surprise"] = 1
    with pytest.raises(ValidationError):
        StrategyConfig.model_validate(data)
    bad_params = dict(_yaml(), params={**_yaml()["params"], "unknown_param": True})
    with pytest.raises(ValidationError):
        build_strategies({**load_strategy_configs(), "S01": StrategyConfig.model_validate(bad_params)})


def test_ready_strategy_cannot_use_unformalized_rules():
    data = _yaml()
    data["provenance"]["setup"] = "NOT_FORMALIZED"
    with pytest.raises(ValidationError):
        StrategyConfig.model_validate(data)


# ---- shared target rule (rulebook §2.9) ------------------------------------------------------------------------
def _target(strategies, levels):
    from decimal import Decimal as D

    from app.context.cross_index import Level
    from app.strategies.types import Direction

    s = strategies["S07"]
    return s.resolve_target(Direction.LONG, D("20000"), D("19980"), [Level(n, D(p)) for n, p in levels])


def test_target_two_r_when_nothing_ahead(strategies):
    t, why = _target(strategies, [])
    assert why is None and t.price == 20040


def test_target_level_between_one_and_a_half_and_two_r(strategies):
    t, why = _target(strategies, [("pdh", "20034")])
    assert why is None and t.name == "pdh"


def test_major_level_inside_one_and_a_half_r_blocks(strategies):
    from app.strategies.types import INSUFFICIENT_ROOM

    t, why = _target(strategies, [("pdh", "20020")])
    assert t is None and why == INSUFFICIENT_ROOM


def test_minor_swing_inside_one_and_a_half_r_is_passed_over(strategies):
    t, why = _target(strategies, [("swing_high", "20020")])
    assert why is None and t.price == 20040
    t, why = _target(strategies, [("swing_high", "20020"), ("cpr_bottom", "20032")])
    assert why is None and t.name == "cpr_bottom"


def test_live_evaluation_task_skips_outside_session(monkeypatch):
    from datetime import UTC, datetime

    import app.worker.tasks as tasks

    monkeypatch.setattr(tasks, "now_utc", lambda: datetime(2026, 12, 15, 11, 0, tzinfo=UTC))  # 16:30 IST
    assert tasks.evaluate_strategies() == {"skipped": "outside session"}


def test_live_evaluation_is_scheduled_after_each_candle():
    from app.worker.celery_app import celery

    entry = celery.conf.beat_schedule["evaluate-strategies"]
    assert entry["task"] == "app.worker.tasks.evaluate_strategies"
    assert 1 in entry["schedule"].minute and 0 not in entry["schedule"].minute

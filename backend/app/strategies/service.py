"""Build strategy inputs from stored candles and context, run the engine and store signals (DB layer)."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.context.bars import Bar, group_by_session
from app.context.service import compute_context
from app.db.models import StrategySignal
from app.market_data.candles_repo import index_instrument, load_bars, lookback_start
from app.settings.service import get_active
from app.strategies.context import OtherIndex, StrategyContext, from_context_dict
from app.strategies.context import Session as DaySession
from app.strategies.engine import Signal, run_day
from app.strategies.registry import build_strategies

UNDERLYINGS = ("NIFTY", "BANKNIFTY")
PRIOR_SESSIONS = 5  # enough for S10's 3-day gap window plus the gap day's PDL


def _day_inputs(db: Session, underlying: str, d: date) -> tuple[list[Bar], list[DaySession], dict] | None:
    inst = index_instrument(db, underlying)
    if inst is None:
        return None
    bars = load_bars(db, inst.id, lookback_start(d, PRIOR_SESSIONS + 2), d)
    sessions = group_by_session(bars)
    prior = [DaySession(sd, tuple(bs)) for sd, bs in sessions.items() if sd < d][-PRIOR_SESSIONS:]
    today = sessions.get(d, [])
    ctx = compute_context(db, underlying, d, include_today=False)
    return today, prior, ctx


def build_context(db: Session, underlying: str, d: date) -> tuple[list[Bar], StrategyContext | None, list[str]]:
    """Today's final candles and the strategy context for one underlying (with the other index attached)."""
    mine = _day_inputs(db, underlying, d)
    if mine is None or "previous_day" not in mine[2]:
        return [], None, ["CONTEXT_MISSING"]
    today, prior, ctx_dict = mine
    other_und = "BANKNIFTY" if underlying == "NIFTY" else "NIFTY"
    other = None
    theirs = _day_inputs(db, other_und, d)
    if theirs is not None and "previous_day" in theirs[2]:
        o_today, o_prior, o_ctx = theirs
        other = OtherIndex(_with_settings(db, from_context_dict(o_ctx, o_prior)), tuple(o_today))
    sctx = _with_settings(db, from_context_dict(ctx_dict, prior, other))
    notes = list(ctx_dict.get("data_quality", []))
    if other is None:
        notes.append("OTHER_INDEX_CONTEXT_MISSING")
    return today, sctx, notes


def _with_settings(db: Session, c: StrategyContext) -> StrategyContext:
    _, config = get_active(db)
    s = config.context
    return replace(c, near_pct=Decimal(str(s.near_level_tolerance_pct)), gap_min_pct=Decimal(str(s.gap_min_size_pct)),
                   gap_big_pct=Decimal(str(s.gap_big_size_pct)), gap_max_days=s.gap_max_days_open,
                   swing_bars=s.swing_intraday_bars)


def replay_day(db: Session, d: date, underlying: str, research: bool = False,
               store: bool = True, mode: str = "REPLAY") -> tuple[list[Signal], list[str]]:
    """Run the engine over a stored day. Enabled strategies come from Settings -> strategies."""
    version, config = get_active(db)
    candles, sctx, notes = build_context(db, underlying, d)
    if sctx is None or not candles:
        return [], notes + ([] if candles else ["NO_CANDLES"])
    signals = run_day(underlying, candles, sctx, build_strategies(db=db), config.strategies.enabled, research=research)
    if store:
        save_signals(db, signals, sctx, mode=mode, settings_version=version)
    return signals, notes


def save_signals(db: Session, signals: list[Signal], sctx: StrategyContext, mode: str, settings_version: int) -> int:
    """Insert signals; an existing dedupe key is left untouched (spec §9.1)."""
    n = 0
    for s in signals:
        e = s.evaluation
        values = {
            "dedupe_key": s.dedupe_key, "trading_date": s.trading_date, "underlying": s.underlying,
            "strategy_id": e.strategy_id, "strategy_ids": list(s.strategy_ids), "rule_versions": s.rule_versions,
            "status": s.status, "direction": e.direction.value if e.direction else None, "candle_ts": e.candle_ts,
            "candle_number": e.candle_number, "entry": e.entry, "stop": e.stop,
            "targets": [{"name": t.name, "price": str(t.price), "r_multiple": str(t.r_multiple)} for t in e.targets],
            "reason_codes": list(s.reason_codes), "flags": list(s.flags), "explanation": e.explanation,
            "payload": s.as_dict(), "mode": mode, "research": s.research,
            "context_version": sctx.context_version, "settings_version": settings_version,
        }
        res = db.execute(insert(StrategySignal).values(**values).on_conflict_do_nothing(index_elements=["dedupe_key"]))
        n += res.rowcount or 0
    db.flush()
    return n


def list_signals(db: Session, d: date | None = None, underlying: str | None = None, include_research: bool = False,
                 limit: int = 200) -> list[StrategySignal]:
    q = select(StrategySignal).order_by(StrategySignal.candle_ts.desc()).limit(limit)
    if d is not None:
        q = q.where(StrategySignal.trading_date == d)
    if underlying:
        q = q.where(StrategySignal.underlying == underlying)
    if not include_research:
        q = q.where(StrategySignal.research.is_(False))
    return list(db.scalars(q))

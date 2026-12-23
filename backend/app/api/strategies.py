"""Strategy routes (spec §15): rulebook catalogue with feature-flag state, and stored signals."""

import uuid
from collections import defaultdict
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.core.clock import ist_trading_date, now_utc
from app.db.models import BacktestRun, OptionSetupRow, RiskEvent, StrategySignal
from app.settings.service import get_active
from app.strategies.config import load_shared, load_strategy_configs
from app.strategies.registry import live_versions
from app.strategies.service import list_signals

router = APIRouter(prefix="/api/v1", tags=["strategies"])


SIGNAL_STATS_DAYS = 90


@router.get("/strategies")
def strategies(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Rulebook catalogue with feature-flag state, parameters, recent signal counts and the latest backtest."""
    _, config = get_active(db)
    enabled = set(config.strategies.enabled)
    stats = _signal_stats(db)
    bt = _latest_backtest(db)
    return {
        "rulebook_version": load_shared().version,
        "signal_stats_days": SIGNAL_STATS_DAYS,
        "latest_backtest": bt and {k: v for k, v in bt.items() if k != "by_strategy"},
        "strategies": [
            {"strategy_id": c.strategy_id, "name": c.name, "version": c.version, "status": c.status,
             "direction": c.direction, "source_pages": c.source_pages, "cross_index": c.cross_index,
             "allowed_sessions": c.allowed_sessions, "enabled": c.strategy_id in enabled,
             "emits_signals": c.strategy_id in enabled and c.status == "READY",
             "backtest_enabled": config.strategies.backtest_on(c.strategy_id),
             "required_levels": c.required_levels, "params": c.params,
             "approved_at": c.approval.approved_at.isoformat(),
             "signals": stats.get(c.strategy_id, _empty_stats()),
             "backtest": (bt or {}).get("by_strategy", {}).get(c.strategy_id),
             "backtest_merged_trades": sum(v.get("trades") or 0 for k, v in (bt or {}).get("by_strategy", {}).items()
                                           if k != c.strategy_id and c.strategy_id in k.split("+"))}
            for c in load_strategy_configs().values()
        ] + [_custom_entry(v, enabled, stats, bt) | {"backtest_enabled": config.strategies.backtest_on(v.id)}
             for v in live_versions(db)],
    }


def _custom_entry(r, enabled: set[str], stats: dict, bt: dict | None) -> dict:
    """One entry per saved version: every version of a strategy is a strategy of its own (C002, C002v2, ...)."""
    from app.api.custom_strategies import out
    from app.strategies.custom import RUNNABLE_KINDS, kind_of

    o = out(r)
    d = r.definition
    runnable = kind_of(d) in RUNNABLE_KINDS
    return {"strategy_id": r.id, "name": r.name, "version": f"1.0.{r.version}",
            "status": "READY" if runnable else "RESEARCH_ONLY", "runnable": runnable,
            "direction": r.direction, "source_pages": "", "cross_index": d.get("cross_index", "OFF"),
            "allowed_sessions": None, "enabled": r.id in enabled, "emits_signals": runnable and r.id in enabled,
            "required_levels": [], "params": {}, "approved_at": r.created_at.date().isoformat(),
            "signals": stats.get(r.id, _empty_stats()), "backtest": (bt or {}).get("by_strategy", {}).get(r.id),
            "backtest_merged_trades": sum(v.get("trades") or 0 for k, v in (bt or {}).get("by_strategy", {}).items()
                                          if k != r.id and r.id in k.split("+")),
            "custom": {"base_id": r.strategy_id, "version": r.version, "description": r.description,
                       "summary": o["summary"], "stop": o["stop"],
                       "option_trade": o["option_trade"], "kind": o["kind"], "policy": o["policy"],
                       "window": d.get("window"), "max_signals_per_day": d.get("max_signals_per_day"),
                       "definition": d}}


def _empty_stats() -> dict:
    return {"confirmed": 0, "rejected": 0, "research": 0, "last_date": None}


def _signal_stats(db: Session) -> dict[str, dict]:
    """Per strategy over the last SIGNAL_STATS_DAYS days; a merged signal counts for each strategy it lists."""
    since = ist_trading_date(now_utc()) - timedelta(days=SIGNAL_STATS_DAYS)
    rows = db.execute(select(StrategySignal.strategy_ids, StrategySignal.strategy_id, StrategySignal.status,
                             StrategySignal.research, StrategySignal.trading_date)
                      .where(StrategySignal.trading_date >= since)).all()
    out: dict[str, dict] = defaultdict(_empty_stats)
    for ids, primary, st, research, d in rows:
        for sid in set(ids or [primary]):
            x = out[sid]
            if research:
                x["research"] += 1
            elif st == "CONFIRMED":
                x["confirmed"] += 1
            else:
                x["rejected"] += 1
            if x["last_date"] is None or d.isoformat() > x["last_date"]:
                x["last_date"] = d.isoformat()
    return dict(out)


def _latest_backtest(db: Session) -> dict | None:
    r = db.scalars(select(BacktestRun).where(BacktestRun.status == "DONE")
                   .order_by(BacktestRun.created_at.desc()).limit(1)).first()
    if r is None:
        return None
    m = r.metrics or {}
    return {"id": str(r.id), "start_date": r.start_date.isoformat(), "end_date": r.end_date.isoformat(),
            "underlyings": r.params.get("underlyings"), "units": m.get("units"),
            "by_strategy": (m.get("by") or {}).get("strategy") or {}}


@router.get("/signals")
def signals(day: date | None = Query(None, alias="date"), underlying: Literal["NIFTY", "BANKNIFTY"] | None = None,
            include_research: bool = False, limit: int = Query(200, ge=1, le=1000),
            db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    rows = list_signals(db, day, underlying, include_research, limit)
    ids = [r.id for r in rows]
    picked = {s.signal_id: s for s in db.scalars(select(OptionSetupRow).where(
        OptionSetupRow.signal_id.in_(ids), OptionSetupRow.selected.is_(True)))} if ids else {}
    tried = set(db.scalars(select(OptionSetupRow.signal_id).where(OptionSetupRow.signal_id.in_(ids)))) if ids else set()
    return {"signals": [_signal_dict(r) | {"risk": ("ALLOWED" if r.id in picked else "REJECTED") if r.id in tried
                                            else None,
                                            "selected_structure": picked[r.id].structure if r.id in picked else None}
                        for r in rows]}


def _signal_dict(r: StrategySignal) -> dict:
    return {"id": str(r.id), "dedupe_key": r.dedupe_key, "trading_date": r.trading_date.isoformat(),
            "underlying": r.underlying, "strategy_id": r.strategy_id, "strategy_ids": r.strategy_ids,
            "status": r.status, "direction": r.direction, "candle_ts": r.candle_ts.isoformat(),
            "candle_number": r.candle_number, "entry": str(r.entry) if r.entry is not None else None,
            "stop": str(r.stop) if r.stop is not None else None, "targets": r.targets,
            "reason_codes": r.reason_codes, "flags": r.flags, "explanation": r.explanation, "mode": r.mode,
            "research": r.research, "rule_versions": r.rule_versions}


@router.get("/signals/{signal_id}")
def signal_detail(signal_id: uuid.UUID, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Signal with its option setups and risk decisions (spec §15)."""
    r = db.get(StrategySignal, signal_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "signal not found")
    setups = db.scalars(select(OptionSetupRow).where(OptionSetupRow.signal_id == r.id)
                        .order_by(OptionSetupRow.created_at)).all()
    events = db.scalars(select(RiskEvent).where(RiskEvent.signal_id == r.id).order_by(RiskEvent.ts)).all()
    return {"signal": _signal_dict(r) | {"payload": r.payload},
            "option_setups": [{"id": str(s.id), "structure": s.structure, "mode": s.mode, "valid": s.valid,
                               "selected": s.selected, "reasons": s.reasons, **s.payload} for s in setups],
            "risk_events": [{"ts": e.ts.isoformat(), "option_setup_id": str(e.option_setup_id) if e.option_setup_id
                             else None, **e.details} for e in events]}

"""Backtest routes (spec §15)."""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.backtest.runner import BacktestRequest, data_span
from app.core.clock import IST
from app.db.models import AuditLog, BacktestRun, BacktestTrade
from app.settings.schema import STRATEGY_IDS, BacktestConfig, is_strategy_id

router = APIRouter(prefix="/api/v1/backtests", tags=["backtests"])


def _capital(params: dict) -> int | None:
    """The run's capital: the sum of its strategies' own accounts (spec v1.11)."""
    try:
        req = BacktestRequest.model_validate(params)
    except ValidationError:
        return None
    return sum(req.account(s).capital_inr for s in req.strategies)


def _run_summary(r: BacktestRun) -> dict:
    o = (r.metrics or {}).get("overall", {})
    ran_on = r.created_at.astimezone(IST).date() if r.created_at else r.end_date
    span = data_span(r.start_date, r.end_date, ran_on, r.params.get("underlyings") or [], r.coverage)
    return {"id": str(r.id), "created_at": r.created_at.isoformat() if r.created_at else None, "status": r.status,
            "mode": r.mode, "start_date": r.start_date.isoformat(), "end_date": r.end_date.isoformat(),
            "underlyings": r.params.get("underlyings"), "capital_inr": _capital(r.params),
            "strategies": r.params.get("strategies"),
            "trades": o.get("trades"), "net_pnl": o.get("net_pnl"), "error": r.error,
            "return_pct": (r.metrics or {}).get("return_pct"), "win_rate_pct": o.get("win_rate_pct"),
            "profit_factor": o.get("profit_factor"), "max_drawdown": (r.metrics or {}).get("max_drawdown"),
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "data": span if r.status == "DONE" else None}


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create(body: dict, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    from app.settings.service import get_active
    from app.strategies.registry import live_versions

    _, config = get_active(db)
    if not body.get("strategies"):  # none picked: every strategy that is on for backtest (spec §9.5, v1.14)
        on = [s for s in [*STRATEGY_IDS, *(v.id for v in live_versions(db))] if config.strategies.backtest_on(s)]
        if not on:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "no strategy is on for backtest")
        body = body | {"strategies": on}
    picked = body["strategies"] if isinstance(body.get("strategies"), list) else []
    off = sorted(str(s) for s in picked if not config.strategies.backtest_on(str(s)))
    if off:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"switched off for backtest: {off}")
    try:
        req = BacktestRequest.model_validate(body)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, errors) from exc
    run = BacktestRun(created_by=owner, status="QUEUED", mode=req.mode, start_date=req.start_date,
                      end_date=req.end_date, params=req.model_dump(mode="json"), versions={}, coverage={},
                      metrics={}, assumptions=[])
    db.add(run)
    db.flush()
    db.add(AuditLog(actor=owner, action="BACKTEST_CREATED", entity="backtest_runs",
                    details={"id": str(run.id), "params": run.params}))
    db.commit()
    from app.worker.tasks import run_backtest

    run_backtest.delay(str(run.id))
    return _run_summary(run)


@router.get("/configs")
def configs(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    """Each strategy's saved backtest inputs (spec §12.1, v1.15); a strategy without one uses the defaults."""
    from app.settings.service import get_active

    _, config = get_active(db)
    return {"configs": config.strategies.model_dump(mode="json")["backtests"],
            "default": BacktestConfig().model_dump(mode="json")}


@router.put("/configs/{sid}")
def save_config(sid: str, body: dict, db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Store one strategy's backtest inputs (a new settings version; the others are kept)."""
    from app.settings.service import get_active, update_section

    if not is_strategy_id(sid):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown strategy")
    try:
        cfg = BacktestConfig.model_validate(body)
        _, config = get_active(db)
        current = config.strategies.model_dump(mode="json")["backtests"]
        _, new = update_section(db, "strategies", {"backtests": current | {sid: cfg.model_dump(mode="json")}},
                                owner)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]) from None
    return new.strategies.model_dump(mode="json")["backtests"][sid]


@router.get("")
def list_runs(limit: int = Query(50, ge=1, le=200), strategy: str | None = None, db: Session = Depends(get_db),
              _: str = Depends(current_owner)) -> dict:
    """Newest first; with `strategy`, only the runs that included it."""
    q = select(BacktestRun).order_by(BacktestRun.created_at.desc()).limit(limit)
    if strategy:
        q = q.where(BacktestRun.params["strategies"].contains([strategy]))
    return {"backtests": [_run_summary(r) for r in db.scalars(q).all()]}


@router.get("/{run_id}")
def get_run(run_id: uuid.UUID, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    r = db.get(BacktestRun, run_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "backtest not found")
    return _run_summary(r) | {"params": r.params, "versions": r.versions, "coverage": r.coverage,
                              "metrics": r.metrics, "assumptions": r.assumptions}


@router.get("/{run_id}/trades")
def trades(run_id: uuid.UUID, outcome: Literal["TRADE", "REJECTED"] | None = None,
           limit: int = Query(500, ge=1, le=5000), db: Session = Depends(get_db),
           _: str = Depends(current_owner)) -> dict:
    q = select(BacktestTrade).where(BacktestTrade.run_id == run_id).order_by(BacktestTrade.seq).limit(limit)
    if outcome:
        q = q.where(BacktestTrade.outcome == outcome)

    def s(x):
        return None if x is None else str(x)

    return {"trades": [{"seq": t.seq, "trading_date": t.trading_date.isoformat(), "underlying": t.underlying,
                        "strategy_ids": t.strategy_ids, "direction": t.direction, "outcome": t.outcome,
                        "structure": t.structure, "entry_ts": t.entry_ts.isoformat() if t.entry_ts else None,
                        "exit_ts": t.exit_ts.isoformat() if t.exit_ts else None, "exit_reason": t.exit_reason,
                        "lots": t.lots, "planned_risk": s(t.planned_risk), "gross_pnl": s(t.gross_pnl),
                        "charges": s(t.charges), "net_pnl": s(t.net_pnl), "r_multiple": s(t.r_multiple),
                        "reasons": t.reasons, "payload": t.payload}
                       for t in db.scalars(q)]}

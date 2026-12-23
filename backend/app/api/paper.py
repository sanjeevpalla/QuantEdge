"""Paper trading, alerts and Telegram routes (spec §13-§15). Simulated only: nothing here reaches a broker."""

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.core.clock import IST, now_utc
from app.db.models import Alert, AuditLog, OptionSetupRow, PaperPosition, RiskEvent, StrategySignal
from app.paper import alerts as A
from app.paper.service import (
    close_now,
    emergency_stop,
    fyers_quote_fetcher,
    paper_active,
    position_dict,
    set_paused,
)
from app.settings.service import get_active

router = APIRouter(prefix="/api/v1", tags=["paper", "alerts"])


def _status(db: Session) -> dict:
    _, config = get_active(db)
    e = config.execution
    mode = "DISABLED" if not e.paper_trading_enabled else "PAUSED" if e.paper_paused else "LIVE_PAPER"
    open_n = len(db.scalars(select(PaperPosition.id).where(PaperPosition.status == "OPEN")).all())
    return {"mode": mode, "active": paper_active(config), "open_positions": open_n,
            "live_orders_enabled": False, "banner": "PAPER MODE — NO REAL ORDERS ARE SENT"}


@router.get("/paper/status")
def paper_status(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    return _status(db)


def _control(db: Session, owner: str, action: str, paused: bool) -> dict:
    set_paused(db, paused, owner)
    db.add(AuditLog(actor=owner, action=action, entity="paper_engine", details={"paused": paused}))
    db.commit()
    return _status(db)


@router.post("/paper/start")
def start(db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    return _control(db, owner, "PAPER_STARTED", False)


@router.post("/paper/resume")
def resume(db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    return _control(db, owner, "PAPER_RESUMED", False)


@router.post("/paper/pause")
def pause(db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    return _control(db, owner, "PAPER_PAUSED", True)


@router.post("/paper/emergency-stop")
def emergency(db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    """Pause and close every open paper position now, on fresh quotes or else the last quote (flagged)."""
    result = emergency_stop(db, fyers_quote_fetcher(db), owner)
    db.add(AuditLog(actor=owner, action="PAPER_EMERGENCY_STOP", entity="paper_engine", details=result))
    db.commit()
    return _status(db) | result


@router.post("/paper/positions/{position_id}/close")
def close_position(position_id: uuid.UUID, db: Session = Depends(get_db),
                   owner: str = Depends(current_owner)) -> dict:
    pos = db.get(PaperPosition, position_id, with_for_update=True)
    if pos is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "position not found")
    if pos.status != "OPEN":
        raise HTTPException(status.HTTP_409_CONFLICT, "position is already closed")
    _, config = get_active(db)
    if not close_now(db, pos, fyers_quote_fetcher(db), "MANUAL_CLOSE", now_utc(), config, allow_last_quote=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "no fresh two-sided quote for every leg; try again")
    db.add(AuditLog(actor=owner, action="PAPER_MANUAL_CLOSE", entity="paper_positions",
                    details={"id": str(pos.id), "net_pnl": str(pos.net_pnl)}))
    db.commit()
    return position_dict(pos, detail=True, db=db)


@router.get("/paper/positions")
def positions(status_: Literal["OPEN", "CLOSED"] | None = Query(None, alias="status"),
              trading_date: date | None = Query(None, alias="date"), limit: int = Query(200, ge=1, le=1000),
              db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    q = select(PaperPosition).order_by(PaperPosition.opened_at.desc()).limit(limit)
    if status_:
        q = q.where(PaperPosition.status == status_)
    if trading_date:
        q = q.where(PaperPosition.trading_date == trading_date)
    return {"positions": [position_dict(p) for p in db.scalars(q)]}


@router.get("/paper/cycles")
def cycles(day: date | None = Query(None, alias="date"), db: Session = Depends(get_db),
           _: str = Depends(current_owner)) -> dict:
    """Premium-breakout cycles (spec §13.2): the day's selections, triggers and states, plus any still active."""
    from sqlalchemy import or_

    from app.db.models import PremiumCycle
    from app.paper.premium import cycle_dict

    d = day or now_utc().astimezone(IST).date()
    rows = db.scalars(select(PremiumCycle).where(or_(PremiumCycle.trading_date == d, PremiumCycle.status == "ACTIVE"))
                      .order_by(PremiumCycle.trading_date.desc(), PremiumCycle.strategy_id)).all()
    return {"date": d.isoformat(), "cycles": [cycle_dict(c) for c in rows]}


@router.get("/paper/positions/{position_id}")
def position(position_id: uuid.UUID, db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    pos = db.get(PaperPosition, position_id)
    if pos is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "position not found")
    return position_dict(pos, detail=True, db=db)


@router.get("/paper/journal")
def journal(trading_date: date | None = Query(None, alias="date"), db: Session = Depends(get_db),
            _: str = Depends(current_owner)) -> dict:
    """Every confirmed signal of the day with its setups, risk decisions and paper position (spec §14.2 item 7)."""
    d = trading_date or now_utc().astimezone(IST).date()
    sigs = db.scalars(select(StrategySignal).where(StrategySignal.trading_date == d,
                                                   StrategySignal.status == "CONFIRMED")
                      .order_by(StrategySignal.candle_ts)).all()
    ids = [s.id for s in sigs]
    setups = db.scalars(select(OptionSetupRow).where(OptionSetupRow.signal_id.in_(ids))).all() if ids else []
    events = {e.option_setup_id: e for e in db.scalars(select(RiskEvent).where(RiskEvent.signal_id.in_(ids)))} \
        if ids else {}
    pos = {p.signal_id: p for p in db.scalars(select(PaperPosition).where(PaperPosition.signal_id.in_(ids)))} \
        if ids else {}
    out = []
    for s in sigs:
        mine = [st for st in setups if st.signal_id == s.id]
        out.append({
            "signal": {"id": str(s.id), "candle_ts": s.candle_ts.isoformat(), "underlying": s.underlying,
                       "strategy_ids": s.strategy_ids, "direction": s.direction, "mode": s.mode,
                       "research": s.research, "entry": str(s.entry) if s.entry else None,
                       "stop": str(s.stop) if s.stop else None},
            "setups": [{"structure": st.structure, "valid": st.valid, "selected": st.selected,
                        "reasons": st.reasons,
                        "decision": None if st.id not in events else {
                            "allowed": events[st.id].allowed, "lots": events[st.id].lots,
                            "reasons": events[st.id].reasons, "state": events[st.id].state}} for st in mine],
            "position": position_dict(pos[s.id]) if s.id in pos else None,
        })
    return {"trading_date": d.isoformat(), "entries": out}


@router.get("/alerts")
def list_alerts(trading_date: date | None = Query(None, alias="date"), limit: int = Query(200, ge=1, le=1000),
                db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    q = select(Alert).order_by(Alert.created_at.desc()).limit(limit)
    if trading_date:
        q = q.where(Alert.trading_date == trading_date)
    return {"alerts": [{"id": str(a.id), "created_at": a.created_at.isoformat() if a.created_at else None,
                        "kind": a.kind, "channel": a.channel, "status": a.status, "attempts": a.attempts,
                        "error": a.error, "message": a.message,
                        "sent_at": a.sent_at.isoformat() if a.sent_at else None}
                       for a in db.scalars(q)]}


@router.get("/integrations/telegram/status")
def telegram_status(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    _, config = get_active(db)
    last = db.scalar(select(Alert).where(Alert.status == "SENT").order_by(Alert.sent_at.desc()).limit(1))
    return {"configured": A.telegram_configured(), "enabled": config.alerts.telegram_enabled,
            "last_sent_at": last.sent_at.isoformat() if last and last.sent_at else None}


@router.post("/integrations/telegram/test")
def telegram_test(db: Session = Depends(get_db), owner: str = Depends(current_owner)) -> dict:
    if not A.telegram_configured():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Telegram is not configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
    try:
        A.telegram_sender()(f"{A.PAPER_LABEL}\nQuantEdge test message from the dashboard.")
    except Exception as exc:  # noqa: BLE001 - reported to the owner, never contains the token
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)[:300]) from exc
    db.add(AuditLog(actor=owner, action="TELEGRAM_TEST", entity="integrations", details={"ok": True}))
    db.commit()
    return {"sent": True}

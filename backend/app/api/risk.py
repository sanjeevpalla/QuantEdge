"""Options and risk routes (spec §15): eligible option chain and risk status."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import current_owner, get_db
from app.core.clock import IST, now_utc
from app.options.service import fetch_chain, fyers_fetcher, risk_status
from app.settings.service import get_active

router = APIRouter(prefix="/api/v1", tags=["options", "risk"])


@router.get("/risk/status")
def get_risk_status(db: Session = Depends(get_db), _: str = Depends(current_owner)) -> dict:
    return risk_status(db)


@router.get("/options/chain")
def option_chain(underlying: Literal["NIFTY", "BANKNIFTY"], db: Session = Depends(get_db),
                 _: str = Depends(current_owner)) -> dict:
    """Live chain for the expiry the options engine would trade, mapped to contract keys."""
    fetcher = fyers_fetcher(db)
    if fetcher is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "FYERS is not connected")
    _, config = get_active(db)
    try:
        chain = fetch_chain(db, underlying, now_utc().astimezone(IST).date(), config, fetcher)
    except ValueError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return {"underlying": underlying, "expiry": chain.expiry.isoformat(), "spot": str(chain.spot),
            "fetched_at": chain.fetched_at.isoformat(), "atm_strike": str(chain.atm_strike()),
            "unmapped_symbols": list(chain.unmapped_symbols), "quotes": [q.as_dict() for q in chain.quotes]}

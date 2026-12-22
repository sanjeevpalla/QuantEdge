"""Strategy registry: one implementation class per rulebook strategy, plus the owner's strategy-builder strategies."""

from typing import TYPE_CHECKING

from app.strategies.base import Strategy
from app.strategies.config import SharedParams, StrategyConfig, load_shared, load_strategy_configs
from app.strategies.impl.levels import CPRBO, GapDownRejection, VirginCPR
from app.strategies.impl.opening import OD, ODR, PPT, EveningStar, GapUpRejection, MorningStar
from app.strategies.impl.patterns import MPattern, WPattern
from app.strategies.impl.reference import GCBO, GCR, RCBO, RCR

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

IMPLEMENTATIONS: dict[str, type[Strategy]] = {
    cls.strategy_id: cls
    for cls in (
        OD,
        ODR,
        PPT,
        EveningStar,
        MorningStar,
        VirginCPR,
        RCR,
        GCR,
        GapUpRejection,
        GapDownRejection,
        MPattern,
        WPattern,
        CPRBO,
        RCBO,
        GCBO,
    )
}


def build_strategies(
    configs: dict[str, StrategyConfig] | None = None, shared: SharedParams | None = None, db: "Session | None" = None
) -> dict[str, Strategy]:
    """Instantiate every strategy from its rulebook config. Params are validated here (unknown keys rejected).
    With `db`, the owner's saved (not archived) strategy-builder strategies are added (C001, ...)."""
    configs = configs if configs is not None else load_strategy_configs()
    shared = shared or load_shared()
    missing = set(IMPLEMENTATIONS) - set(configs)
    if missing:
        raise ValueError(f"rulebook files missing for {sorted(missing)}")
    out: dict[str, Strategy] = {sid: IMPLEMENTATIONS[sid](cfg, shared) for sid, cfg in sorted(configs.items())}
    if db is not None:
        out.update(custom_strategies(db, shared))
    return out


def custom_strategies(db: "Session", shared: SharedParams | None = None) -> dict[str, Strategy]:
    from sqlalchemy import select

    from app.db.models import CustomStrategy as Row
    from app.strategies.custom import build

    shared = shared or load_shared()
    rows = db.scalars(select(Row).where(Row.archived.is_(False)).order_by(Row.id)).all()
    return {r.id: build(r.id, r.name, r.version, r.definition, shared, r.updated_at.date(), r.created_by)
            for r in rows}

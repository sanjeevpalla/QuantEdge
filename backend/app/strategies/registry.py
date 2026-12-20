"""Strategy registry: one implementation class per rulebook strategy."""

from app.strategies.base import Strategy
from app.strategies.config import SharedParams, StrategyConfig, load_shared, load_strategy_configs
from app.strategies.impl.levels import CPRBO, GapDownRejection, VirginCPR
from app.strategies.impl.opening import OD, ODR, PPT, EveningStar, GapUpRejection, MorningStar
from app.strategies.impl.patterns import MPattern, WPattern
from app.strategies.impl.reference import GCBO, GCR, RCBO, RCR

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
    configs: dict[str, StrategyConfig] | None = None, shared: SharedParams | None = None
) -> dict[str, Strategy]:
    """Instantiate every strategy from its rulebook config. Params are validated here (unknown keys rejected)."""
    configs = configs if configs is not None else load_strategy_configs()
    shared = shared or load_shared()
    missing = set(IMPLEMENTATIONS) - set(configs)
    if missing:
        raise ValueError(f"rulebook files missing for {sorted(missing)}")
    return {sid: IMPLEMENTATIONS[sid](cfg, shared) for sid, cfg in sorted(configs.items())}

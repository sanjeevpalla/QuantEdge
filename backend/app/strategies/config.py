"""Rulebook loader (rulebook §5, spec §4.4).

Each strategy has a versioned YAML file in `rulebook/`; shared parameters (rulebook §2) live in `shared.yaml`.
Files are read with yaml.safe_load into strict Pydantic models: unknown keys are rejected. A strategy's `params`
are validated by that strategy's own `Params` model when the registry loads it.
"""

from datetime import date, time
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RULEBOOK_DIR = Path(__file__).parent / "rulebook"
Provenance = Literal["SOURCE_EXPLICIT", "SOURCE_EXAMPLE", "USER_APPROVED_PARAMETER", "NOT_FORMALIZED", "PLATFORM_RULE"]
SessionName = Literal["opening", "midday", "late_afternoon"]
CrossIndexMode = Literal["BLOCK_ON_OPPOSING_MAJOR_LEVEL", "CONFIRM", "NEUTRAL_ALLOWED", "CUSTOM"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SessionWindow(_Strict):
    start: time
    end: time


class SessionParams(_Strict):
    opening: SessionWindow
    midday: SessionWindow
    late_afternoon: SessionWindow
    last_entry_time: time
    square_off_time: time


class CandleParams(_Strict):
    doji_max_body_ratio: Decimal
    marubozu_min_body_ratio: Decimal
    strong_min_body_ratio: Decimal
    pin_min_wick_to_body: Decimal
    pin_min_wick_ratio: Decimal
    big_first_candle_multiple: Decimal
    average_first_candle_multiple: Decimal
    first_candle_median_sessions: int
    big_breakout_range_multiple: Decimal


class StopParams(_Strict):
    policy: Literal["STRUCTURAL_FIRST"]
    buffer_pct: Decimal
    max_distance_pct: Decimal


class TrailingParams(_Strict):
    """Rulebook §2.9.1 (v0.18.0): step the stop behind each pivot a final 5-minute candle closes beyond."""

    levels: list[Literal["pp", "r1", "r2", "r3", "s1", "s2", "s3", "cpr_top", "cpr_bottom"]]
    trigger: Literal["CANDLE_CLOSE_BEYOND"]


class TargetParams(_Strict):
    # NEAREST_OF (rulebook <= 0.17): nearest level or 2R, room checks. FIXED_R (0.18): always r_multiple x risk.
    policy: Literal["NEAREST_OF", "FIXED_R"]
    r_multiple: Decimal
    min_rr: Decimal
    trailing_enabled: bool
    fixed_exit: bool = True  # False: the target is a reference only; exits are the trailing stop or square-off
    trailing: TrailingParams | None = None


class SharedParams(_Strict):
    version: str
    session: SessionParams
    candle: CandleParams
    room_min_reward_multiple: Decimal
    stop: StopParams
    target: TargetParams
    use_previous_day_first_candle: bool
    approval: dict[str, Any]


class Approval(_Strict):
    approved_by: str
    approved_at: date


class StrategyConfig(_Strict):
    strategy_id: str = Field(pattern=r"^(S(0[1-9]|1[0-5])|C\d{3}(v\d{1,5})?)$")  # C###[vN]: strategy builder
    name: str
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    enabled: bool  # default feature flag; Settings -> strategies.enabled overrides at runtime
    status: Literal["NOT_READY", "RESEARCH_ONLY", "READY"]
    source_pages: str
    direction: Literal["LONG", "SHORT", "BOTH"]
    required_levels: list[str]
    cross_index: CrossIndexMode
    allowed_sessions: list[SessionName] | None = None  # None: until session.last_entry_time
    params: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Provenance]
    approval: Approval

    @model_validator(mode="after")
    def _ready_needs_approval(self) -> "StrategyConfig":
        if self.status == "READY" and "NOT_FORMALIZED" in self.provenance.values():
            raise ValueError(f"{self.strategy_id}: READY strategies cannot have NOT_FORMALIZED rules in use")
        return self


def _read(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a mapping")
    return data


@lru_cache(maxsize=1)
def load_shared(directory: Path = RULEBOOK_DIR) -> SharedParams:
    return SharedParams.model_validate(_read(directory / "shared.yaml"))


@lru_cache(maxsize=1)
def load_strategy_configs(directory: Path = RULEBOOK_DIR) -> dict[str, StrategyConfig]:
    out: dict[str, StrategyConfig] = {}
    for path in sorted(directory.glob("s[0-9][0-9]_*.yaml")):
        cfg = StrategyConfig.model_validate(_read(path))
        if not path.name.lower().startswith(cfg.strategy_id.lower() + "_"):
            raise ValueError(f"{path.name}: file name does not match strategy_id {cfg.strategy_id}")
        if cfg.strategy_id in out:
            raise ValueError(f"duplicate strategy_id {cfg.strategy_id}")
        out[cfg.strategy_id] = cfg
    return out

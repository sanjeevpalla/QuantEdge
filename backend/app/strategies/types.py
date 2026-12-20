"""Strategy engine types (spec §9, rulebook §1).

Statuses: NO_SETUP, CANDIDATE (setup live, waiting for its trigger), CONFIRMED (trigger passed every check),
REJECTED (trigger fired but a check failed: the reason codes say which), NOT_READY (strategy cannot run).
The engine may further mark a CONFIRMED signal SUPPRESSED (S09 over S04, opposite-direction conflicts).
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class Status(StrEnum):
    NO_SETUP = "NO_SETUP"
    CANDIDATE = "CANDIDATE"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    NOT_READY = "NOT_READY"


class Direction(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


# Reason codes (rulebook §4). Kept as plain strings so new ones need no enum change.
STOP_TOO_WIDE = "STOP_TOO_WIDE"
INSUFFICIENT_ROOM = "INSUFFICIENT_ROOM"
SESSION_NOT_ALLOWED = "SESSION_NOT_ALLOWED"
SETUP_EXPIRED = "SETUP_EXPIRED"
CROSS_INDEX_NOT_CONFIRMED = "CROSS_INDEX_NOT_CONFIRMED"
CROSS_INDEX_DATA_MISSING = "CROSS_INDEX_DATA_MISSING"
CONTEXT_MISSING = "CONTEXT_MISSING"
DATA_INCOMPLETE = "DATA_INCOMPLETE"
DUPLICATE_SETUP = "DUPLICATE_SETUP"
CONFLICTING_SIGNALS = "CONFLICTING_SIGNALS"
BREAKOUT_AT_CPR = "BREAKOUT_AT_CPR"
CPR_WIDTH_NOT_ALLOWED = "CPR_WIDTH_NOT_ALLOWED"
NOT_FIRST_APPROACH = "NOT_FIRST_APPROACH"
GAP_ALREADY_FILLED = "GAP_ALREADY_FILLED"
BREAKOUT_CANDLE_TOO_WEAK = "BREAKOUT_CANDLE_TOO_WEAK"


@dataclass(frozen=True)
class Target:
    name: str  # e.g. "2R", "pdh", "cpr_top", "swing_low"
    price: Decimal
    r_multiple: Decimal


@dataclass(frozen=True)
class Evaluation:
    """Outcome of one strategy at one final candle (spec §9 StrategyEvaluation)."""

    strategy_id: str
    rule_version: str
    status: Status
    candle_ts: datetime
    candle_number: int
    direction: Direction | None = None
    trigger_level: Decimal | None = None
    entry: Decimal | None = None  # spot entry reference (trigger candle close)
    stop: Decimal | None = None
    stop_basis: str | None = None
    targets: tuple[Target, ...] = ()
    reason_codes: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    explanation: str = ""
    details: dict = field(default_factory=dict)

    @property
    def is_trigger(self) -> bool:
        return self.status in (Status.CONFIRMED, Status.REJECTED)

    def as_dict(self) -> dict:
        return {
            "strategy_id": self.strategy_id,
            "rule_version": self.rule_version,
            "status": self.status.value,
            "candle_ts": self.candle_ts.isoformat(),
            "candle_number": self.candle_number,
            "direction": self.direction.value if self.direction else None,
            "trigger_level": _s(self.trigger_level),
            "entry": _s(self.entry),
            "stop": _s(self.stop),
            "stop_basis": self.stop_basis,
            "targets": [{"name": t.name, "price": str(t.price), "r_multiple": str(t.r_multiple)} for t in self.targets],
            "reason_codes": list(self.reason_codes),
            "flags": list(self.flags),
            "explanation": self.explanation,
            "details": self.details,
        }


def _s(x: Decimal | None) -> str | None:
    return None if x is None else str(x)

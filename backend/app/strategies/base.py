"""Strategy base class and the shared rules every strategy applies at its trigger (rulebook §2.1, §2.8-§2.10).

A strategy implements `_scan(candles, ctx) -> list[Evaluation]`, one evaluation per final candle, using only
candles up to that one (no look-ahead). `scan` guards the input (contiguous candles from 09:15) and `evaluate`
returns the evaluation of the latest candle (spec §9 contract).
"""

from collections.abc import Sequence
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from app.context.bars import Bar, candle_number
from app.context.cross_index import Level, cross_index_block, direction_state
from app.context.swings import fractal_swings
from app.core.clock import IST
from app.strategies.candles import first_candle_size
from app.strategies.config import SharedParams, StrategyConfig
from app.strategies.context import StrategyContext
from app.strategies.types import (
    CROSS_INDEX_DATA_MISSING,
    CROSS_INDEX_NOT_CONFIRMED,
    DATA_INCOMPLETE,
    INSUFFICIENT_ROOM,
    SESSION_NOT_ALLOWED,
    STOP_TOO_WIDE,
    Direction,
    Evaluation,
    Status,
    Target,
)

Q = Decimal("0.01")
HUNDRED = Decimal(100)


def q(x: Decimal) -> Decimal:
    return x.quantize(Q, rounding=ROUND_HALF_UP)


def pct_of(price: Decimal, pct: Decimal) -> Decimal:
    return price * pct / HUNDRED


def end_time(b: Bar) -> time:
    return (b.ts + timedelta(minutes=5)).astimezone(IST).time()


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Strategy:
    strategy_id: ClassVar[str]
    ParamsModel: ClassVar[type[Params]] = Params

    def __init__(self, config: StrategyConfig, shared: SharedParams):
        if config.strategy_id != self.strategy_id:
            raise ValueError(f"config {config.strategy_id} given to {self.strategy_id}")
        self.config = config
        self.shared = shared
        self.p = self.ParamsModel.model_validate(config.params)
        self.version = config.version

    # ---- contract -------------------------------------------------------------------------------------------
    def evaluate(self, candles: Sequence[Bar], context: StrategyContext) -> Evaluation | None:
        evs = self.scan(candles, context)
        return evs[-1] if evs else None

    def scan(self, candles: Sequence[Bar], context: StrategyContext) -> list[Evaluation]:
        candles = list(candles)
        good = _contiguous_prefix(candles)
        out = self._scan(candles[:good], context) if good else []
        for b in candles[good:]:
            out.append(
                self.ev(
                    b,
                    Status.NO_SETUP,
                    reasons=(DATA_INCOMPLETE,),
                    explanation="candles before this one are missing or out of order",
                )
            )
        return out

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        raise NotImplementedError

    # ---- evaluation builders ----------------------------------------------------------------------------------
    def ev(
        self,
        b: Bar,
        status: Status,
        *,
        reasons: tuple[str, ...] = (),
        explanation: str = "",
        direction: Direction | None = None,
        **kw,
    ) -> Evaluation:
        return Evaluation(
            self.strategy_id,
            self.version,
            status,
            b.ts,
            candle_number(b.ts),
            direction=direction,
            reason_codes=reasons,
            explanation=explanation,
            **kw,
        )

    def trigger(
        self,
        candles: list[Bar],
        i: int,
        ctx: StrategyContext,
        direction: Direction,
        *,
        stops: list[tuple[str, Decimal | None]],
        barriers: list[Level],
        trigger_level: Decimal | None,
        explanation: str,
        flags: tuple[str, ...] = (),
        details: dict | None = None,
        room_multiple: Decimal | None = None,
        target_override=None,
    ) -> Evaluation:
        """Apply session, stop, target/room and cross-index checks at trigger candle i; CONFIRMED or REJECTED."""
        b = candles[i]
        entry = b.close
        reasons: list[str] = []
        if not self.session_allowed(b):
            reasons.append(SESSION_NOT_ALLOWED)
        stop, basis = self.resolve_stop(direction, entry, stops)
        target = None
        if stop is None:
            reasons.append(STOP_TOO_WIDE)
        else:
            if self.shared.target.policy == "FIXED_R":
                target, why = self.fixed_target(direction, entry, stop), None
            elif target_override is not None:
                target, why = target_override(entry, stop)
            else:
                target, why = self.resolve_target(direction, entry, stop, barriers, room_multiple)
            if target is None:
                reasons.append(why)
        cross = self.cross_check(ctx, direction, b)
        if cross:
            reasons.append(cross)
        status = Status.REJECTED if reasons else Status.CONFIRMED
        return self.ev(
            b,
            status,
            direction=direction,
            reasons=tuple(reasons),
            explanation=explanation,
            trigger_level=trigger_level,
            entry=entry,
            stop=stop,
            stop_basis=basis,
            targets=(target,) if target else (),
            flags=flags,
            details=details or {},
        )

    # ---- shared rules -----------------------------------------------------------------------------------------
    def session_allowed(self, b: Bar) -> bool:
        """Rulebook §2.1: the trigger candle must close inside an allowed session bucket and by last_entry_time."""
        t = end_time(b)
        s = self.shared.session
        if t > s.last_entry_time:
            return False
        if not self.config.allowed_sessions:
            return True
        return any(getattr(s, name).start < t <= getattr(s, name).end for name in self.config.allowed_sessions)

    def resolve_stop(
        self, direction: Direction, entry: Decimal, candidates: list[tuple[str, Decimal | None]]
    ) -> tuple[Decimal | None, str | None]:
        """STRUCTURAL_FIRST: first candidate level beyond the entry whose buffered stop is within the maximum."""
        sp = self.shared.stop
        buf = pct_of(entry, sp.buffer_pct)
        limit = pct_of(entry, sp.max_distance_pct)
        for name, level in candidates:
            if level is None:
                continue
            stop = q(level - buf) if direction == Direction.LONG else q(level + buf)
            dist = entry - stop if direction == Direction.LONG else stop - entry
            if 0 < dist <= limit:
                return stop, name
        return None, None

    def fixed_target(self, direction: Direction, entry: Decimal, stop: Decimal) -> Target:
        """Rulebook §2.9 (v0.18.0) FIXED_R: always r_multiple x risk; levels never move or block the target."""
        m = self.shared.target.r_multiple
        risk = abs(entry - stop)
        return Target(f"{m}R", q(entry + risk * m if direction == Direction.LONG else entry - risk * m), m)

    def resolve_target(
        self,
        direction: Direction,
        entry: Decimal,
        stop: Decimal,
        barriers: list[Level],
        room_multiple: Decimal | None = None,
    ) -> tuple[Target | None, str | None]:
        """Rulebook §2.9 NEAREST_OF(level, 2R), walking the levels beyond the entry from nearest outwards:

        - a level 2R or further away: the target is 2R;
        - a level 1.5R-2R away: that level is the target;
        - a major level (§2.8) closer than 1.5R blocks 2R: INSUFFICIENT_ROOM;
        - a minor level (an intraday swing, `swing_*`) closer than 1.5R is passed over, because it does not block
          2R and exiting there would give less than the 1.5R minimum.

        `room_multiple` (OD's room filter) rejects when the nearest *major* level is closer than that multiple."""
        tp = self.shared.target
        risk = abs(entry - stop)
        ahead = sorted(
            ((((lv.price - entry) if direction == Direction.LONG else (entry - lv.price)), lv) for lv in barriers),
            key=lambda t: t[0],
        )
        ahead = [(d, lv) for d, lv in ahead if d > 0]
        if room_multiple is not None:
            major = [(d, lv) for d, lv in ahead if not is_minor_level(lv)]
            if major and major[0][0] < risk * room_multiple:
                return None, INSUFFICIENT_ROOM
        two_r = entry + risk * tp.r_multiple if direction == Direction.LONG else entry - risk * tp.r_multiple
        for d, lv in ahead:
            if d >= risk * tp.r_multiple:
                break
            if d >= risk * tp.min_rr:
                return Target(lv.name, lv.price, q(d / risk)), None
            if not is_minor_level(lv):
                return None, INSUFFICIENT_ROOM
        return Target(f"{tp.r_multiple}R", q(two_r), tp.r_multiple), None

    def cross_check(self, ctx: StrategyContext, direction: Direction, b: Bar) -> str | None:
        """Rulebook §2.10 / spec §9.2. Returns a reason code when the other index blocks the trade."""
        other = ctx.other
        if other is None:
            return CROSS_INDEX_DATA_MISSING
        oc = [x for x in other.candles if x.ts <= b.ts]
        if not oc or oc[-1].ts != b.ts or _contiguous_prefix(oc) != len(oc):
            return CROSS_INDEX_DATA_MISSING
        o = other.context
        price = oc[-1].close
        state = direction_state(price, oc[0].open, o.cpr_top, o.cpr_bottom)
        mode = self.config.cross_index
        if mode == "CUSTOM":
            return self.custom_cross_check(o, oc, direction, state)
        if mode == "CONFIRM":
            want = "BULLISH" if direction == Direction.LONG else "BEARISH"
            return None if state == want else CROSS_INDEX_NOT_CONFIRMED
        if mode == "NEUTRAL_ALLOWED":
            opposite = "BEARISH" if direction == Direction.LONG else "BULLISH"
            return CROSS_INDEX_NOT_CONFIRMED if state == opposite else None
        return cross_index_block(state, price, o.cpr_top, o.cpr_bottom, o.major_levels(), direction.value, ctx.near_pct)

    def custom_cross_check(
        self, other: StrategyContext, other_candles: list[Bar], direction: Direction, state: str
    ) -> str | None:
        raise NotImplementedError

    # ---- helpers --------------------------------------------------------------------------------------------
    def intraday_swings(self, candles: list[Bar], i: int, kind: str, ctx: StrategyContext) -> list[Level]:
        """Fractal swings confirmed by candle i (the last n candles cannot be swings yet)."""
        return [
            Level(f"swing_{kind.lower()}", s.price)
            for s in fractal_swings(candles[: i + 1], ctx.swing_bars)
            if s.kind == kind
        ]

    def first_candle_class(self, b: Bar, ctx: StrategyContext) -> str:
        return first_candle_size(b, ctx.first_candle_median_range, self.shared.candle)


def _contiguous_prefix(candles: list[Bar]) -> int:
    """Number of leading candles that form an unbroken run from the session's candle 1."""
    n = 0
    for i, b in enumerate(candles):
        if candle_number(b.ts) != i + 1:
            break
        if i and b.ts.astimezone(IST).date() != candles[0].ts.astimezone(IST).date():
            break
        n += 1
    return n


def is_minor_level(lv: Level) -> bool:
    """Intraday swings are level targets but not §2.8 major levels, so they never block a trade."""
    return lv.name.startswith("swing_")


def levels_beyond(levels: list[Level], price: Decimal, direction: Direction) -> list[Level]:
    return [lv for lv in levels if (lv.price > price if direction == Direction.LONG else lv.price < price)]


__all__ = ["Strategy", "Params", "q", "pct_of", "end_time", "levels_beyond", "datetime"]

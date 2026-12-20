"""Opening strategies built on candle 1 and the previous day's range: S01 OD, S02 ODR, S03 PPT, S04 Evening Star,
S05 Morning Star, S09 Gap Up Rejection (rulebook §4)."""

from decimal import Decimal

from app.context.bars import Bar, candle_number
from app.context.cross_index import Level, cross_index_block
from app.strategies.base import Params, Strategy, levels_beyond, pct_of, q
from app.strategies.candles import bearish, bullish, bullish_pin, doji, preferred_shape
from app.strategies.context import StrategyContext
from app.strategies.types import (
    CROSS_INDEX_NOT_CONFIRMED,
    GAP_ALREADY_FILLED,
    INSUFFICIENT_ROOM,
    SETUP_EXPIRED,
    Direction,
    Evaluation,
    Status,
    Target,
)

LONG, SHORT = Direction.LONG, Direction.SHORT


def _gap_up(c1: Bar, ctx: StrategyContext, min_pct: Decimal) -> bool:
    return c1.open >= ctx.pdh + pct_of(ctx.pdh, min_pct)


def _gap_down(c1: Bar, ctx: StrategyContext, min_pct: Decimal) -> bool:
    return c1.open <= ctx.pdl - pct_of(ctx.pdl, min_pct)


def _resistances_above(ctx: StrategyContext, ref: Decimal, max_pct: Decimal) -> list[Level]:
    """Daily/weekly pivots, manual supply zones and daily swing highs within max_pct above ref (rulebook S02, S09)."""
    pool = ctx.pivot_levels(("daily", "weekly"))
    pool += [Level(f"{z.name}_bottom", z.bottom) for z in ctx.supply_zones]
    pool += [Level("daily_swing_high", p) for p in ctx.daily_swing_highs]
    hi = ref + pct_of(ref, max_pct)
    return sorted((lv for lv in pool if ref <= lv.price <= hi), key=lambda lv: lv.price)


class OD(Strategy):
    """S01: candle 1 closes beyond PDH/PDL in its own direction, with room to the next major level."""

    strategy_id = "S01"

    class ParamsModel(Params):
        require_preferred_shape: bool
        handover_to_odr: bool
        stop_fallback_to_candle1: bool

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        out = [self._first(candles, ctx)]
        out += [self.ev(b, Status.NO_SETUP, explanation="OD is evaluated on candle 1 only") for b in candles[1:]]
        return out

    def _first(self, candles: list[Bar], ctx: StrategyContext) -> Evaluation:
        b = candles[0]
        if bullish(b) and b.close > ctx.pdh:
            d = LONG
        elif bearish(b) and b.close < ctx.pdl:
            d = SHORT
        else:
            return self.ev(b, Status.NO_SETUP, explanation="candle 1 did not close beyond PDH/PDL in its direction")
        shape = preferred_shape(b, self.shared.candle, d == LONG)
        if self.p.require_preferred_shape and not shape:
            return self.ev(b, Status.NO_SETUP, explanation="preferred shape required")
        tol = pct_of(b.close, ctx.near_pct)
        if d == LONG:  # stop below PDH, or below a pivot just under PDH (confluence)
            confl = [lv.price for lv in ctx.pivot_levels() if ctx.pdh - tol <= lv.price < ctx.pdh]
            stops = [("PDH_CONFLUENCE", min([ctx.pdh, *confl]))]
            if self.p.stop_fallback_to_candle1:
                stops.append(("CANDLE1_LOW", b.low))
        else:
            confl = [lv.price for lv in ctx.pivot_levels() if ctx.pdl < lv.price <= ctx.pdl + tol]
            stops = [("PDL_CONFLUENCE", max([ctx.pdl, *confl]))]
            if self.p.stop_fallback_to_candle1:
                stops.append(("CANDLE1_HIGH", b.high))
        ev = self.trigger(
            candles,
            0,
            ctx,
            d,
            stops=stops,
            barriers=levels_beyond(ctx.major_levels(), b.close, d),
            trigger_level=ctx.pdh if d == LONG else ctx.pdl,
            room_multiple=self.shared.room_min_reward_multiple,
            flags=("PREFERRED_SHAPE",) if shape else (),
            explanation=f"candle 1 closed {'above PDH' if d == LONG else 'below PDL'}",
        )
        if self.p.handover_to_odr and d == LONG and INSUFFICIENT_ROOM in ev.reason_codes and b.open > ctx.pdh:
            ev = _with(ev, flags=ev.flags + ("ODR_WATCH",))
        return ev


class ODR(Strategy):
    """S02: gap-up bullish candle 1 just under resistance; short the first close below its low (by candle 18)."""

    strategy_id = "S02"

    class ParamsModel(Params):
        resistance_max_distance_pct: Decimal
        max_trigger_candle: int
        cancel_on_close_above_resistance: bool
        gap_down_mirror: bool
        retest_enabled: bool

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        c1 = candles[0]
        cp = self.shared.candle
        res = _resistances_above(ctx, c1.close, self.p.resistance_max_distance_pct)
        if not (_gap_up(c1, ctx, ctx.gap_min_pct) and (bullish(c1) or bullish_pin(c1, cp)) and res):
            why = (
                "no gap up above PDH"
                if not _gap_up(c1, ctx, ctx.gap_min_pct)
                else "candle 1 not bullish"
                if not (bullish(c1) or bullish_pin(c1, cp))
                else "no resistance just above candle 1's close"
            )
            return [self.ev(b, Status.NO_SETUP, explanation=why) for b in candles]
        top = res[-1].price
        out = [
            self.ev(
                c1,
                Status.CANDIDATE,
                explanation=f"watching for a close below {c1.low}; resistance {top}",
                details={"resistances": [lv.name for lv in res]},
            )
        ]
        done = None
        for i in range(1, len(candles)):
            b = candles[i]
            if done:
                out.append(self.ev(b, Status.NO_SETUP, reasons=(done,), explanation="setup finished"))
                continue
            k = candle_number(b.ts)
            if self.p.cancel_on_close_above_resistance and b.close > top:
                done = "SETUP_INVALIDATED_RESISTANCE_BROKEN"
                out.append(self.ev(b, Status.NO_SETUP, reasons=(done,), explanation="closed above the resistance"))
            elif b.close < c1.low and k <= self.p.max_trigger_candle:
                out.append(
                    self.trigger(
                        candles,
                        i,
                        ctx,
                        SHORT,
                        stops=[("RESISTANCE_CLUSTER", top)],
                        barriers=levels_beyond(ctx.major_levels(), b.close, SHORT),
                        trigger_level=c1.low,
                        explanation="closed below candle 1's low after a gap-up into resistance",
                        details={"resistances": [lv.name for lv in res]},
                    )
                )
                done = "TRIGGERED"
            elif k >= self.p.max_trigger_candle:
                done = SETUP_EXPIRED
                out.append(self.ev(b, Status.NO_SETUP, reasons=(done,), explanation="no trigger in time"))
            else:
                out.append(self.ev(b, Status.CANDIDATE, explanation=f"waiting for a close below {c1.low}"))
        return out


class PPT(Strategy):
    """S03: candle 1 opens inside/beyond one side of the CPR and closes beyond the other side."""

    strategy_id = "S03"

    class ParamsModel(Params):
        engulf_mode: str
        min_close_beyond_pct: Decimal
        ignore_htf_pivot_within_pct_of_cpr: Decimal

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        return [self._first(candles, ctx)] + [
            self.ev(b, Status.NO_SETUP, explanation="PPT is candle 1 only") for b in candles[1:]
        ]

    def _first(self, candles: list[Bar], ctx: StrategyContext) -> Evaluation:
        b = candles[0]
        beyond = pct_of(b.close, self.p.min_close_beyond_pct)
        if bullish(b) and b.open <= ctx.cpr_top and b.close - ctx.cpr_top >= beyond:
            d, stop_lv, pd_lv = LONG, ("CPR_BOTTOM", ctx.cpr_bottom), ctx.pdh
        elif bearish(b) and b.open >= ctx.cpr_bottom and ctx.cpr_bottom - b.close >= beyond:
            d, stop_lv, pd_lv = SHORT, ("CPR_TOP", ctx.cpr_top), ctx.pdl
        else:
            return self.ev(b, Status.NO_SETUP, explanation="candle 1 did not engulf the CPR (mode B)")
        obstacles = [lv for lv in self._obstacles(ctx, b.close) if lv.name not in ("pdh", "pdl")]
        obstacles = levels_beyond(obstacles, b.close, d)
        overlap = (b.close > ctx.pdh) if d == LONG else (b.close < ctx.pdl)
        if overlap:

            def two_r_only(entry: Decimal, stop: Decimal):
                risk = abs(entry - stop)
                near = [abs(lv.price - entry) for lv in obstacles]
                if near and min(near) < risk * self.shared.target.min_rr:
                    return None, INSUFFICIENT_ROOM
                m = self.shared.target.r_multiple
                return Target(f"{m}R", q(entry + risk * m if d == LONG else entry - risk * m), m), None

            return self.trigger(
                candles,
                0,
                ctx,
                d,
                stops=[stop_lv],
                barriers=[],
                target_override=two_r_only,
                trigger_level=ctx.cpr_top if d == LONG else ctx.cpr_bottom,
                flags=("OVERLAP_S01",),
                explanation="candle 1 engulfed the CPR and also closed beyond PDH/PDL",
            )
        barriers = obstacles + [Level("pdh" if d == LONG else "pdl", pd_lv)]
        return self.trigger(
            candles,
            0,
            ctx,
            d,
            stops=[stop_lv],
            barriers=barriers,
            trigger_level=ctx.cpr_top if d == LONG else ctx.cpr_bottom,
            explanation="candle 1 engulfed the CPR",
        )

    def _obstacles(self, ctx: StrategyContext, price: Decimal) -> list[Level]:
        """Major levels, ignoring weekly/monthly pivots that sit within the configured distance of the CPR."""
        tol = pct_of(price, self.p.ignore_htf_pivot_within_pct_of_cpr)
        out = []
        for lv in ctx.major_levels():
            if lv.name.startswith(("weekly_", "monthly_")) and ctx.cpr_bottom - tol <= lv.price <= ctx.cpr_top + tol:
                continue
            out.append(lv)
        return out

    def custom_cross_check(
        self, other: StrategyContext, other_candles: list[Bar], direction: Direction, state: str
    ) -> str | None:
        """Other index shows PPT or trades beyond its own CPR the same way, and has no opposing level nearby."""
        price = other_candles[-1].close
        beyond = price > other.cpr_top if direction == LONG else price < other.cpr_bottom
        if not beyond:
            return CROSS_INDEX_NOT_CONFIRMED
        return cross_index_block(
            state, price, other.cpr_top, other.cpr_bottom, other.major_levels(), direction.value, other.near_pct
        )


class _StarBase(Strategy):
    """Shared state machine of S04 Evening Star (bearish) and S05 Morning Star (bullish)."""

    direction: Direction

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        cp = self.shared.candle
        c1 = candles[0]
        long = self.direction == LONG
        gap = _gap_down(c1, ctx, ctx.gap_min_pct) if long else _gap_up(c1, ctx, ctx.gap_min_pct)
        if not gap:
            return [self.ev(b, Status.NO_SETUP, explanation="no qualifying gap") for b in candles]
        level = ctx.pdl if long else ctx.pdh
        want = bullish if long else bearish
        out: list[Evaluation] = []
        state = "PENDING"  # PENDING -> ACTIVE -> DONE
        done_reason = ""
        for i, b in enumerate(candles):
            k = candle_number(b.ts)
            if state == "DONE":
                out.append(
                    self.ev(
                        b, Status.NO_SETUP, reasons=(done_reason,) if done_reason else (), explanation="setup finished"
                    )
                )
                continue
            if state == "PENDING":
                if i == 0 and want(b):
                    state = "ACTIVE"
                elif i == 0 and doji(b, cp):
                    out.append(self.ev(b, Status.CANDIDATE, explanation="candle 1 doji: candle 2 must confirm"))
                    continue
                elif i == 1 and doji(c1, cp) and want(b):
                    state = "ACTIVE"
                else:
                    state, done_reason = "DONE", ""
                    out.append(self.ev(b, Status.NO_SETUP, explanation="opening candles do not form the setup"))
                    continue
            invalid = b.close < c1.low if long else b.close > c1.high
            crossed = b.close > level if long else b.close < level
            if self._invalidates() and invalid:
                state, done_reason = "DONE", "SETUP_INVALIDATED_NEW_LOW" if long else "SETUP_INVALIDATED_NEW_HIGH"
                out.append(
                    self.ev(
                        b,
                        Status.NO_SETUP,
                        reasons=(done_reason,),
                        explanation="closed beyond candle 1's extreme before the trigger",
                    )
                )
            elif crossed and k <= self.p.max_trigger_candle:
                state, done_reason = "DONE", "TRIGGERED"
                out.append(self._trigger(candles, i, ctx))
            elif k >= self.p.max_trigger_candle:
                state, done_reason = "DONE", SETUP_EXPIRED
                out.append(self.ev(b, Status.NO_SETUP, reasons=(SETUP_EXPIRED,), explanation="no trigger in time"))
            else:
                out.append(self.ev(b, Status.CANDIDATE, explanation=f"waiting for a close beyond {level}"))
        return out


class EveningStar(_StarBase):
    """S04: gap up, bearish start; short the first close below PDH (by candle 12)."""

    strategy_id = "S04"
    direction = SHORT

    class ParamsModel(Params):
        max_trigger_candle: int
        invalidate_on_close_above_candle1_high: bool
        retest_enabled: bool
        suppressed_by_s09: bool

    def _invalidates(self) -> bool:
        return self.p.invalidate_on_close_above_candle1_high

    def _trigger(self, candles: list[Bar], i: int, ctx: StrategyContext) -> Evaluation:
        b = candles[i]
        pool = [lv for lv in ctx.pivot_levels(("daily",)) if lv.name == "daily_r1"]
        pool += [lv for lv in ctx.pivot_levels(("weekly",)) if lv.name == "weekly_pp"]
        pool += [Level(f"{z.name}_bottom", z.bottom) for z in ctx.supply_zones]
        above = sorted((lv for lv in pool if lv.price > b.close), key=lambda lv: lv.price)
        stops = [("NEAREST_RESISTANCE", above[0].price if above else None), ("ENTRY_CANDLE_HIGH", b.high)]
        return self.trigger(
            candles,
            i,
            ctx,
            SHORT,
            stops=stops,
            barriers=levels_beyond(ctx.major_levels(), b.close, SHORT),
            trigger_level=ctx.pdh,
            explanation="gap up with a bearish start; closed below PDH",
        )


class MorningStar(_StarBase):
    """S05: gap down, bullish start; long the first close above PDL (by candle 12)."""

    strategy_id = "S05"
    direction = LONG

    class ParamsModel(Params):
        max_trigger_candle: int
        invalidate_on_close_below_candle1_low: bool
        retest_enabled: bool

    def _invalidates(self) -> bool:
        return self.p.invalidate_on_close_below_candle1_low

    def _trigger(self, candles: list[Bar], i: int, ctx: StrategyContext) -> Evaluation:
        b = candles[i]
        return self.trigger(
            candles,
            i,
            ctx,
            LONG,
            stops=[("PDL", ctx.pdl), ("ENTRY_CANDLE_LOW", b.low)],
            barriers=levels_beyond(ctx.major_levels(), b.close, LONG),
            trigger_level=ctx.pdl,
            explanation="gap down with a bullish start; closed above PDL",
        )


class GapUpRejection(Strategy):
    """S09: big gap up, bearish candle 1 just under resistance; short candle 1's close for the gap fill."""

    strategy_id = "S09"

    class ParamsModel(Params):
        resistance_max_distance_pct: Decimal
        suppress_evening_star_same_day: bool

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        return [self._first(candles, ctx)] + [
            self.ev(b, Status.NO_SETUP, explanation="candle 1 only") for b in candles[1:]
        ]

    def _first(self, candles: list[Bar], ctx: StrategyContext) -> Evaluation:
        b = candles[0]
        if not _gap_up(b, ctx, ctx.gap_big_pct):
            return self.ev(b, Status.NO_SETUP, explanation="no big gap up")
        if not bearish(b):
            return self.ev(b, Status.NO_SETUP, explanation="candle 1 not bearish")
        res = _resistances_above(ctx, b.high, self.p.resistance_max_distance_pct)
        if not res:
            return self.ev(b, Status.NO_SETUP, explanation="no resistance just above candle 1's high")
        if b.close <= ctx.pdh:
            return self.ev(b, Status.NO_SETUP, reasons=(GAP_ALREADY_FILLED,), explanation="gap already filled")
        top = max(b.high, res[-1].price)
        barriers = levels_beyond(ctx.major_levels(), b.close, SHORT)
        return self.trigger(
            candles,
            0,
            ctx,
            SHORT,
            stops=[("RESISTANCE_OR_CANDLE1_HIGH", top)],
            barriers=barriers,
            trigger_level=b.close,
            explanation="big gap up rejected at resistance on candle 1",
            details={"resistances": [lv.name for lv in res]},
        )


def _with(ev: Evaluation, **changes) -> Evaluation:
    from dataclasses import replace

    return replace(ev, **changes)

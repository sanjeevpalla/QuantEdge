"""Intraday reversal patterns at the day's extreme: S11 M (bearish, retest of the high) and S12 W (bullish, retest
of the low), rulebook §4 S11/S12.

State machine (M; W is the mirror): leg 1 runs from the open to the day's high; until leg 2 completes, every new
high extends leg 1. Leg 2 completes once price has fallen back at least `min_retrace_ratio` of leg 1. After that
the reference high is fixed, and only a candle close more than `max_overshoot_pct` above it resets the pattern.
The trigger is a bearish confirmation whose high is within the tolerance below, or the overshoot above, the
reference high, at least `min_candles_between_tests` candles after the candle that made it.
"""

from decimal import Decimal

from app.context.bars import Bar
from app.strategies.base import Params, Strategy, levels_beyond, pct_of
from app.strategies.candles import confirmation
from app.strategies.context import StrategyContext
from app.strategies.types import Direction, Evaluation, Status


class _MW(Strategy):
    short: bool

    class ParamsModel(Params):
        min_leg1_pct: Decimal
        min_retrace_ratio: Decimal
        max_overshoot_pct: Decimal
        min_candles_between_tests: int
        entry_mode: str
        extend_stop_to_s1_within_pct: Decimal | None = None

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        p, cp = self.p, self.shared.candle
        sign = 1 if self.short else -1  # M works on highs, W on lows (mirrored by sign)
        o = candles[0].open
        ext: Decimal | None = None  # reference extreme (HOD for M, LOD for W)
        ext_i = 0
        opp: Decimal | None = None  # furthest retrace since ext
        leg2 = False
        done = False
        out: list[Evaluation] = []
        for i, b in enumerate(candles):
            if done:
                out.append(self.ev(b, Status.NO_SETUP, explanation="pattern already triggered today"))
                continue
            hi, lo = (b.high, b.low) if self.short else (b.low, b.high)  # 'hi' = the side of the extreme
            if ext is not None and leg2 and i - ext_i >= p.min_candles_between_tests:
                pat = confirmation(candles, i, not self.short, cp)
                if pat:
                    edge = pat.high if self.short else pat.low
                    tol, over = pct_of(ext, ctx.near_pct), pct_of(ext, p.max_overshoot_pct)
                    in_zone = (ext - tol <= edge <= ext + over) if self.short else (ext - over <= edge <= ext + tol)
                    if in_zone:
                        out.append(self._trigger(candles, i, ctx, ext, edge))
                        done = True
                        continue
            if not leg2:
                if ext is None or sign * (hi - ext) > 0:
                    ext, ext_i, opp = hi, i, None
                else:
                    opp = lo if opp is None else (min(opp, lo) if self.short else max(opp, lo))
                leg1 = sign * (ext - o)
                leg2 = (
                    leg1 >= pct_of(o, p.min_leg1_pct)
                    and opp is not None
                    and sign * (ext - opp) >= leg1 * p.min_retrace_ratio
                )
            elif sign * (b.close - ext) > pct_of(ext, p.max_overshoot_pct):
                ext, ext_i, opp, leg2 = hi, i, None, False  # reset: new extreme, legs restart
            out.append(
                self.ev(
                    b,
                    Status.CANDIDATE if leg2 else Status.NO_SETUP,
                    explanation="waiting for the retest" if leg2 else "legs 1-2 not complete",
                    details={"reference_extreme": str(ext)} if leg2 else {},
                )
            )
        return out


class MPattern(_MW):
    """S11: retest of the day's high after a deep pullback; short on a bearish confirmation close."""

    strategy_id = "S11"
    short = True

    def _trigger(self, candles, i, ctx, ext, edge) -> Evaluation:
        b = candles[i]
        barriers = self.intraday_swings(candles, i, "LOW", ctx) + ctx.major_levels()
        return self.trigger(
            candles,
            i,
            ctx,
            Direction.SHORT,
            stops=[("HOD_OR_TRIGGER_HIGH", max(ext, edge))],
            barriers=levels_beyond(barriers, b.close, Direction.SHORT),
            trigger_level=ext,
            explanation="M pattern: bearish confirmation at the retest of the day's high",
            details={"reference_high": str(ext)},
        )


class WPattern(_MW):
    """S12: retest of the day's low after a deep rally; long on a bullish confirmation close."""

    strategy_id = "S12"
    short = False

    def _trigger(self, candles, i, ctx, ext, edge) -> Evaluation:
        b = candles[i]
        point = min(ext, edge)
        s1 = ctx.pivot("daily", "s1")
        within = pct_of(point, self.p.extend_stop_to_s1_within_pct or Decimal(0))
        level, basis = point, "LOD_OR_TRIGGER_LOW"
        if s1 is not None and point - within <= s1 < point:
            level, basis = s1, "S1_BELOW_LOD"
        barriers = self.intraday_swings(candles, i, "HIGH", ctx) + ctx.major_levels()
        return self.trigger(
            candles,
            i,
            ctx,
            Direction.LONG,
            stops=[(basis, level)],
            barriers=levels_beyond(barriers, b.close, Direction.LONG),
            trigger_level=ext,
            explanation="W pattern: bullish confirmation at the retest of the day's low",
            details={"reference_low": str(ext)},
        )

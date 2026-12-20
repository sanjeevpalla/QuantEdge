"""Strategies keyed to the day's first red/green candle (or the previous day's, rulebook §2.11):
S07 RCR, S08 GCR (retests) and S14 RCBO, S15 GCBO (breakouts)."""

from dataclasses import dataclass, replace
from decimal import Decimal

from app.context.bars import Bar
from app.context.cross_index import Level
from app.strategies.base import Params, Strategy, levels_beyond, pct_of
from app.strategies.candles import bearish, bullish, bullish_pin, confirmation
from app.strategies.context import StrategyContext
from app.strategies.types import BREAKOUT_AT_CPR, Direction, Evaluation, Status

LONG, SHORT = Direction.LONG, Direction.SHORT


@dataclass(frozen=True)
class Ref:
    bar: Bar
    source: str  # TODAY | PREVIOUS_DAY


class _RefStrategy(Strategy):
    """Chooses the reference candle at candle 1: today's candle 1 if it qualifies, else the previous day's candle 1
    if it qualifies and has not been broken (by a close beyond it) since."""

    red: bool  # reference colour

    def _qualifies(self, b: Bar, ctx: StrategyContext) -> bool:
        size = self.first_candle_class(b, ctx)
        if self.red:
            return bearish(b) and size in ("BIG", "AVERAGE")
        return bullish(b) and size in ("BIG", "AVERAGE") or (self._pin_ok() and bullish_pin(b, self.shared.candle))

    def _pin_ok(self) -> bool:
        return True

    def _broken(self, ref: Bar, b: Bar) -> bool:
        """A close beyond the reference extreme (the breakout side)."""
        raise NotImplementedError

    def choose_ref(self, candles: list[Bar], ctx: StrategyContext) -> Ref | None:
        c1 = candles[0]
        if self._qualifies(c1, ctx):
            return Ref(c1, "TODAY")
        if not self.p.use_previous_day_first_candle or not ctx.prior_sessions:
            return None
        prev = ctx.prior_sessions[-1].candles
        if not prev or not self._qualifies(prev[0], ctx):
            return None
        ref = prev[0]
        if any(self._broken(ref, b) for b in list(prev[1:]) + [c1]):
            return None
        return Ref(ref, "PREVIOUS_DAY")

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        ref = self.choose_ref(candles, ctx)
        if ref is None:
            return [self.ev(b, Status.NO_SETUP, explanation="no qualifying reference candle") for b in candles]
        out = [
            self.ev(
                candles[0],
                Status.CANDIDATE,
                explanation=f"reference candle: {ref.source.lower()} candle 1",
                details=self._ref_details(ref),
            )
        ]
        done = ""
        for i in range(1, len(candles)):
            b = candles[i]
            if done:
                out.append(
                    self.ev(
                        b, Status.NO_SETUP, reasons=(done,) if done != "TRIGGERED" else (), explanation="setup finished"
                    )
                )
                continue
            ev, done = self.step(candles, i, ctx, ref)
            out.append(ev)
        return out

    def step(self, candles: list[Bar], i: int, ctx: StrategyContext, ref: Ref) -> tuple[Evaluation, str]:
        raise NotImplementedError

    @staticmethod
    def _ref_details(ref: Ref) -> dict:
        b = ref.bar
        return {
            "reference": ref.source,
            "reference_ts": b.ts.isoformat(),
            "reference_high": str(b.high),
            "reference_low": str(b.low),
        }


class RCR(_RefStrategy):
    """S07: retest of the first red candle's high with a bearish confirmation; short."""

    strategy_id = "S07"
    red = True

    class ParamsModel(Params):
        require_cpr_confluence: bool
        min_pullback_pct: Decimal
        use_previous_day_first_candle: bool

    def _broken(self, ref: Bar, b: Bar) -> bool:
        return b.close > ref.high

    def step(self, candles, i, ctx, ref):
        b, r = candles[i], ref.bar
        if b.close > r.high:
            return self.ev(
                b,
                Status.NO_SETUP,
                reasons=("SETUP_INVALIDATED_CLOSE_ABOVE",),
                explanation="closed above the reference high (passes to S14 RCBO)",
            ), "SETUP_INVALIDATED_CLOSE_ABOVE"
        tol = pct_of(r.high, ctx.near_pct)
        pat = confirmation(candles, i, False, self.shared.candle)
        if not pat or pat.high < r.high - tol:
            return self.ev(b, Status.CANDIDATE, explanation=f"waiting for a bearish pattern at {r.high}"), ""
        confl = ctx.cpr_class == "WIDE" and ctx.cpr_bottom <= r.high <= ctx.cpr_top
        if self.p.require_cpr_confluence and not confl:
            return self.ev(b, Status.CANDIDATE, explanation="CPR confluence required"), ""
        cpr_at_ref = ctx.cpr_bottom - tol <= r.high <= ctx.cpr_top + tol
        stops = [("CPR_TOP", ctx.cpr_top if cpr_at_ref else None), ("REFERENCE_HIGH", max(r.high, pat.high))]
        barriers = self.intraday_swings(candles, i, "LOW", ctx) + ctx.major_levels()
        ev = self.trigger(
            candles,
            i,
            ctx,
            SHORT,
            stops=stops,
            barriers=levels_beyond(barriers, b.close, SHORT),
            trigger_level=r.high,
            flags=("CPR_CONFLUENCE",) if confl else (),
            explanation=f"bearish {pat.kind.lower()} at the first red candle's high",
            details=self._ref_details(ref),
        )
        return ev, "TRIGGERED"


class GCR(_RefStrategy):
    """S08: retest of the first green candle's low with a bullish confirmation; long."""

    strategy_id = "S08"
    red = False

    class ParamsModel(Params):
        max_break_below_low_pct: Decimal
        require_cpr_confluence: bool
        min_pullback_pct: Decimal
        base_pattern_enabled: bool
        use_previous_day_first_candle: bool

    def _broken(self, ref: Bar, b: Bar) -> bool:
        return b.close < ref.low - pct_of(ref.low, self.p.max_break_below_low_pct)

    def step(self, candles, i, ctx, ref):
        b, r = candles[i], ref.bar
        if self._broken(r, b):
            return self.ev(
                b,
                Status.NO_SETUP,
                reasons=("SETUP_INVALIDATED_CLOSE_BELOW",),
                explanation="closed beyond the allowed overshoot below the low (passes to S15 GCBO)",
            ), "SETUP_INVALIDATED_CLOSE_BELOW"
        tol = pct_of(r.low, ctx.near_pct)
        over = pct_of(r.low, self.p.max_break_below_low_pct)
        pat = confirmation(candles, i, True, self.shared.candle)
        if not pat or not (r.low - over <= pat.low <= r.low + tol):
            return self.ev(b, Status.CANDIDATE, explanation=f"waiting for a bullish pattern at {r.low}"), ""
        confl = ctx.cpr_bottom <= r.low <= ctx.cpr_top
        if self.p.require_cpr_confluence and not confl:
            return self.ev(b, Status.CANDIDATE, explanation="CPR confluence required"), ""
        flags = ("CPR_CONFLUENCE",) if confl else ()
        if not any(x.close > r.high for x in candles[1:i]):
            flags += ("NO_FOLLOW_THROUGH",)
        below = [lv for lv in (ctx.pdh, ctx.cpr_pivot, ctx.cpr_bottom) if lv < b.low]
        stops = [("STRUCTURAL_BELOW", max(below) if below else None), ("CONFIRMATION_LOW", min(b.low, r.low))]
        barriers = self.intraday_swings(candles, i, "HIGH", ctx) + ctx.major_levels()
        ev = self.trigger(
            candles,
            i,
            ctx,
            LONG,
            stops=stops,
            barriers=levels_beyond(barriers, b.close, LONG),
            trigger_level=r.low,
            flags=flags,
            explanation=f"bullish {pat.kind.lower()} at the first green candle's low",
            details=self._ref_details(ref),
        )
        return ev, "TRIGGERED"


class RCBO(_RefStrategy):
    """S14: first close above the first red candle's high; long, unless the breakout is at the CPR."""

    strategy_id = "S14"
    red = True

    class ParamsModel(Params):
        cpr_block_distance_pct: Decimal
        require_strong_breakout: bool
        use_previous_day_first_candle: bool

    def _broken(self, ref: Bar, b: Bar) -> bool:
        return b.close > ref.high

    def step(self, candles, i, ctx, ref):
        b, r = candles[i], ref.bar
        if b.close <= r.high:
            return self.ev(b, Status.CANDIDATE, explanation=f"waiting for a close above {r.high}"), ""
        tol = pct_of(ctx.cpr_bottom, self.p.cpr_block_distance_pct)
        at_cpr = ctx.cpr_bottom - tol <= b.close <= ctx.cpr_top
        stops = [("BREAKOUT_CANDLE_LOW", b.low), ("PDH", ctx.pdh if ctx.pdh < b.close else None)]
        ev = self.trigger(
            candles,
            i,
            ctx,
            LONG,
            stops=stops,
            barriers=levels_beyond(ctx.major_levels(), b.close, LONG),
            trigger_level=r.high,
            explanation="closed above the first red candle's high",
            details=self._ref_details(ref),
        )
        if at_cpr:
            ev = replace(ev, status=Status.REJECTED, reason_codes=(BREAKOUT_AT_CPR, *ev.reason_codes))
        return ev, "TRIGGERED"


class GCBO(_RefStrategy):
    """S15: first close below the first green candle's low (beyond GCR's overshoot); short, unless at the CPR."""

    strategy_id = "S15"
    red = False

    class ParamsModel(Params):
        cpr_block_enabled: bool
        cpr_block_distance_pct: Decimal
        require_strong_breakout: bool
        break_beyond_pct: Decimal
        use_previous_day_first_candle: bool

    def _broken(self, ref: Bar, b: Bar) -> bool:
        return b.close < ref.low - pct_of(ref.low, self.p.break_beyond_pct)

    def step(self, candles, i, ctx, ref):
        b, r = candles[i], ref.bar
        if not self._broken(r, b):
            return self.ev(b, Status.CANDIDATE, explanation=f"waiting for a close below {r.low}"), ""
        tol = pct_of(ctx.cpr_top, self.p.cpr_block_distance_pct)
        at_cpr = self.p.cpr_block_enabled and ctx.cpr_bottom <= b.close <= ctx.cpr_top + tol
        pool = [lv for lv in ctx.pivot_levels(("daily",)) if lv.name in ("daily_r1", "daily_s1")]
        pool += [lv for lv in ctx.pivot_levels(("weekly",)) if lv.name == "weekly_pp"]
        above = sorted((lv for lv in pool if lv.price > b.close), key=lambda lv: lv.price)
        stops = [("NEAREST_RESISTANCE", above[0].price if above else None), ("BREAKDOWN_CANDLE_HIGH", b.high)]
        ev = self.trigger(
            candles,
            i,
            ctx,
            SHORT,
            stops=stops,
            barriers=levels_beyond(ctx.major_levels(), b.close, SHORT),
            trigger_level=r.low,
            explanation="closed below the first green candle's low",
            details=self._ref_details(ref),
        )
        if at_cpr:
            ev = replace(ev, status=Status.REJECTED, reason_codes=(BREAKOUT_AT_CPR, *ev.reason_codes))
        return ev, "TRIGGERED"


__all__ = ["RCR", "GCR", "RCBO", "GCBO", "Level"]

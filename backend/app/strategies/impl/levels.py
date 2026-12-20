"""Level strategies: S06 Virgin CPR Reversal, S10 Gap Down Rejection (breakout after the fill), S13 CPRBO."""

from dataclasses import dataclass, replace
from decimal import Decimal

from app.context.bars import Bar
from app.context.cross_index import Level
from app.strategies.base import Params, Strategy, end_time, levels_beyond, pct_of, q
from app.strategies.candles import bullish, confirmation, rng
from app.strategies.context import StrategyContext, Zone
from app.strategies.types import (
    BREAKOUT_CANDLE_TOO_WEAK,
    CPR_WIDTH_NOT_ALLOWED,
    INSUFFICIENT_ROOM,
    NOT_FIRST_APPROACH,
    Direction,
    Evaluation,
    Status,
    Target,
)

LONG, SHORT = Direction.LONG, Direction.SHORT


def _side(price: Decimal, bottom: Decimal, top: Decimal) -> str:
    return "ABOVE" if price > top else "BELOW" if price < bottom else "INSIDE"


# ---------------------------------------------------------------------------------------------------------------
class VirginCPR(Strategy):
    """S06: confirmation at (or failed break of) an eligible virgin CPR, against the direction of approach."""

    strategy_id = "S06"

    class ParamsModel(Params):
        track_all_eligible_zones: bool
        confirmation_tolerance_pct: Decimal

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        zones = sorted(ctx.virgin_cprs, key=lambda z: z.age_days or 0)
        if not self.p.track_all_eligible_zones:
            zones = zones[:1]
        if not zones:
            return [self.ev(b, Status.NO_SETUP, explanation="no eligible virgin CPR") for b in candles]
        approach: dict[str, str | None] = {z.name: None for z in zones}
        live = {z.name: True for z in zones}
        out: list[Evaluation] = []
        for i, b in enumerate(candles):
            prev_close = candles[i - 1].close if i else b.open
            fired = None
            for z in zones:
                if not live[z.name]:
                    continue
                tol = pct_of(b.close, self.p.confirmation_tolerance_pct)
                reach = b.low <= z.top + tol and b.high >= z.bottom - tol
                if approach[z.name] is None:
                    if not reach:
                        continue
                    approach[z.name] = _side(prev_close, z.bottom, z.top)
                side = approach[z.name]
                ev = self._check(candles, i, ctx, z, side, prev_close, tol)
                closed_through = (side == "BELOW" and b.close > z.top) or (side == "ABOVE" and b.close < z.bottom)
                if ev is not None:
                    live[z.name] = False  # one trigger per zone
                    fired = fired or ev
                elif closed_through:
                    live[z.name] = False  # consumed: no longer eligible today
            if fired:
                out.append(fired)
            else:
                watching = [z.name for z in zones if live[z.name] and approach[z.name]]
                out.append(
                    self.ev(
                        b,
                        Status.CANDIDATE if watching else Status.NO_SETUP,
                        explanation="price at a virgin CPR" if watching else "no virgin CPR in play",
                        details={"zones": watching} if watching else {},
                    )
                )
        return out

    def _check(self, candles, i, ctx, z: Zone, side: str, prev_close: Decimal, tol: Decimal) -> Evaluation | None:
        b = candles[i]
        cp = self.shared.candle
        directions = {"BELOW": [SHORT], "ABOVE": [LONG], "INSIDE": [SHORT, LONG]}[side]
        for d in directions:
            long = d == LONG
            pat = confirmation(candles, i, long, cp)
            through = b.close < z.bottom if long else b.close > z.top
            if pat and not through and side != "INSIDE":
                near = pat.low <= z.top + tol if long else pat.high >= z.bottom - tol
                if near:
                    return self._fire(candles, i, ctx, z, d, pat.high if not long else pat.low, "A_CONFIRMATION")
            was_inside = z.bottom <= prev_close <= z.top
            back_out = b.close > z.top if long else b.close < z.bottom
            if was_inside and back_out:
                return self._fire(candles, i, ctx, z, d, b.low if long else b.high, "B_FAILED_BREAK")
        return None

    def _fire(self, candles, i, ctx, z: Zone, d: Direction, extreme: Decimal, kind: str) -> Evaluation:
        b = candles[i]
        tol = pct_of(extreme, ctx.near_pct)
        level, basis = extreme, "TRIGGER_EXTREME"
        if d == SHORT:
            r1 = ctx.pivot("daily", "r1")
            if r1 is not None and extreme < r1 <= extreme + tol:
                level, basis = r1, "TRIGGER_EXTREME_R1"
        else:
            s1 = ctx.pivot("daily", "s1")
            if s1 is not None and extreme - tol <= s1 < extreme:
                level, basis = s1, "TRIGGER_EXTREME_S1"
        stops = [(basis, level), ("VIRGIN_CPR_PIVOT", z.pivot)]
        return self.trigger(
            candles,
            i,
            ctx,
            d,
            stops=stops,
            barriers=levels_beyond(ctx.major_levels(), b.close, d),
            trigger_level=z.bottom if d == SHORT else z.top,
            flags=(kind,),
            explanation=f"virgin CPR from {z.session} ({kind.lower()})",
            details={
                "zone_session": str(z.session),
                "zone_age_days": z.age_days,
                "zone_top": str(z.top),
                "zone_bottom": str(z.bottom),
            },
        )


# ---------------------------------------------------------------------------------------------------------------
@dataclass
class _GapState:
    session_index: int
    border: Decimal
    filled: bool = False
    used: bool = False


class GapDownRejection(Strategy):
    """S10: a gap down (up to 3 sessions old) fills, then the first close above its border must be a strong green
    candle: long. A weaker close above the border uses the breakout up."""

    strategy_id = "S10"

    class ParamsModel(Params):
        require_big_breakout: bool
        breakout_min_body_pct: Decimal
        require_base: bool
        base_min_candles: int

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        sessions = [list(s.candles) for s in ctx.prior_sessions] + [candles]
        t = len(sessions) - 1
        gaps: list[_GapState] = []
        for j in range(max(1, t - ctx.gap_max_days + 1), t + 1):
            if not sessions[j] or not sessions[j - 1]:
                continue
            border = min(x.low for x in sessions[j - 1])
            if sessions[j][0].open <= border - pct_of(border, ctx.gap_min_pct):
                g = _GapState(j, border)
                for day in sessions[j:t]:  # earlier days: fill and breakout already decided there
                    for x in day:
                        self._advance(g, x)
                if not g.used:
                    gaps.append(g)
        if not gaps:
            return [self.ev(b, Status.NO_SETUP, explanation="no open gap down in the window") for b in candles]
        out: list[Evaluation] = []
        for i, b in enumerate(candles):
            fired = None
            for g in sorted(gaps, key=lambda g: -g.session_index):
                if g.used:
                    continue
                breakout = self._advance(g, b)
                if breakout and fired is None:
                    fired = self._breakout(candles, i, ctx, g)
            if fired:
                out.append(fired)
            else:
                live = [str(g.border) for g in gaps if not g.used]
                out.append(
                    self.ev(
                        b,
                        Status.CANDIDATE if live else Status.NO_SETUP,
                        explanation="open gap down being watched" if live else "gap breakout used up",
                        details={"borders": live} if live else {},
                    )
                )
        return out

    @staticmethod
    def _advance(g: _GapState, x: Bar) -> bool:
        """Feed one candle; True when this candle is the first close above the border after the fill."""
        if g.used:
            return False
        if not g.filled and x.high >= g.border:
            g.filled = True
        if g.filled and x.close > g.border:
            g.used = True
            return True
        return False

    def _breakout(self, candles: list[Bar], i: int, ctx: StrategyContext, g: _GapState) -> Evaluation:
        b = candles[i]
        r = rng(b)
        strong = bullish(b) and r > 0 and (b.close - b.open) * 100 >= r * self.p.breakout_min_body_pct
        if self.p.require_big_breakout and not strong:
            return self.ev(
                b,
                Status.NO_SETUP,
                direction=LONG,
                reasons=(BREAKOUT_CANDLE_TOO_WEAK,),
                explanation="first close above the gap border was not a strong green candle",
                details={"border": str(g.border)},
            )
        tol = pct_of(g.border, ctx.near_pct)
        run = 0
        for x in reversed(candles[:i]):
            if abs(x.close - g.border) > tol:
                break
            run += 1
        base = run >= self.p.base_min_candles
        if self.p.require_base and not base:
            return self.ev(
                b,
                Status.NO_SETUP,
                direction=LONG,
                reasons=("BASE_REQUIRED",),
                explanation="base required before the breakout",
            )
        extra: list[Level] = []
        if ctx.previous_day_cpr:
            extra += [
                Level("previous_day_cpr_bottom", ctx.previous_day_cpr.bottom),
                Level("previous_day_cpr_top", ctx.previous_day_cpr.top),
            ]
        return self.trigger(
            candles,
            i,
            ctx,
            LONG,
            stops=[("BREAKOUT_CANDLE_LOW", b.low)],
            barriers=levels_beyond(ctx.major_levels() + extra, b.close, LONG),
            trigger_level=g.border,
            flags=("BASE_PRESENT",) if base else (),
            explanation="gap down filled; strong close above the gap border",
            details={"border": str(g.border), "gap_session_offset": len(ctx.prior_sessions) - g.session_index},
        )


# ---------------------------------------------------------------------------------------------------------------
def first_approach_breakout(candles: list[Bar], top: Decimal, bottom: Decimal, min_beyond_pct: Decimal):
    """Rulebook S13 first-approach rule. Yields (index, outcome, direction, inside_closes) per candle where outcome is
    NONE (no approach yet), INSIDE (approach running), BREAKOUT, BOUNCE or AFTER (approach over)."""
    side = None
    inside = 0
    over = False
    for i, b in enumerate(candles):
        if over:
            yield i, "AFTER", None, inside
            continue
        if side is None:
            if not (b.low <= top and b.high >= bottom):
                yield i, "NONE", None, 0
                continue
            prev = candles[i - 1].close if i else b.open
            side = _side(prev, bottom, top)
        beyond = pct_of(b.close, min_beyond_pct)
        if b.close > top:
            if side == "ABOVE":
                over = True
                yield i, "BOUNCE", None, inside
            elif b.close - top >= beyond:
                over = True
                yield i, "BREAKOUT", LONG, inside
            else:
                yield i, "INSIDE", None, inside
        elif b.close < bottom:
            if side == "BELOW":
                over = True
                yield i, "BOUNCE", None, inside
            elif bottom - b.close >= beyond:
                over = True
                yield i, "BREAKOUT", SHORT, inside
            else:
                yield i, "INSIDE", None, inside
        else:
            inside += 1
            yield i, "INSIDE", None, inside


class CPRBO(Strategy):
    """S13: breakout of today's CPR on the session's first approach; average and wide CPRs only."""

    strategy_id = "S13"

    class ParamsModel(Params):
        allowed_width_classes: list[str]
        block_very_wide: bool
        first_approach_only: bool
        min_consolidation_candles: int
        consolidation_flag_candles: int
        breakout_min_close_beyond_pct: Decimal

    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        out: list[Evaluation] = []
        width_ok = ctx.cpr_class in self.p.allowed_width_classes and not (self.p.block_very_wide and ctx.cpr_very_wide)
        other_breaks = self._other_breakouts(ctx)
        for i, outcome, d, inside in first_approach_breakout(
            candles, ctx.cpr_top, ctx.cpr_bottom, self.p.breakout_min_close_beyond_pct
        ):
            b = candles[i]
            if outcome == "BREAKOUT":
                if inside < self.p.min_consolidation_candles:
                    out.append(
                        self.ev(
                            b,
                            Status.NO_SETUP,
                            reasons=("CONSOLIDATION_REQUIRED",),
                            explanation="consolidation inside the CPR required",
                        )
                    )
                    continue
                out.append(self._breakout(candles, i, ctx, d, inside, width_ok, other_breaks))
            elif outcome == "BOUNCE":
                out.append(
                    self.ev(
                        b,
                        Status.NO_SETUP,
                        reasons=("APPROACH_BOUNCED",),
                        explanation="first approach to the CPR bounced: no CPRBO today",
                    )
                )
            elif outcome == "AFTER":
                out.append(
                    self.ev(
                        b,
                        Status.NO_SETUP,
                        reasons=(NOT_FIRST_APPROACH,),
                        explanation="only the first approach to the CPR is eligible",
                    )
                )
            elif outcome == "INSIDE":
                out.append(self.ev(b, Status.CANDIDATE, explanation="price is in the CPR", details={"inside": inside}))
            else:
                out.append(self.ev(b, Status.NO_SETUP, explanation="price has not reached the CPR"))
        return out

    def _other_breakouts(self, ctx: StrategyContext) -> dict:
        """Candle number -> direction of the other index's first-approach CPR breakout (for DUAL_INDEX_CPRBO)."""
        if ctx.other is None:
            return {}
        o = ctx.other.context
        out = {}
        for i, outcome, d, _ in first_approach_breakout(
            list(ctx.other.candles), o.cpr_top, o.cpr_bottom, self.p.breakout_min_close_beyond_pct
        ):
            if outcome == "BREAKOUT":
                out[ctx.other.candles[i].ts] = d
        return out

    def _breakout(self, candles, i, ctx, d: Direction, inside: int, width_ok: bool, other_breaks: dict) -> Evaluation:
        b = candles[i]
        long = d == LONG
        flags: tuple[str, ...] = ()
        if inside >= self.p.consolidation_flag_candles:
            flags += ("CONSOLIDATION",)
        if end_time(b) > self.shared.session.late_afternoon.start:
            flags += ("LATE_SESSION",)
        prev_ts = candles[i - 1].ts if i else None
        if other_breaks.get(b.ts) == d or (prev_ts is not None and other_breaks.get(prev_ts) == d):
            flags += ("DUAL_INDEX_CPRBO",)
        stops = (
            [("CPR_BOTTOM", ctx.cpr_bottom), ("CPR_PIVOT", ctx.cpr_pivot), ("BREAKOUT_CANDLE_LOW", b.low)]
            if long
            else [("CPR_TOP", ctx.cpr_top), ("CPR_PIVOT", ctx.cpr_pivot), ("BREAKOUT_CANDLE_HIGH", b.high)]
        )

        def target(entry: Decimal, stop: Decimal):
            """Next pivot if >= 1.5R away, else 2R; pivots never block; a virgin CPR in the path does."""
            tp = self.shared.target
            risk = abs(entry - stop)
            sign = 1 if long else -1
            pivots = sorted(
                ((sign * (lv.price - entry), lv) for lv in ctx.pivot_levels() if sign * (lv.price - entry) > 0),
                key=lambda t: t[0],
            )
            if pivots and pivots[0][0] >= risk * tp.min_rr:
                dist, tgt = pivots[0][0], Target(pivots[0][1].name, pivots[0][1].price, q(pivots[0][0] / risk))
            else:
                dist = risk * tp.r_multiple
                tgt = Target(f"{tp.r_multiple}R", q(entry + sign * dist), tp.r_multiple)
            virgins = sorted(
                (sign * (p - entry), z.name)
                for z in ctx.virgin_cprs
                for p in (z.bottom, z.top)
                if sign * (p - entry) > 0
            )
            if virgins:
                vd, vn = virgins[0]
                if vd < risk * tp.min_rr:
                    return None, INSUFFICIENT_ROOM
                if vd < dist:
                    tgt = Target(vn, q(entry + sign * vd), q(vd / risk))
            return tgt, None

        ev = self.trigger(
            candles,
            i,
            ctx,
            d,
            stops=stops,
            barriers=[],
            target_override=target,
            trigger_level=ctx.cpr_top if long else ctx.cpr_bottom,
            flags=flags,
            explanation=f"first-approach breakout {'above' if long else 'below'} the CPR",
            details={"inside_closes": inside, "cpr_class": ctx.cpr_class},
        )
        if not width_ok:
            ev = replace(ev, status=Status.REJECTED, reason_codes=(CPR_WIDTH_NOT_ALLOWED, *ev.reason_codes))
        return ev

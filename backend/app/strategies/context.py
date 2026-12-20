"""Strategy input snapshot (spec §9: strategies get finalized candles plus a market-context snapshot; no I/O).

`StrategyContext` holds the pre-market levels of one underlying for one trading day, the last few prior sessions'
5m candles (for setups that span days), and optionally the other index (for cross-index filters). It is built from
the stored context dict (`from_context_dict`) or directly in tests.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.context.bars import Bar
from app.context.cross_index import Level

PIVOT_KEYS = ("pp", "r1", "r2", "r3", "s1", "s2", "s3")


@dataclass(frozen=True)
class Zone:
    name: str
    top: Decimal
    bottom: Decimal
    pivot: Decimal | None = None
    session: date | None = None
    age_days: int | None = None


@dataclass(frozen=True)
class Session:
    trading_date: date
    candles: tuple[Bar, ...]

    @property
    def high(self) -> Decimal:
        return max(b.high for b in self.candles)

    @property
    def low(self) -> Decimal:
        return min(b.low for b in self.candles)


@dataclass(frozen=True)
class StrategyContext:
    underlying: str
    trading_date: date
    pdh: Decimal
    pdl: Decimal
    prev_close: Decimal
    cpr_top: Decimal
    cpr_bottom: Decimal
    cpr_pivot: Decimal
    cpr_class: str = "AVERAGE"  # NARROW | AVERAGE | WIDE | INSUFFICIENT_HISTORY
    cpr_very_wide: bool = False
    pivots: dict[str, dict[str, Decimal]] = field(default_factory=dict)  # daily/weekly/monthly -> pp, r1 ...
    virgin_cprs: tuple[Zone, ...] = ()  # eligible at the start of the day
    daily_swing_highs: tuple[Decimal, ...] = ()
    daily_swing_lows: tuple[Decimal, ...] = ()
    supply_zones: tuple[Zone, ...] = ()  # manual annotation (rulebook §2.5); none until annotation exists
    demand_zones: tuple[Zone, ...] = ()
    gap_borders: tuple[Decimal, ...] = ()  # unfilled prior gaps
    first_candle_median_range: Decimal | None = None
    previous_day_cpr: Zone | None = None
    prior_sessions: tuple[Session, ...] = ()  # oldest first; the last is the previous session
    other: "OtherIndex | None" = None
    context_version: str = ""
    settings_version: int = 0
    data_quality: tuple[str, ...] = ()
    # Context-level parameters from Settings -> context (rulebook §2.5, §2.6, §2.8)
    near_pct: Decimal = Decimal("0.10")
    gap_min_pct: Decimal = Decimal("0.15")
    gap_big_pct: Decimal = Decimal("0.50")
    gap_max_days: int = 3
    swing_bars: int = 3

    def pivot(self, period: str, key: str) -> Decimal | None:
        return self.pivots.get(period, {}).get(key)

    def pivot_levels(self, periods: tuple[str, ...] = ("daily", "weekly", "monthly")) -> list[Level]:
        return [Level(f"{p}_{k}", v) for p in periods for k, v in self.pivots.get(p, {}).items()]

    def major_levels(self) -> list[Level]:
        """Rulebook §2.8 major-level set."""
        out = [
            Level("cpr_top", self.cpr_top),
            Level("cpr_bottom", self.cpr_bottom),
            Level("cpr_pivot", self.cpr_pivot),
            Level("pdh", self.pdh),
            Level("pdl", self.pdl),
        ]
        out += self.pivot_levels()
        for z in self.virgin_cprs:
            out += [Level(f"{z.name}_top", z.top), Level(f"{z.name}_bottom", z.bottom)]
        out += [Level(f"gap_border_{i}", b) for i, b in enumerate(self.gap_borders)]
        for z in self.supply_zones + self.demand_zones:
            out += [Level(f"{z.name}_top", z.top), Level(f"{z.name}_bottom", z.bottom)]
        return out


@dataclass(frozen=True)
class OtherIndex:
    context: StrategyContext  # its own `other` is None
    candles: tuple[Bar, ...]  # its final candles today


def _d(x) -> Decimal:
    return Decimal(str(x))


def from_context_dict(ctx: dict, prior_sessions: list[Session], other: OtherIndex | None = None) -> StrategyContext:
    """Parse a pre-market context dict from `app.context.builder.build_context`. Raises KeyError if levels are
    missing (no previous session); callers report that as CONTEXT_MISSING."""
    prev, c = ctx["previous_day"], ctx["cpr"]
    pivots = {
        period: {k: _d(v) for k, v in p.items() if k in PIVOT_KEYS} for period, p in ctx.get("pivots", {}).items()
    }
    virgins = tuple(
        Zone(
            f"virgin_cpr_{v['session']}",
            _d(v["top"]),
            _d(v["bottom"]),
            _d(v["pivot"]),
            date.fromisoformat(v["session"]),
            v["age_days"],
        )
        for v in ctx.get("virgin_cprs", [])
        if v.get("eligible")
    )
    swings = ctx.get("daily_swings", [])
    pcpr = ctx.get("previous_day_cpr")
    median = ctx.get("first_candle_range_median")
    return StrategyContext(
        underlying=ctx["underlying"],
        trading_date=date.fromisoformat(ctx["trading_date"]),
        pdh=_d(prev["high"]),
        pdl=_d(prev["low"]),
        prev_close=_d(prev["close"]),
        cpr_top=_d(c["top"]),
        cpr_bottom=_d(c["bottom"]),
        cpr_pivot=_d(c["pivot"]),
        cpr_class=c.get("class", "INSUFFICIENT_HISTORY"),
        cpr_very_wide=bool(c.get("very_wide")),
        pivots=pivots,
        virgin_cprs=virgins,
        daily_swing_highs=tuple(_d(s["price"]) for s in swings if s["kind"] == "HIGH"),
        daily_swing_lows=tuple(_d(s["price"]) for s in swings if s["kind"] == "LOW"),
        gap_borders=tuple(_d(g["border"]) for g in ctx.get("gaps", {}).get("open_prior", [])),
        first_candle_median_range=_d(median) if median is not None else None,
        previous_day_cpr=Zone("previous_day_cpr", _d(pcpr["top"]), _d(pcpr["bottom"]), _d(pcpr["pivot"]))
        if pcpr
        else None,
        prior_sessions=tuple(prior_sessions),
        other=other,
        context_version=ctx.get("context_version", ""),
        settings_version=ctx.get("settings_version", 0),
        data_quality=tuple(ctx.get("data_quality", [])),
    )

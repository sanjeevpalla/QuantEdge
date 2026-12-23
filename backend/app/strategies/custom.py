"""User-built strategies (strategy builder).

A custom strategy is a rule definition the owner writes in the dashboard: one direction, up to 10 conditions that
must all hold on a final 5-minute candle, a time window, a stop rule and a cross-index mode. It runs through the
same engine as S01-S15 (`Strategy.trigger`: session, stop distance, shared 2R target with pivot trailing, cross-index
check), so its signals flow unchanged into option setups, the risk engine, paper trading and backtests.

Saving a definition is the owner's approval (spec §4.4 applies to the book's rules; these rules are the owner's own).
Values come only from stored candles and the pre-market context: a missing value (no previous session, too little
history for an indicator) makes the condition false, never a guess.
"""

from __future__ import annotations

import re
from datetime import date, time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.context.bars import Bar
from app.strategies.base import Strategy, end_time, q
from app.strategies.candles import bearish, bearish_pin, bullish, bullish_pin, doji, marubozu, strong
from app.strategies.config import Approval, SharedParams, StrategyConfig
from app.strategies.context import StrategyContext
from app.strategies.option_legs import OptionLegs
from app.strategies.types import Direction, Evaluation, Status

# Every saved version is a strategy of its own (owner decision 2026-12-23): version 1 keeps the plain id (C002),
# later versions add the number (C002v2). At most 10 characters, the width of the strategy_id columns.
ID_PATTERN = re.compile(r"^(C\d{3})(?:v([2-9]|[1-9]\d{1,4}))?$")


def version_id(base: str, version: int) -> str:
    return base if version == 1 else f"{base}v{version}"


def split_id(sid: str) -> tuple[str, int] | None:
    """C002 -> (C002, 1), C002v3 -> (C002, 3); None for anything else."""
    m = ID_PATTERN.match(sid)
    return (m.group(1), int(m.group(2) or 1)) if m else None
MAX_CONDITIONS = 10
MAX_INDICATOR_PERIOD = 200

PIVOT_KEYS = ("pp", "r1", "r2", "r3", "s1", "s2", "s3")
PIVOT_LEVELS = tuple(f"{p}_{k}" for p in ("daily", "weekly", "monthly") for k in PIVOT_KEYS)
LEVELS: dict[str, str] = {
    "pdh": "Previous day high",
    "pdl": "Previous day low",
    "prev_close": "Previous day close",
    "cpr_top": "CPR top",
    "cpr_bottom": "CPR bottom",
    "cpr_pivot": "CPR pivot",
    **{f"{p}_{k}": f"{p.capitalize()} {'pivot' if k == 'pp' else k.upper()}"
       for p in ("daily", "weekly", "monthly") for k in PIVOT_KEYS},
    "day_open": "Today's open",
    "day_high": "Today's high so far (before this candle)",
    "day_low": "Today's low so far (before this candle)",
    "candle1_open": "First candle open",
    "candle1_high": "First candle high",
    "candle1_low": "First candle low",
    "candle1_close": "First candle close",
    "prev_day_candle1_high": "Previous day's first candle high",
    "prev_day_candle1_low": "Previous day's first candle low",
}
METRICS: dict[str, str] = {
    "gap_pct": "Opening gap % (today's open vs previous close)",
    "change_pct": "Change % (close vs previous close)",
    "body_pct": "Candle body as % of its range",
    "range_pct": "Candle range as % of price",
    "cpr_width_pct": "CPR width as % of price",
    "candle_number": "Candle number (09:15 = 1)",
}
PATTERNS: dict[str, str] = {
    "green": "Green candle (close > open)",
    "red": "Red candle (close < open)",
    "doji": "Doji",
    "strong_green": "Strong green candle (body ≥ 60% of range)",
    "strong_red": "Strong red candle (body ≥ 60% of range)",
    "marubozu_green": "Green marubozu",
    "marubozu_red": "Red marubozu",
    "bullish_pin": "Bullish pin bar (long lower wick)",
    "bearish_pin": "Bearish pin bar (long upper wick)",
}
OPS: dict[str, str] = {
    ">": "is above", "<": "is below", ">=": "is at or above", "<=": "is at or below",
    "crosses_above": "crosses above", "crosses_below": "crosses below", "near": "is within",
}
CANDLE_FIELDS = ("open", "high", "low", "close")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CandleOperand(_Strict):
    type: Literal["candle"]
    field: Literal["open", "high", "low", "close"] = "close"
    ago: int = Field(0, ge=0, le=5)  # 0 = this candle, 1 = the one before ...


class LevelOperand(_Strict):
    type: Literal["level"]
    name: str

    @field_validator("name")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in LEVELS:
            raise ValueError(f"unknown level {v!r}")
        return v


class IndicatorOperand(_Strict):
    type: Literal["indicator"]
    name: Literal["ema", "sma", "rsi"]
    period: int = Field(ge=2, le=MAX_INDICATOR_PERIOD)


class MetricOperand(_Strict):
    type: Literal["metric"]
    name: str

    @field_validator("name")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in METRICS:
            raise ValueError(f"unknown metric {v!r}")
        return v


class NumberOperand(_Strict):
    type: Literal["number"]
    value: Decimal


Operand = Annotated[CandleOperand | LevelOperand | IndicatorOperand | MetricOperand | NumberOperand,
                    Field(discriminator="type")]


class Compare(_Strict):
    kind: Literal["compare"] = "compare"
    left: Operand
    op: Literal[">", "<", ">=", "<=", "crosses_above", "crosses_below", "near"]
    right: Operand
    tolerance_pct: Decimal = Field(Decimal("0.10"), gt=0, le=5)  # only for "near"


class PatternCond(_Strict):
    kind: Literal["pattern"]
    pattern: str
    ago: int = Field(0, ge=0, le=5)

    @field_validator("pattern")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in PATTERNS:
            raise ValueError(f"unknown candle pattern {v!r}")
        return v


Condition = Annotated[Compare | PatternCond, Field(discriminator="kind")]


class Window(_Strict):
    start: time = time(9, 20)  # earliest trigger-candle close (IST)
    end: time = time(15, 0)  # latest trigger-candle close; never after the shared last entry time

    @model_validator(mode="after")
    def _order(self) -> Window:
        if self.end <= self.start:
            raise ValueError("window end must be after its start")
        if self.start < time(9, 20) or self.end > time(15, 30):
            raise ValueError("window must lie inside 09:20-15:30")
        return self


class StopRule(_Strict):
    type: Literal["candle", "level", "percent", "points"] = "candle"
    level: str | None = None  # for type=level
    value: Decimal | None = Field(None, gt=0)  # percent or points

    @model_validator(mode="after")
    def _complete(self) -> StopRule:
        if self.type == "level" and self.level not in LEVELS:
            raise ValueError("a level stop needs a known level")
        if self.type in ("percent", "points") and self.value is None:
            raise ValueError(f"a {self.type} stop needs a value")
        if self.type == "percent" and self.value is not None and self.value > 5:
            raise ValueError("percent stop must be at most 5")
        return self


class OptionPlan(_Strict):
    """The strategy's own option trade (replaces Settings -> options for its signals). `modes` is the order in
    which structures are tried; the first one the risk engine allows is taken (spec §10.3)."""

    modes: list[Literal["BUY_OPTIONS", "DEFINED_RISK_SELLING"]] = Field(min_length=1, max_length=2)
    strike_selection: Literal["ATM", "ITM1", "OTM1"] = "ATM"  # long options
    spread_short_strike: Literal["ATM", "OTM1"] = "ATM"  # credit spreads
    spread_width_strikes: int = Field(1, ge=1, le=10)
    min_days_to_expiry: int = Field(0, ge=0, le=7)  # 0 = nearest listed expiry, including expiry day

    @field_validator("modes")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("each option mode once")
        return v

    def settings_fields(self) -> dict:
        """The Settings -> options fields this plan replaces."""
        return {"modes": list(self.modes), "default_strike_selection": self.strike_selection,
                "spread_short_strike": self.spread_short_strike, "spread_width_strikes": self.spread_width_strikes,
                "min_days_to_expiry": self.min_days_to_expiry}


class TradePolicy(_Strict):
    """How a strategy's trades are held and sized (spec §10.6). INTRADAY closes at `square_off` (None = Settings ->
    market); OVERNIGHT keeps a position open after the session and closes it at `exit_next_day_at` on the next
    trading day. The daily trade limit and capital belong to the strategy's account, set when it is backtested or
    paper traded (spec v1.11); a stored `max_trades_per_day` is ignored."""

    holding: Literal["INTRADAY", "OVERNIGHT"] = "INTRADAY"
    square_off: time | None = None
    exit_next_day_at: time = time(9, 25)
    sizing: Literal["FIXED_LOTS", "RISK_BUDGET"] = "FIXED_LOTS"
    lots: int = Field(1, ge=1, le=50)  # FIXED_LOTS; also the most lots a RISK_BUDGET trade may take
    risk_budget_inr: int | None = Field(None, ge=100, le=10_000_000)  # RISK_BUDGET: rupees at risk to the stop

    @model_validator(mode="before")
    @classmethod
    def _drop_account_limit(cls, v):
        return {k: x for k, x in v.items() if k != "max_trades_per_day"} if isinstance(v, dict) else v

    @model_validator(mode="after")
    def _complete(self) -> TradePolicy:
        if self.sizing == "RISK_BUDGET" and self.risk_budget_inr is None:
            raise ValueError("risk budget sizing needs risk_budget_inr")
        for t in (self.square_off, self.exit_next_day_at):
            if t is not None and not time(9, 15) <= t <= time(15, 30):
                raise ValueError("policy times must lie inside 09:15-15:30")
        return self


class PremiumBreakout(_Strict):
    """Option premium breakout (strategy builder kind `premium_breakout`, spec §10.6). At `selection_time` each
    side picks the contract whose last traded premium is inside [premium_min, premium_max] and nearest
    `premium_target`, and freezes it. It is bought when its premium reaches `entry_multiplier` x the frozen
    premium; the stop is `stop_multiplier` x the entry fill. Exits follow `policy`."""

    kind: Literal["premium_breakout"]
    underlying: Literal["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"] = "NIFTY"
    sides: list[Literal["CE", "PE"]] = Field(default_factory=lambda: ["CE", "PE"], min_length=1, max_length=2)
    selection_time: time = time(9, 20)
    premium_min: Decimal = Field(Decimal(50), gt=0)
    premium_max: Decimal = Field(Decimal(75), gt=0)
    premium_target: Decimal = Field(Decimal("62.5"), gt=0)
    skip_expiry_day: bool = True  # on an expiry day, use the next expiry instead of the one expiring
    min_days_to_expiry: int = Field(0, ge=0, le=30)
    entry_multiplier: Decimal = Field(Decimal("1.5"), gt=1, le=10)
    entry_validity: Literal["SESSION", "UNTIL_EXIT"] = "SESSION"  # UNTIL_EXIT: an untriggered entry stays live
    entry_until: time = time(15, 30)  # last moment an entry may trigger on the selection day
    stop_multiplier: Decimal = Field(Decimal("0.5"), gt=0, lt=1)
    max_stops_per_day: int = Field(1, ge=1, le=5)
    stop_scope: Literal["STRATEGY", "PER_SIDE"] = "STRATEGY"
    policy: TradePolicy = TradePolicy(holding="OVERNIGHT", exit_next_day_at=time(9, 25))

    @field_validator("sides")
    @classmethod
    def _unique_sides(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("each side once")
        return sorted(v)

    @model_validator(mode="after")
    def _check(self) -> PremiumBreakout:
        if not self.premium_min <= self.premium_target <= self.premium_max:
            raise ValueError("the target premium must lie inside the premium band")
        t = self.selection_time
        if not time(9, 20) <= t <= time(15, 0) or t.minute % 5 or t.second:
            raise ValueError("selection time must be a 5-minute candle close between 09:20 and 15:00")
        if not t < self.entry_until <= time(15, 30):
            raise ValueError("entry_until must be after the selection time and no later than 15:30")
        if self.entry_validity == "UNTIL_EXIT" and self.policy.holding != "OVERNIGHT":
            raise ValueError("an entry can only stay live into the next session with overnight holding")
        if self.policy.holding == "INTRADAY" and self.policy.square_off is not None \
                and self.policy.square_off <= t:
            raise ValueError("square-off must be after the selection time")
        return self

    @property
    def direction(self) -> str:
        return "BOTH" if len(self.sides) == 2 else ("LONG" if self.sides == ["CE"] else "SHORT")

    def expiry_min_days(self) -> int:
        return max(self.min_days_to_expiry, 1 if self.skip_expiry_day else 0)


class Definition(_Strict):
    kind: Literal["signal"] = "signal"
    direction: Literal["LONG", "SHORT"]
    conditions: list[Condition] = Field(min_length=1, max_length=MAX_CONDITIONS)
    window: Window = Window()
    max_signals_per_day: int = Field(1, ge=1, le=5)
    stop: StopRule = StopRule()
    cross_index: Literal["OFF", "BLOCK_ON_OPPOSING_MAJOR_LEVEL", "CONFIRM", "NEUTRAL_ALLOWED"] = "OFF"
    options: OptionPlan | None = None  # None: the Settings -> options defaults


class Meta(_Strict):
    name: str = Field(min_length=3, max_length=80)
    description: str = Field("", max_length=2000)


# ---- evaluation ----------------------------------------------------------------------------------------------


class _Series:
    """Prior sessions' candles followed by today's, with indicator caches. Index `p + i` is today's candle i."""

    def __init__(self, ctx: StrategyContext, today: list[Bar]):
        prior = [b for s in ctx.prior_sessions for b in s.candles]
        self.bars = prior + today
        self.p = len(prior)
        self.prev_day = list(ctx.prior_sessions[-1].candles) if ctx.prior_sessions else []
        self._cache: dict[tuple, list[Decimal | None]] = {}

    def indicator(self, name: str, period: int) -> list[Decimal | None]:
        key = (name, period)
        if key not in self._cache:
            closes = [b.close for b in self.bars]
            self._cache[key] = {"ema": _ema, "sma": _sma, "rsi": _rsi}[name](closes, period)
        return self._cache[key]


def _sma(xs: list[Decimal], n: int) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(xs)
    s = Decimal(0)
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def _ema(xs: list[Decimal], n: int) -> list[Decimal | None]:
    """SMA-seeded EMA (the Live Chart's formula)."""
    out: list[Decimal | None] = [None] * len(xs)
    if len(xs) < n:
        return out
    k = Decimal(2) / (n + 1)
    e = sum(xs[:n], Decimal(0)) / n
    out[n - 1] = e
    for i in range(n, len(xs)):
        e = xs[i] * k + e * (1 - k)
        out[i] = e
    return out


def _rsi(xs: list[Decimal], n: int) -> list[Decimal | None]:
    """Wilder's RSI."""
    out: list[Decimal | None] = [None] * len(xs)
    if len(xs) <= n:
        return out
    gains = losses = Decimal(0)
    for i in range(1, n + 1):
        d = xs[i] - xs[i - 1]
        gains += max(d, Decimal(0))
        losses += max(-d, Decimal(0))
    ag, al = gains / n, losses / n

    def val() -> Decimal:
        return Decimal(100) if al == 0 else Decimal(100) - Decimal(100) / (1 + ag / al)

    out[n] = val()
    for i in range(n + 1, len(xs)):
        d = xs[i] - xs[i - 1]
        ag = (ag * (n - 1) + max(d, Decimal(0))) / n
        al = (al * (n - 1) + max(-d, Decimal(0))) / n
        out[i] = val()
    return out


def level_value(name: str, ctx: StrategyContext, today: list[Bar], i: int, series: _Series) -> Decimal | None:
    if name == "pdh":
        return ctx.pdh
    if name == "pdl":
        return ctx.pdl
    if name == "prev_close":
        return ctx.prev_close
    if name == "cpr_top":
        return ctx.cpr_top
    if name == "cpr_bottom":
        return ctx.cpr_bottom
    if name == "cpr_pivot":
        return ctx.cpr_pivot
    if name in PIVOT_LEVELS:
        period, key = name.split("_", 1)
        return ctx.pivot(period, key)
    if name == "day_open":
        return today[0].open if today else None
    if name in ("day_high", "day_low"):
        before = today[:i]
        if not before:
            return None
        return max(b.high for b in before) if name == "day_high" else min(b.low for b in before)
    if name.startswith("candle1_"):
        if not today or i < 1:  # the first candle must have closed before this one
            return None
        return getattr(today[0], name.split("_", 1)[1])
    if name.startswith("prev_day_candle1_"):
        return getattr(series.prev_day[0], name.rsplit("_", 1)[1]) if series.prev_day else None
    return None


class CustomStrategy(Strategy):
    """Runs one saved definition. `strategy_id` is set per instance (C001, ...)."""

    def __init__(self, config: StrategyConfig, shared: SharedParams, definition: Definition):
        self.strategy_id = config.strategy_id  # instance attribute: one class serves every custom strategy
        super().__init__(config, shared)
        self.d = definition

    # ---- engine contract
    def _scan(self, candles: list[Bar], ctx: StrategyContext) -> list[Evaluation]:
        series = _Series(ctx, candles)
        direction = Direction(self.d.direction)
        out: list[Evaluation] = []
        fired = 0
        prev_all = False
        for i, b in enumerate(candles):
            # outside the window a candle never qualifies, so the first qualifying candle inside it triggers
            ok = self.session_allowed(b) and all(self._holds(c, ctx, candles, i, series) for c in self.d.conditions)
            edge = ok and not prev_all  # one trigger per run of qualifying candles
            prev_all = ok
            if not edge:
                out.append(self.ev(b, Status.NO_SETUP))
                continue
            if fired >= self.d.max_signals_per_day:
                out.append(self.ev(b, Status.NO_SETUP, explanation="daily signal limit reached"))
                continue
            stop_level = self._stop_level(b, ctx, candles, i, series, direction)
            ev = self.trigger(candles, i, ctx, direction, stops=[(self.d.stop.type, stop_level)], barriers=[],
                              trigger_level=None, explanation=self._explain(direction),
                              details={"conditions": len(self.d.conditions), "stop_rule": self.d.stop.model_dump(
                                  mode="json")})
            fired += 1
            out.append(ev)
        return out

    def session_allowed(self, b: Bar) -> bool:
        t = end_time(b)
        return self.d.window.start <= t <= min(self.d.window.end, self.shared.session.last_entry_time)

    def cross_check(self, ctx: StrategyContext, direction: Direction, b: Bar) -> str | None:
        return None if self.d.cross_index == "OFF" else super().cross_check(ctx, direction, b)

    # ---- pieces
    def _explain(self, direction: Direction) -> str:
        side = "Long" if direction == Direction.LONG else "Short"
        return f"{side}: all {len(self.d.conditions)} condition(s) of {self.config.name} hold"

    def _stop_level(self, b: Bar, ctx, candles, i, series, direction: Direction) -> Decimal | None:
        s = self.d.stop
        long = direction == Direction.LONG
        if s.type == "candle":
            return b.low if long else b.high
        if s.type == "level":
            return level_value(s.level, ctx, candles, i, series)
        dist = b.close * s.value / 100 if s.type == "percent" else s.value
        return q(b.close - dist) if long else q(b.close + dist)

    def _value(self, o, ctx, candles: list[Bar], j: int, series: _Series) -> Decimal | None:
        """Operand value at today's candle index j (j may be negative for candle operands: prior sessions)."""
        k = series.p + j
        if o.type == "number":
            return o.value
        if o.type == "candle":
            k -= o.ago
            return getattr(series.bars[k], o.field) if 0 <= k < len(series.bars) else None
        if o.type == "indicator":
            vals = series.indicator(o.name, o.period)
            return vals[k] if 0 <= k < len(vals) else None
        if o.type == "level":
            return level_value(o.name, ctx, candles, j, series) if j >= 0 else None
        if o.type == "metric":
            if j < 0:
                return None
            b = candles[j]
            if o.name == "gap_pct":
                return (candles[0].open - ctx.prev_close) / ctx.prev_close * 100 if ctx.prev_close else None
            if o.name == "change_pct":
                return (b.close - ctx.prev_close) / ctx.prev_close * 100 if ctx.prev_close else None
            if o.name == "body_pct":
                r = b.high - b.low
                return abs(b.close - b.open) / r * 100 if r else Decimal(0)
            if o.name == "range_pct":
                return (b.high - b.low) / b.close * 100 if b.close else None
            if o.name == "cpr_width_pct":
                return (ctx.cpr_top - ctx.cpr_bottom) / ctx.cpr_pivot * 100 if ctx.cpr_pivot else None
            if o.name == "candle_number":
                return Decimal(j + 1)
        return None

    def _holds(self, c, ctx, candles: list[Bar], i: int, series: _Series) -> bool:
        if c.kind == "pattern":
            j = i - c.ago
            if j < 0:
                return False
            b, p = candles[j], self.shared.candle
            return {
                "green": lambda: bullish(b), "red": lambda: bearish(b), "doji": lambda: doji(b, p),
                "strong_green": lambda: bullish(b) and strong(b, p), "strong_red": lambda: bearish(b) and strong(b, p),
                "marubozu_green": lambda: bullish(b) and marubozu(b, p),
                "marubozu_red": lambda: bearish(b) and marubozu(b, p),
                "bullish_pin": lambda: bullish_pin(b, p), "bearish_pin": lambda: bearish_pin(b, p),
            }[c.pattern]()
        a, z = self._value(c.left, ctx, candles, i, series), self._value(c.right, ctx, candles, i, series)
        if a is None or z is None:
            return False
        if c.op in ("crosses_above", "crosses_below"):
            pa, pz = self._value(c.left, ctx, candles, i - 1, series), self._value(c.right, ctx, candles, i - 1, series)
            if pa is None or pz is None:
                return False
            return (pa <= pz and a > z) if c.op == "crosses_above" else (pa >= pz and a < z)
        if c.op == "near":
            return abs(a - z) <= abs(z) * c.tolerance_pct / 100
        return {">": a > z, "<": a < z, ">=": a >= z, "<=": a <= z}[c.op]


def to_config(sid: str, name: str, version: int, d: Definition, approved_at: date, owner: str) -> StrategyConfig:
    return StrategyConfig(
        strategy_id=sid, name=name, version=f"1.0.{version}", enabled=False, status="READY", source_pages="-",
        direction=d.direction, required_levels=sorted(_levels_used(d)),
        cross_index="CUSTOM" if d.cross_index == "OFF" else d.cross_index, allowed_sessions=None,
        params={}, provenance={}, approval=Approval(approved_by=owner, approved_at=approved_at),
    )


def _levels_used(d: Definition) -> set[str]:
    out = set()
    for c in d.conditions:
        if c.kind == "compare":
            for o in (c.left, c.right):
                if o.type == "level":
                    out.add(o.name.upper())
    if d.stop.type == "level" and d.stop.level:
        out.add(d.stop.level.upper())
    return out


def parse_definition(raw: dict) -> Definition | PremiumBreakout | OptionLegs:
    """A stored or submitted definition. Definitions saved before kinds existed have no `kind`: signal."""
    if isinstance(raw, dict) and raw.get("kind") == "premium_breakout":
        return PremiumBreakout.model_validate(raw)
    if isinstance(raw, dict) and raw.get("kind") == "option_legs":
        return OptionLegs.model_validate(raw)
    return Definition.model_validate(raw)


RUNNABLE_KINDS = ("signal", "premium_breakout")  # option_legs: builder only until its engine is built (§10.7)


def kind_of(raw: dict | None) -> str:
    return (raw or {}).get("kind") or "signal"


class OptionLegsStrategy(Strategy):
    """A multi-leg option strategy in the registry. It emits no index signals and has no engine yet: research
    only, so it can be listed but neither switched on nor backtested."""

    def __init__(self, config: StrategyConfig, shared: SharedParams, definition: OptionLegs):
        self.strategy_id = config.strategy_id
        super().__init__(config, shared)
        self.d = definition

    def scan(self, candles, context) -> list[Evaluation]:
        return []


class PremiumStrategy(Strategy):
    """A premium-breakout strategy in the strategy registry. It emits no index signals: its decisions are made on
    option premiums (paper trading: app.paper.premium; backtest: app.backtest.btst)."""

    def __init__(self, config: StrategyConfig, shared: SharedParams, definition: PremiumBreakout):
        self.strategy_id = config.strategy_id
        super().__init__(config, shared)
        self.d = definition

    def scan(self, candles, context) -> list[Evaluation]:
        return []


def build(sid: str, name: str, version: int, definition: dict, shared: SharedParams, approved_at: date,
          owner: str) -> Strategy:
    d = parse_definition(definition)
    if isinstance(d, PremiumBreakout | OptionLegs):
        cfg = StrategyConfig(
            strategy_id=sid, name=name, version=f"1.0.{version}", enabled=False,
            status="READY" if isinstance(d, PremiumBreakout) else "RESEARCH_ONLY",
            source_pages="-", direction=d.direction, required_levels=[], cross_index="CUSTOM",
            allowed_sessions=None, params={}, provenance={}, approval=Approval(approved_by=owner,
                                                                               approved_at=approved_at))
        return PremiumStrategy(cfg, shared, d) if isinstance(d, PremiumBreakout) else OptionLegsStrategy(cfg, shared, d)
    return CustomStrategy(to_config(sid, name, version, d, approved_at, owner), shared, d)


# ---- plain-language summary (dashboard) ----------------------------------------------------------------------


def _operand_text(o) -> str:
    if o.type == "number":
        return f"{o.value.normalize():f}"
    if o.type == "candle":
        when = "" if o.ago == 0 else f" ({o.ago} candle{'s' if o.ago > 1 else ''} ago)"
        return f"candle {o.field}{when}"
    if o.type == "indicator":
        return f"{o.name.upper()} {o.period}"
    if o.type == "level":
        return LEVELS[o.name]
    return METRICS[o.name]


def describe(d: Definition) -> list[str]:
    lines = []
    for c in d.conditions:
        if c.kind == "pattern":
            when = "this candle" if c.ago == 0 else f"{c.ago} candle{'s' if c.ago > 1 else ''} ago"
            lines.append(f"{PATTERNS[c.pattern]} ({when})")
        elif c.op == "near":
            tol = f"{c.tolerance_pct.normalize():f}%"
            lines.append(f"{_operand_text(c.left)} is within {tol} of {_operand_text(c.right)}")
        else:
            lines.append(f"{_operand_text(c.left)} {OPS[c.op]} {_operand_text(c.right)}")
    return lines


def stop_text(s: StopRule, direction: str) -> str:
    beyond = "below" if direction == "LONG" else "above"
    if s.type == "candle":
        return f"{beyond.capitalize()} the trigger candle's {'low' if direction == 'LONG' else 'high'}"
    if s.type == "level":
        return f"{beyond.capitalize()} {LEVELS[s.level]}"
    if s.type == "percent":
        return f"{s.value.normalize():f}% {beyond} entry"
    return f"{s.value.normalize():f} points {beyond} entry"


MODE_TEXT = {"BUY_OPTIONS": "long option", "DEFINED_RISK_SELLING": "credit spread"}


def option_text(o: OptionPlan | None, direction: str) -> str:
    if o is None:
        return "Settings defaults"
    parts = []
    for m in o.modes:
        if m == "BUY_OPTIONS":
            parts.append(f"buy {o.strike_selection} {'call' if direction == 'LONG' else 'put'}")
        else:
            kind = "bull put" if direction == "LONG" else "bear call"
            parts.append(f"{kind} spread (short {o.spread_short_strike}, {o.spread_width_strikes} strike"
                         f"{'s' if o.spread_width_strikes > 1 else ''} wide)")
    expiry = "nearest expiry" if o.min_days_to_expiry == 0 else f"expiry at least {o.min_days_to_expiry} day" \
        f"{'s' if o.min_days_to_expiry > 1 else ''} away"
    return f"{', else '.join(parts)}; {expiry}"


def _n(x: Decimal) -> str:
    return f"{x.normalize():f}"


def policy_text(p: TradePolicy) -> str:
    if p.holding == "OVERNIGHT":
        hold = f"held overnight, closed at {p.exit_next_day_at:%H:%M} on the next trading day"
    else:
        hold = f"intraday, closed at {p.square_off:%H:%M}" if p.square_off else "intraday, Settings square-off"
    size = (f"{p.lots} lot{'s' if p.lots > 1 else ''}" if p.sizing == "FIXED_LOTS"
            else f"sized to ₹{p.risk_budget_inr:,} risk (at most {p.lots} lot{'s' if p.lots > 1 else ''})")
    return f"{hold}; {size}"


def premium_summary(d: PremiumBreakout) -> list[str]:
    sides = " and ".join({"CE": "call", "PE": "put"}[s] for s in d.sides)
    expiry = "next expiry (skipping one that expires that day)" if d.skip_expiry_day else "nearest expiry"
    if d.min_days_to_expiry:
        expiry += f", at least {d.min_days_to_expiry} days away"
    until = "the next session's exit" if d.entry_validity == "UNTIL_EXIT" else f"{d.entry_until:%H:%M}"
    scope = "across both sides" if d.stop_scope == "STRATEGY" else "per side"
    return [
        f"At {d.selection_time:%H:%M}: pick the {d.underlying} {sides} priced ₹{_n(d.premium_min)}-"
        f"{_n(d.premium_max)} nearest ₹{_n(d.premium_target)} ({expiry}); the contract is frozen",
        f"Buy when its premium reaches {_n(d.entry_multiplier)}× the {d.selection_time:%H:%M} premium "
        f"(order valid until {until})",
        f"Stop at {_n(d.stop_multiplier)}× the entry fill; at most {d.max_stops_per_day} stop"
        f"{'s' if d.max_stops_per_day > 1 else ''} a day {scope}, then no new entries",
    ]


def plan_for(strategy) -> OptionPlan | None:
    """The option plan of a built strategy object, if it is a custom strategy that has one."""
    d = getattr(strategy, "d", None)
    return d.options if isinstance(d, Definition) else None


def catalog() -> dict:
    """Building blocks for the builder UI."""
    return {
        "levels": [{"value": k, "label": v} for k, v in LEVELS.items()],
        "metrics": [{"value": k, "label": v} for k, v in METRICS.items()],
        "patterns": [{"value": k, "label": v} for k, v in PATTERNS.items()],
        "ops": [{"value": k, "label": v} for k, v in OPS.items()],
        "indicators": [{"value": "ema", "label": "EMA"}, {"value": "sma", "label": "SMA"},
                       {"value": "rsi", "label": "RSI"}],
        "candle_fields": list(CANDLE_FIELDS),
        "max_conditions": MAX_CONDITIONS,
    }

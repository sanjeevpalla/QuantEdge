"""Signal engine: runs the strategies for one underlying and day and applies the cross-strategy rules
(rulebook §3, spec §9.1).

- S09 suppresses S04 on the same underlying and day once S09 is CONFIRMED (`DUPLICATE_SETUP`).
- Opposite-direction CONFIRMED signals on the same candle cancel each other (`CONFLICTING_SIGNALS`).
- Same-direction CONFIRMED signals on the same candle merge into one setup listing every strategy; the merged
  setup keeps the signal with the stop furthest from entry (the most conservative risk), and its target.
- Every signal gets the dedupe key trading_date + underlying + strategy + direction + trigger candle + rule version.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from app.context.bars import Bar
from app.strategies.base import Strategy
from app.strategies.context import StrategyContext
from app.strategies.types import CONFLICTING_SIGNALS, DUPLICATE_SETUP, Evaluation, Status

SUPPRESSED = "SUPPRESSED"


@dataclass(frozen=True)
class Signal:
    trading_date: date
    underlying: str
    evaluation: Evaluation  # the primary evaluation
    status: str  # CONFIRMED | REJECTED | SUPPRESSED
    strategy_ids: tuple[str, ...]
    rule_versions: dict[str, str]
    research: bool = False  # produced by a strategy that is not enabled (research mode)
    reason_codes: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    merged: tuple[Evaluation, ...] = field(default_factory=tuple)

    @property
    def dedupe_key(self) -> str:
        e = self.evaluation
        versions = "+".join(f"{s}@{self.rule_versions[s]}" for s in self.strategy_ids)
        direction = e.direction.value if e.direction else "NONE"
        return f"{self.trading_date.isoformat()}|{self.underlying}|{versions}|{direction}|{e.candle_ts.isoformat()}"

    def as_dict(self) -> dict:
        return {
            "dedupe_key": self.dedupe_key,
            "trading_date": self.trading_date.isoformat(),
            "underlying": self.underlying,
            "status": self.status,
            "strategy_ids": list(self.strategy_ids),
            "rule_versions": self.rule_versions,
            "research": self.research,
            "reason_codes": list(self.reason_codes),
            "flags": list(self.flags),
            "evaluation": self.evaluation.as_dict(),
            "merged": [m.as_dict() for m in self.merged],
        }


def run_day(
    underlying: str,
    candles: Sequence[Bar],
    ctx: StrategyContext,
    strategies: dict[str, Strategy],
    enabled: Iterable[str],
    research: bool = False,
) -> list[Signal]:
    """Signals for one underlying and day from final candles. `research=True` also runs strategies that are not
    enabled (or not READY), marking their signals as research."""
    enabled = set(enabled)
    triggers: list[tuple[Evaluation, bool]] = []
    for sid, strat in sorted(strategies.items()):
        is_live = sid in enabled and strat.config.status == "READY"
        if not (is_live or research):
            continue
        triggers += [(ev, not is_live) for ev in strat.scan(candles, ctx) if ev.is_trigger]

    d = ctx.trading_date
    versions = {sid: s.version for sid, s in strategies.items()}
    signals = [
        Signal(
            d,
            underlying,
            ev,
            ev.status.value,
            (ev.strategy_id,),
            {ev.strategy_id: versions[ev.strategy_id]},
            research=res,
            reason_codes=ev.reason_codes,
            flags=ev.flags,
        )
        for ev, res in triggers
    ]
    signals = _suppress_evening_star(signals, strategies)
    return _resolve_conflicts(signals)


def _suppress_evening_star(signals: list[Signal], strategies: dict[str, Strategy]) -> list[Signal]:
    s04 = strategies.get("S04")
    if s04 is None or not getattr(s04.p, "suppressed_by_s09", False):
        return signals
    s09 = [s for s in signals if s.strategy_ids == ("S09",) and s.status == Status.CONFIRMED.value]
    if not s09:
        return signals
    first = min(s.evaluation.candle_ts for s in s09)
    return [
        replace(s, status=SUPPRESSED, reason_codes=(DUPLICATE_SETUP, *s.reason_codes))
        if s.strategy_ids == ("S04",) and s.status == Status.CONFIRMED.value and s.evaluation.candle_ts >= first
        else s
        for s in signals
    ]


def _resolve_conflicts(signals: list[Signal]) -> list[Signal]:
    confirmed: dict = defaultdict(list)
    out: list[Signal] = []
    for s in signals:
        if s.status == Status.CONFIRMED.value and not s.research:
            confirmed[s.evaluation.candle_ts].append(s)
        else:
            out.append(s)
    for _, group in sorted(confirmed.items()):
        directions = {s.evaluation.direction for s in group}
        if len(directions) > 1:
            out += [replace(s, status=SUPPRESSED, reason_codes=(CONFLICTING_SIGNALS, *s.reason_codes)) for s in group]
        elif len(group) == 1:
            out += group
        else:
            primary = max(group, key=lambda s: abs(s.evaluation.entry - s.evaluation.stop))
            ids = tuple(sorted(sid for s in group for sid in s.strategy_ids))
            versions = {k: v for s in group for k, v in s.rule_versions.items()}
            flags = tuple(dict.fromkeys(f for s in group for f in s.flags))
            out.append(
                replace(
                    primary,
                    strategy_ids=ids,
                    rule_versions=versions,
                    flags=flags + ("MERGED",),
                    merged=tuple(s.evaluation for s in group if s is not primary),
                )
            )
    return sorted(out, key=lambda s: (s.evaluation.candle_ts, s.strategy_ids))

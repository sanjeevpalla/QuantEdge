"""Build 5-minute candles from index ticks (spec §8.2).

- Bars are aligned to 09:15 IST and keyed by bar start (UTC).
- A bar is final only once `end + grace` has passed on the wall clock.
- Ticks for a bar that is already final are counted as late and do not change it.
- Session bars that passed with no ticks are reported as missing.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from app.context.bars import Bar, floor_to_bar, in_session, session_bounds, session_date


@dataclass
class _Working:
    start: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    ticks: int = 1


@dataclass
class FinalBar:
    symbol: str
    bar: Bar
    ticks: int


@dataclass
class FlushResult:
    final: list[FinalBar] = field(default_factory=list)
    missing: list[tuple[str, datetime]] = field(default_factory=list)


class CandleBuilder:
    def __init__(self, minutes: int = 5, grace_seconds: int = 5):
        self.minutes = minutes
        self.grace = timedelta(seconds=grace_seconds)
        self._open: dict[str, dict[datetime, _Working]] = {}
        self._last_final: dict[str, datetime] = {}
        self.late_ticks: dict[str, int] = {}

    def on_tick(self, symbol: str, price: Decimal, exch_ts: datetime) -> bool:
        """Apply one tick. Returns False if it was ignored (outside session or late)."""
        if not in_session(exch_ts):
            return False
        start = floor_to_bar(exch_ts, self.minutes)
        last = self._last_final.get(symbol)
        if last is not None and start <= last:
            self.late_ticks[symbol] = self.late_ticks.get(symbol, 0) + 1
            return False
        bars = self._open.setdefault(symbol, {})
        w = bars.get(start)
        if w is None:
            bars[start] = _Working(start, price, price, price, price)
        else:
            w.high, w.low, w.close = max(w.high, price), min(w.low, price), price
            w.ticks += 1
        return True

    def flush(self, now: datetime) -> FlushResult:
        """Finalize every bar whose end + grace has passed; report session bars that never got a tick."""
        out = FlushResult()
        step = timedelta(minutes=self.minutes)
        for symbol, bars in self._open.items():
            for start in sorted(bars):
                if start + step + self.grace > now:
                    break
                w = bars.pop(start)
                out.missing += [(symbol, t) for t in self._gap(symbol, start)]
                out.final.append(FinalBar(symbol, Bar(w.start, w.open, w.high, w.low, w.close), w.ticks))
                self._last_final[symbol] = start
        return out

    def missing_until(self, symbol: str, now: datetime) -> list[datetime]:
        """Session bars after the last final bar that have fully passed with no tick (feed silent)."""
        last = self._last_final.get(symbol)
        if last is None:
            return []
        step = timedelta(minutes=self.minutes)
        out, t = [], last + step
        _, close = session_bounds(session_date(last))
        while t + step + self.grace <= now and t < close and t not in self._open.get(symbol, {}):
            out.append(t)
            t += step
        return out

    def mark_reported_missing(self, symbol: str, upto: datetime) -> None:
        self._last_final[symbol] = max(self._last_final.get(symbol, upto), upto)

    def _gap(self, symbol: str, start: datetime) -> list[datetime]:
        last = self._last_final.get(symbol)
        if last is None or session_date(last) != session_date(start):
            return []
        step = timedelta(minutes=self.minutes)
        out, t = [], last + step
        while t < start:
            out.append(t)
            t += step
        return out

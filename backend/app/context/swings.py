"""Fractal swing highs/lows (rulebook §2.5): a high with `n` lower highs on each side (lows mirrored).

The last `n` bars can never be confirmed swings, so there is no look-ahead.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


class _HL(Protocol):
    high: Decimal
    low: Decimal


@dataclass(frozen=True)
class Swing:
    index: int
    kind: str  # HIGH | LOW
    price: Decimal


def fractal_swings(bars: list[_HL], n: int) -> list[Swing]:
    out: list[Swing] = []
    for i in range(n, len(bars) - n):
        left, right = bars[i - n:i], bars[i + 1:i + 1 + n]
        if all(b.high < bars[i].high for b in left + right):
            out.append(Swing(i, "HIGH", bars[i].high))
        if all(b.low > bars[i].low for b in left + right):
            out.append(Swing(i, "LOW", bars[i].low))
    return out

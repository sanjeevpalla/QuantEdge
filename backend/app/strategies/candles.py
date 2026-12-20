"""Candle classification and confirmation patterns (rulebook §2.7). Pure functions over `Bar`."""

from dataclasses import dataclass
from decimal import Decimal

from app.context.bars import Bar
from app.strategies.config import CandleParams

THIRD = Decimal(1) / 3


def rng(b: Bar) -> Decimal:
    return b.high - b.low


def body(b: Bar) -> Decimal:
    return abs(b.close - b.open)


def bullish(b: Bar) -> bool:
    return b.close > b.open


def bearish(b: Bar) -> bool:
    return b.close < b.open


def doji(b: Bar, p: CandleParams) -> bool:
    r = rng(b)
    return r == 0 or body(b) <= r * p.doji_max_body_ratio


def strong(b: Bar, p: CandleParams) -> bool:
    r = rng(b)
    return r > 0 and body(b) >= r * p.strong_min_body_ratio


def marubozu(b: Bar, p: CandleParams) -> bool:
    r = rng(b)
    return r > 0 and body(b) >= r * p.marubozu_min_body_ratio


def bullish_pin(b: Bar, p: CandleParams) -> bool:
    """Long lower wick: wick >= 2x body and >= 60% of range, body in the top third."""
    r = rng(b)
    if r <= 0:
        return False
    wick = b.body_low - b.low
    return (
        wick >= body(b) * p.pin_min_wick_to_body
        and wick >= r * p.pin_min_wick_ratio
        and b.body_low >= b.low + r * 2 * THIRD
    )


def bearish_pin(b: Bar, p: CandleParams) -> bool:
    r = rng(b)
    if r <= 0:
        return False
    wick = b.high - b.body_high
    return (
        wick >= body(b) * p.pin_min_wick_to_body
        and wick >= r * p.pin_min_wick_ratio
        and b.body_high <= b.low + r * THIRD
    )


def preferred_shape(b: Bar, p: CandleParams, long: bool) -> bool:
    if long:
        return bullish_pin(b, p) or (bullish(b) and strong(b, p))
    return bearish_pin(b, p) or (bearish(b) and strong(b, p))


@dataclass(frozen=True)
class Pattern:
    kind: str  # PIN | STRONG | DOJI_CONFIRM
    high: Decimal  # extreme of all candles in the pattern
    low: Decimal


def confirmation(candles: list[Bar], i: int, long: bool, p: CandleParams) -> Pattern | None:
    """Shared confirmation pattern ending at candle i (rulebook §2.7): a pin bar, a strong/marubozu candle, or a
    doji followed by a candle in the trade direction. Candle i is the confirmation (entry) candle."""
    b = candles[i]
    if long:
        if bullish_pin(b, p):
            return Pattern("PIN", b.high, b.low)
        if bullish(b) and strong(b, p):
            return Pattern("STRONG", b.high, b.low)
        if i > 0 and doji(candles[i - 1], p) and bullish(b):
            prev = candles[i - 1]
            return Pattern("DOJI_CONFIRM", max(b.high, prev.high), min(b.low, prev.low))
        return None
    if bearish_pin(b, p):
        return Pattern("PIN", b.high, b.low)
    if bearish(b) and strong(b, p):
        return Pattern("STRONG", b.high, b.low)
    if i > 0 and doji(candles[i - 1], p) and bearish(b):
        prev = candles[i - 1]
        return Pattern("DOJI_CONFIRM", max(b.high, prev.high), min(b.low, prev.low))
    return None


def first_candle_size(b: Bar, median: Decimal | None, p: CandleParams) -> str:
    """BIG | AVERAGE | SMALL | UNKNOWN relative to the median first-candle range of recent sessions."""
    if median is None or median <= 0:
        return "UNKNOWN"
    r = rng(b)
    if r >= median * p.big_first_candle_multiple:
        return "BIG"
    if r >= median * p.average_first_candle_multiple:
        return "AVERAGE"
    return "SMALL"

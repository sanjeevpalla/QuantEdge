"""Cross-index direction state and opposing-level checks (rulebook §2.10, spec §9.2)."""

from dataclasses import dataclass
from decimal import Decimal


def direction_state(price: Decimal, session_open: Decimal, cpr_top: Decimal, cpr_bottom: Decimal) -> str:
    """Bullish above CPR top and session open; bearish below CPR bottom and session open; otherwise neutral."""
    if price > cpr_top and price > session_open:
        return "BULLISH"
    if price < cpr_bottom and price < session_open:
        return "BEARISH"
    return "NEUTRAL"


@dataclass(frozen=True)
class Level:
    name: str
    price: Decimal


def near(price: Decimal, level: Decimal, tolerance_pct: Decimal) -> bool:
    return abs(price - level) <= price * tolerance_pct / 100


def opposing_levels(price: Decimal, trade_direction: str, levels: list[Level], tolerance_pct: Decimal) -> list[Level]:
    """Levels within tolerance that oppose a trade: at/above price for longs, at/below for shorts."""
    if trade_direction == "LONG":
        return [lv for lv in levels if lv.price >= price and near(price, lv.price, tolerance_pct)]
    return [lv for lv in levels if lv.price <= price and near(price, lv.price, tolerance_pct)]


def cross_index_block(other_state: str, other_price: Decimal, other_cpr_top: Decimal, other_cpr_bottom: Decimal,
                      other_levels: list[Level], trade_direction: str, tolerance_pct: Decimal) -> str | None:
    """BLOCK_ON_OPPOSING_MAJOR_LEVEL: return a reason when the other index blocks the trade, else None."""
    opposite = "BEARISH" if trade_direction == "LONG" else "BULLISH"
    if other_state == opposite:
        return "OTHER_INDEX_OPPOSITE_DIRECTION"
    if other_cpr_bottom <= other_price <= other_cpr_top:
        return "OTHER_INDEX_INSIDE_CPR"
    hits = opposing_levels(other_price, trade_direction, other_levels, tolerance_pct)
    if hits:
        return "OTHER_INDEX_AT_" + hits[0].name.upper()
    return None

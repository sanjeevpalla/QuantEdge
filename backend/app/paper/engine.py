"""Paper engine, pure part (spec §13): fills from live quotes, exit rules, mark to market and P&L.

Exit model (the same trigger as the backtest, spec §12.5, on live quotes instead of bars):
- Long option: when the bid is at or below the stop premium the position is sold at that bid less the exit
  slippage (not at the stop level, spec §13); when the bid reaches the target premium it is sold the same way.
- Credit spread: no stop or target; closed at square-off.
- Square-off: every open position is closed at the configured time at bid (sell legs) / ask (buy legs).
- A quote older than `max_exit_quote_age_seconds`, or with a missing bid or ask, never triggers an exit. After
  square-off, if no fresh quote arrives within `last_quote_close_after_minutes`, the position is closed on the
  last quote it was marked with, and flagged `LAST_QUOTE_CLOSE`.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.options.charges import Charges, order_charges
from app.options.setups import tick_down, tick_up

STOP = "STOP"
TARGET = "TARGET"
SQUARE_OFF = "SQUARE_OFF"
EMERGENCY_STOP = "EMERGENCY_STOP"
MANUAL_CLOSE = "MANUAL_CLOSE"
RECOVERY_CLOSE = "RECOVERY_CLOSE"  # a position left open from an earlier day (service down at square-off)
LAST_QUOTE_CLOSE = "LAST_QUOTE_CLOSE"
PAISE = Decimal("0.01")


@dataclass(frozen=True)
class Quote:
    bid: Decimal | None
    ask: Decimal | None
    ts: datetime

    def fresh(self, now: datetime, max_age_s: int) -> bool:
        return self.bid is not None and self.ask is not None and (now - self.ts).total_seconds() <= max_age_s

    def as_dict(self) -> dict:
        return {"bid": None if self.bid is None else str(self.bid), "ask": None if self.ask is None else str(self.ask),
                "quote_ts": self.ts.isoformat()}

    @classmethod
    def from_dict(cls, d: dict) -> "Quote":
        return cls(None if d.get("bid") is None else Decimal(d["bid"]),
                   None if d.get("ask") is None else Decimal(d["ask"]), datetime.fromisoformat(d["quote_ts"]))


@dataclass(frozen=True)
class LegState:
    contract_key: str
    symbol: str
    side: str  # entry side: BUY | SELL
    tick: Decimal
    entry: Decimal


@dataclass(frozen=True)
class PositionState:
    mode: str  # BUY_OPTIONS | DEFINED_RISK_SELLING
    quantity: int
    legs: tuple[LegState, ...]
    stop: Decimal | None
    target: Decimal | None


@dataclass(frozen=True)
class ExitFill:
    contract_key: str
    side: str  # the closing side
    price: Decimal
    quote: Quote


@dataclass(frozen=True)
class ExitPlan:
    reason: str
    fills: tuple[ExitFill, ...]
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExitParams:
    square_off: datetime
    slippage_ticks: int = 1
    max_quote_age_s: int = 15
    last_quote_after: timedelta = timedelta(minutes=10)


def close_side(entry_side: str) -> str:
    return "SELL" if entry_side == "BUY" else "BUY"


def exit_price(leg: LegState, q: Quote, slippage_ticks: int) -> Decimal:
    """Selling takes the bid less slippage; buying back pays the ask plus slippage. Never below one tick."""
    if leg.side == "BUY":
        px = max(tick_down(q.bid - slippage_ticks * leg.tick, leg.tick), leg.tick)
    else:
        px = tick_up(q.ask + slippage_ticks * leg.tick, leg.tick)
    return px.quantize(PAISE)


def _fills(pos: PositionState, quotes: dict[str, Quote], p: ExitParams) -> tuple[ExitFill, ...]:
    return tuple(ExitFill(leg.contract_key, close_side(leg.side), exit_price(leg, quotes[leg.contract_key],
                                                                             p.slippage_ticks),
                          quotes[leg.contract_key]) for leg in pos.legs)


def check_exit(pos: PositionState, quotes: dict[str, Quote], now: datetime, p: ExitParams,
               last_quotes: dict[str, Quote] | None = None) -> ExitPlan | None:
    """The exit to take now, or None. Quotes are the freshest per contract key."""
    fresh = {k: q for k, q in quotes.items() if q.fresh(now, p.max_quote_age_s)}
    all_fresh = all(leg.contract_key in fresh for leg in pos.legs)
    if now >= p.square_off:
        if all_fresh:
            return ExitPlan(SQUARE_OFF, _fills(pos, fresh, p))
        last = last_quotes or {}
        usable = {k: q for k, q in {**last, **fresh}.items() if q.bid is not None and q.ask is not None}
        if now >= p.square_off + p.last_quote_after and all(leg.contract_key in usable for leg in pos.legs):
            return ExitPlan(SQUARE_OFF, _fills(pos, usable, p), (LAST_QUOTE_CLOSE,))
        return None
    if pos.mode != "BUY_OPTIONS" or not all_fresh:
        return None
    leg = pos.legs[0]
    bid = fresh[leg.contract_key].bid
    if pos.stop is not None and bid <= pos.stop:
        return ExitPlan(STOP, _fills(pos, fresh, p))
    if pos.target is not None and bid >= pos.target:
        return ExitPlan(TARGET, _fills(pos, fresh, p))
    return None


def forced_exit(pos: PositionState, quotes: dict[str, Quote], reason: str, p: ExitParams) -> ExitPlan | None:
    """Close now for a manual or emergency stop, on the given quotes (fresh or last). None if a leg has none."""
    if not all(leg.contract_key in quotes and quotes[leg.contract_key].bid is not None
               and quotes[leg.contract_key].ask is not None for leg in pos.legs):
        return None
    return ExitPlan(reason, _fills(pos, quotes, p))


def mark_to_market(pos: PositionState, quotes: dict[str, Quote]) -> Decimal | None:
    """Gross P&L if closed now at bid (long legs) / ask (short legs), no slippage. None without full quotes."""
    total = Decimal(0)
    for leg in pos.legs:
        q = quotes.get(leg.contract_key)
        if q is None or q.bid is None or q.ask is None:
            return None
        total += (q.bid - leg.entry) if leg.side == "BUY" else (leg.entry - q.ask)
    return total * pos.quantity


@dataclass
class Settlement:
    gross: Decimal
    charges: Charges
    net: Decimal
    by_leg: list[dict] = field(default_factory=list)


def settle(pos: PositionState, exits: tuple[ExitFill, ...], day: date, brokerage: Decimal) -> Settlement:
    """Realised P&L of a closed position with charges for every executed (simulated) order."""
    q = pos.quantity
    buy = sell = gross = Decimal(0)
    by_leg = []
    px = {f.contract_key: f.price for f in exits}
    for leg in pos.legs:
        out = px[leg.contract_key]
        if leg.side == "BUY":
            buy += leg.entry * q
            sell += out * q
            pnl = (out - leg.entry) * q
        else:
            sell += leg.entry * q
            buy += out * q
            pnl = (leg.entry - out) * q
        gross += pnl
        by_leg.append({"contract_key": leg.contract_key, "entry": str(leg.entry), "exit": str(out), "pnl": str(pnl)})
    ch = order_charges(buy, sell, 2 * len(pos.legs), brokerage, day)
    return Settlement(gross, ch, gross - ch.total, by_leg)

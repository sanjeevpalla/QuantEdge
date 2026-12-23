"""Multi-leg option strategies, the rules both engines share (spec §10.7): expiry and strike choice, momentum
triggers, leg and overall exits, and the margin model. Pure: no database, no clock, no broker.

Paper trading (`app.paper.legs`) applies them to live quotes, the backtest (`app.backtest.legs`) to stored 5-minute
option candles. Paper only: nothing here places an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.strategies.option_legs import Leg, LegExit, Momentum, OptionLegs, OverallExit, StrikeCriteria

D0 = Decimal(0)
HUNDRED = Decimal(100)
# Margin of an unhedged sold option: this share of the index value x quantity. An approximation of exchange
# SPAN + exposure margin (no margin data is fetched); recorded in every run's assumptions (spec §10.7).
NAKED_MARGIN_PCT = Decimal(15)

# reason codes
NO_EXPIRY = "NO_EXPIRY"
NO_OPTION_DATA = "NO_OPTION_DATA"
NO_STRIKE = "NO_STRIKE"
NO_ELIGIBLE_CONTRACT = "NO_ELIGIBLE_CONTRACT"
SELECTION_DATA_INCOMPLETE = "SELECTION_DATA_INCOMPLETE"
NO_SPOT = "NO_SPOT"
LEG_NOT_SELECTED = "LEG_NOT_SELECTED"  # another leg of the strategy had no contract
ENTRY_NOT_TRIGGERED = "ENTRY_NOT_TRIGGERED"
NO_QUOTE_AT_ENTRY = "NO_QUOTE_AT_ENTRY"
TRADE_LIMIT_REACHED = "TRADE_LIMIT_REACHED"
CAPITAL_EXCEEDED = "CAPITAL_EXCEEDED"
CANCELLED_AFTER_STOP = "CANCELLED_AFTER_STOP"
CANCELLED_BY_OVERALL_EXIT = "CANCELLED_BY_OVERALL_EXIT"
# exit reasons
TARGET, STOP = "TARGET", "STOP"
OVERALL_TARGET, OVERALL_STOP = "OVERALL_TARGET", "OVERALL_STOP"
TIME_EXIT = "TIME_EXIT"


def _floor(x: Decimal, tick: Decimal) -> Decimal:
    return (x / tick).to_integral_value(rounding=ROUND_FLOOR) * tick


def _ceil(x: Decimal, tick: Decimal) -> Decimal:
    return (x / tick).to_integral_value(rounding=ROUND_CEILING) * tick


# ---- expiry ------------------------------------------------------------------------------------------------------
def monthly_set(expiries: list[date], flagged: set[date] | frozenset[date] = frozenset()) -> set[date]:
    """Month-end expiries: those flagged monthly (a futures contract shares the expiry), else the last listed
    expiry of each calendar month."""
    if flagged:
        return {e for e in expiries if e in flagged}
    last: dict[tuple[int, int], date] = {}
    for e in sorted(expiries):
        last[(e.year, e.month)] = e
    return set(last.values())


def resolve_expiry(kind: str, listed: list[date], day: date, overnight: bool,
                   flagged_monthly: set[date] | frozenset[date] = frozenset()) -> date | None:
    """The leg's expiry on `day` from the expiries listed then. An overnight strategy (BTST/STBT) skips the contract
    expiring that day. WEEKLY = the nearest, NEXT_WEEKLY = the one after; MONTHLY = the nearest month-end expiry,
    NEXT_MONTHLY = the one after. An index with monthly contracts only resolves weekly to its monthly."""
    exps = sorted(e for e in listed if e > day or (e == day and not overnight))
    if not exps:
        return None
    if kind in ("WEEKLY", "NEXT_WEEKLY"):
        i = 0 if kind == "WEEKLY" else 1
        return exps[i] if len(exps) > i else None
    monthly = sorted(monthly_set(sorted(listed), flagged_monthly) & set(exps))
    i = 0 if kind == "MONTHLY" else 1
    return monthly[i] if len(monthly) > i else None


# ---- strike ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Priced:
    """A contract's premium at the entry time (paper: last traded price; backtest: close of its latest candle at
    or before the entry time)."""

    strike: Decimal
    option_type: str
    premium: Decimal
    volume: int = 0
    oi: int | None = None


@dataclass(frozen=True)
class Pick:
    strike: Decimal | None
    reason: str | None  # None when a strike was picked
    premium: Decimal | None = None  # the picked contract's premium when known
    candidates: int = 0


def atm(strikes: list[Decimal], spot: Decimal) -> Decimal | None:
    s = sorted(strikes)
    return min(s, key=lambda k: (abs(k - spot), k)) if s else None


def strike_by_type(strikes: list[Decimal], spot: Decimal, option_type: str, strike_type: str) -> Decimal | None:
    """ATM is the listed strike nearest the index (a tie goes to the lower); ITMn / OTMn are n listed strikes away
    (a call is in the money below ATM, a put above). None when the chain does not reach that far."""
    s = sorted(set(strikes))
    a = atm(s, spot)
    if a is None:
        return None
    n = 0 if strike_type == "ATM" else int(strike_type[3:])
    up = (strike_type.startswith("OTM")) == (option_type == "CE")  # OTM call or ITM put: higher strikes
    i = s.index(a) + (n if up else -n)
    return s[i] if 0 <= i < len(s) else None


def pick_strike(crit: StrikeCriteria, option_type: str, strikes: list[Decimal], spot: Decimal | None,
                priced: list[Priced]) -> Pick:
    """The leg's strike. `strikes` are the listed strikes of the expiry for this option type; `priced` the contracts
    with a premium at the entry time. A premium criterion that the stored contracts may not settle (the chain ends
    while the premium still qualifies further out) picks nothing: never a guess."""
    if crit.mode == "STRIKE_TYPE":
        if spot is None:
            return Pick(None, NO_SPOT)
        k = strike_by_type(strikes, spot, option_type, crit.strike_type)
        if k is None:
            return Pick(None, NO_STRIKE)
        p = next((q.premium for q in priced if q.option_type == option_type and q.strike == k), None)
        return Pick(k, None, p, 1)
    qs = sorted((q for q in priced if q.option_type == option_type), key=lambda q: q.strike)
    if not qs:
        return Pick(None, NO_OPTION_DATA)
    # premiums fall away from the money: a call's toward higher strikes, a put's toward lower
    otm_end = qs[-1] if option_type == "CE" else qs[0]
    itm_end = qs[0] if option_type == "CE" else qs[-1]
    ref = spot if spot is not None else qs[len(qs) // 2].strike

    def rank(q: Priced, target: Decimal | None) -> tuple:
        return (abs(q.premium - target) if target is not None else D0, -q.volume, -(q.oi or 0), abs(q.strike - ref))

    if crit.mode == "PREMIUM_RANGE":
        mid = (crit.premium_low + crit.premium_high) / 2
        if otm_end.premium > mid or itm_end.premium < mid:
            if not any(crit.premium_low <= q.premium <= crit.premium_high for q in qs):
                return Pick(None, SELECTION_DATA_INCOMPLETE, candidates=len(qs))
            if otm_end.premium > crit.premium_high or itm_end.premium < crit.premium_low:
                return Pick(None, SELECTION_DATA_INCOMPLETE, candidates=len(qs))
        ok = [q for q in qs if crit.premium_low <= q.premium <= crit.premium_high]
        if not ok:
            return Pick(None, NO_ELIGIBLE_CONTRACT, candidates=len(qs))
        best = min(ok, key=lambda q: rank(q, mid))
    elif crit.mode == "PREMIUM_GTE":
        if otm_end.premium >= crit.premium:
            return Pick(None, SELECTION_DATA_INCOMPLETE, candidates=len(qs))  # a contract further out may still be
        ok = [q for q in qs if q.premium >= crit.premium]
        if not ok:
            return Pick(None, NO_ELIGIBLE_CONTRACT, candidates=len(qs))
        best = min(ok, key=lambda q: (q.premium,) + rank(q, None))
    else:  # PREMIUM_LTE
        if itm_end.premium <= crit.premium:
            return Pick(None, SELECTION_DATA_INCOMPLETE, candidates=len(qs))
        ok = [q for q in qs if q.premium <= crit.premium]
        if not ok:
            return Pick(None, NO_ELIGIBLE_CONTRACT, candidates=len(qs))
        best = min(ok, key=lambda q: (-q.premium,) + rank(q, None))
    return Pick(best.strike, None, best.premium, len(qs))


# ---- momentum and exits ------------------------------------------------------------------------------------------
def momentum_level(m: Momentum, base: Decimal) -> Decimal:
    v = m.value
    if m.move == "POINTS_UP":
        return base + v
    if m.move == "POINTS_DOWN":
        return base - v
    if m.move == "PCT_UP":
        return base * (1 + v / HUNDRED)
    return base * (1 - v / HUNDRED)


def momentum_hit(m: Momentum, level: Decimal, price: Decimal) -> bool:
    return price >= level if m.move.endswith("UP") else price <= level


def exit_levels(leg: Leg, entry: Decimal, tick: Decimal) -> tuple[Decimal | None, Decimal | None]:
    """(target, stop) premiums of an entered leg, rounded to the tick against the strategy. A buy leg's target is
    above the entry and its stop below; a sell leg the other way round. A level at or below zero is never reached:
    None."""

    def move(e: LegExit) -> Decimal:
        return e.value if e.unit == "POINTS" else entry * e.value / HUNDRED

    target = stop = None
    if leg.position == "BUY":
        if leg.target:
            target = _ceil(entry + move(leg.target), tick)
        if leg.stop_loss:
            stop = _floor(entry - move(leg.stop_loss), tick)
    else:
        if leg.target:
            target = _floor(entry - move(leg.target), tick)
        if leg.stop_loss:
            stop = _ceil(entry + move(leg.stop_loss), tick)
    return (target if target is not None and target > 0 else None, stop if stop is not None and stop > 0 else None)


def leg_exit_hit(position: str, target: Decimal | None, stop: Decimal | None, price: Decimal) -> str | None:
    """The exit a closing price reaches (a buy leg is closed at the bid, a sell leg bought back at the ask). The
    stop is checked first."""
    if position == "BUY":
        if stop is not None and price <= stop:
            return STOP
        if target is not None and price >= target:
            return TARGET
    else:
        if stop is not None and price >= stop:
            return STOP
        if target is not None and price <= target:
            return TARGET
    return None


def leg_pnl(position: str, entry: Decimal, price: Decimal, qty: int) -> Decimal:
    return ((price - entry) if position == "BUY" else (entry - price)) * qty


def overall_limit(e: OverallExit, total_premium: Decimal) -> Decimal:
    return e.value if e.mode == "MAX_AMOUNT" else total_premium * e.value / HUNDRED


def overall_hit(d: OptionLegs, pnl: Decimal, total_premium: Decimal) -> str | None:
    """OVERALL_STOP / OVERALL_TARGET on the combined gross P&L of the entered legs (closed and open). The stop is
    checked first."""
    if d.overall_stop_loss and pnl <= -overall_limit(d.overall_stop_loss, total_premium):
        return OVERALL_STOP
    if d.overall_target and pnl >= overall_limit(d.overall_target, total_premium):
        return OVERALL_TARGET
    return None


# ---- capital: premium and margin ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class LegBook:
    """What one leg ties up: its premium (a buy) or its margin (a sell), and the risk the account books for it."""

    capital: Decimal
    risk: Decimal


@dataclass(frozen=True)
class Sized:
    index: int  # leg number from 0
    position: str
    option_type: str
    expiry: date
    strike: Decimal
    qty: int
    entry: Decimal
    stop: Decimal | None


def book(legs: list[Sized], spot: Decimal) -> dict[int, LegBook]:
    """Capital and risk per leg. A buy leg ties up its premium. A sell leg is hedged when a bought leg of the same
    type, expiry and at least its quantity sits further out of the money (each bought leg hedges one sold leg):
    its margin is then the strike width x quantity (the spread's most it can lose); otherwise NAKED_MARGIN_PCT of
    the index value x quantity. Risk is the distance to the leg's stop x quantity, or without a stop the premium
    (buy) or the margin (sell)."""
    used: set[int] = set()
    out: dict[int, LegBook] = {}
    for x in legs:
        if x.position == "BUY":
            cap = x.entry * x.qty
            out[x.index] = LegBook(cap, (x.entry - x.stop) * x.qty if x.stop is not None else cap)
    for x in sorted((x for x in legs if x.position == "SELL"), key=lambda x: x.index):
        hedge = [b for b in legs if b.position == "BUY" and b.index not in used and b.option_type == x.option_type
                 and b.expiry == x.expiry and b.qty >= x.qty
                 and (b.strike > x.strike if x.option_type == "CE" else b.strike < x.strike)]
        if hedge:
            h = min(hedge, key=lambda b: abs(b.strike - x.strike))
            used.add(h.index)
            margin = abs(h.strike - x.strike) * x.qty
        else:
            margin = spot * x.qty * NAKED_MARGIN_PCT / HUNDRED
        out[x.index] = LegBook(margin, (x.stop - x.entry) * x.qty if x.stop is not None else margin)
    return out


def due(d: OptionLegs, trading_date: date, today: date) -> datetime | None:
    """When the strategy's legs must be closed, seen from `today` (a live session): intraday at the exit time on its
    own day; BTST/STBT at the exit time of the first live session after its day (None on its own day)."""
    from app.core.clock import IST

    if d.overnight:
        return None if today <= trading_date else datetime.combine(today, d.exit_time, tzinfo=IST)
    return datetime.combine(trading_date, d.exit_time, tzinfo=IST)


def assumptions_text() -> list[str]:
    return [
        "Multi-leg option strategies (spec §10.7): each leg's expiry comes from the expiries listed on the day "
        "(BTST/STBT skip a contract expiring that day); its strike by strike type from the listed strikes and the "
        "index at the entry time, or by premium from the contracts with a price then. A premium criterion that the "
        "stored contracts cannot settle picks nothing (SELECTION_DATA_INCOMPLETE).",
        "If a leg has no contract, no leg of the strategy is traded that day (LEG_NOT_SELECTED), unless every leg "
        "has its own simple momentum: such legs trade independently.",
        f"Margin of a sold leg: the strike width x quantity when a bought leg of the same type and expiry further "
        f"out of the money hedges it, otherwise {NAKED_MARGIN_PCT}% of the index value x quantity (an approximation "
        "of exchange margin; no margin data is used). Bought legs tie up their premium. The account's capital must "
        "cover both.",
        "Entering legs together counts as one trade against the account's daily limit; a leg entering on its own "
        "momentum counts as one.",
    ]

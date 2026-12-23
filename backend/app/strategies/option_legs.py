"""Multi-leg option strategies (strategy builder kind `option_legs`, spec §10.7, owner request 2026-12-23).

A generic options strategy: one index, a strategy type (INTRADAY, BTST or STBT), an entry and an exit time, and up
to 10 legs. Each leg buys or sells a number of lots of a call or put of a chosen expiry, picked by strike type or by
premium, with its own optional target, stop loss and simple momentum. Strategy settings add an overall stop loss,
an overall target and an overall momentum on the legs combined. Every strategy carries its own settings (owner
decision 2026-12-23): sell legs may be unhedged.

This module is the definition, its validation and its plain-language summary. The rules both engines share are in
`app.options.legs`; paper trading runs in `app.paper.legs`, the backtest in `app.backtest.legs`.
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_LEGS = 10
SESSION_OPEN, SESSION_CLOSE = time(9, 15), time(15, 30)
STRIKE_TYPES = ("ATM", *(f"ITM{i}" for i in range(1, 11)), *(f"OTM{i}" for i in range(1, 11)))
StrikeType = Literal[
    "ATM", "ITM1", "ITM2", "ITM3", "ITM4", "ITM5", "ITM6", "ITM7", "ITM8", "ITM9", "ITM10",
    "OTM1", "OTM2", "OTM3", "OTM4", "OTM5", "OTM6", "OTM7", "OTM8", "OTM9", "OTM10",
]
EXPIRY_TEXT = {"WEEKLY": "weekly", "NEXT_WEEKLY": "next weekly", "MONTHLY": "monthly", "NEXT_MONTHLY": "next monthly"}
MOVE_TEXT = {"POINTS_UP": "rises {v} points", "POINTS_DOWN": "falls {v} points",
             "PCT_UP": "rises {v}%", "PCT_DOWN": "falls {v}%"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _n(x: Decimal) -> str:
    return format(x.normalize(), "f")


class StrikeCriteria(_Strict):
    """How a leg's contract is chosen at the entry time, from the expiry's option chain.

    STRIKE_TYPE: ATM is the strike nearest the index; ITMn / OTMn are n strikes in or out of the money (a call's
    in-the-money strikes are below ATM, a put's above). PREMIUM_RANGE: the contract whose last traded premium is
    inside [premium_low, premium_high], nearest the middle of the range. PREMIUM_GTE: the lowest premium that is at
    least `premium`. PREMIUM_LTE: the highest premium that is at most `premium`. Ties: higher volume, then higher
    open interest, then the strike nearer ATM. No contract that qualifies means the leg is not traded."""

    mode: Literal["STRIKE_TYPE", "PREMIUM_RANGE", "PREMIUM_GTE", "PREMIUM_LTE"] = "STRIKE_TYPE"
    strike_type: StrikeType | None = "ATM"
    premium_low: Decimal | None = Field(None, gt=0)
    premium_high: Decimal | None = Field(None, gt=0)
    premium: Decimal | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _complete(self) -> StrikeCriteria:
        m = self.mode
        if m == "STRIKE_TYPE":
            if self.strike_type is None:
                raise ValueError("strike type is required")
            self.premium_low = self.premium_high = self.premium = None
        elif m == "PREMIUM_RANGE":
            if self.premium_low is None or self.premium_high is None:
                raise ValueError("a premium range needs a lower and an upper premium")
            if self.premium_low >= self.premium_high:
                raise ValueError("the lower premium must be below the upper premium")
            self.strike_type = self.premium = None
        else:
            if self.premium is None:
                raise ValueError("a premium is required")
            self.strike_type = self.premium_low = self.premium_high = None
        return self

    def text(self) -> str:
        if self.mode == "STRIKE_TYPE":
            return f"{self.strike_type} strike"
        if self.mode == "PREMIUM_RANGE":
            return f"premium ₹{_n(self.premium_low)}-₹{_n(self.premium_high)} (nearest the middle)"
        if self.mode == "PREMIUM_GTE":
            return f"lowest premium ≥ ₹{_n(self.premium)}"
        return f"highest premium ≤ ₹{_n(self.premium)}"


class LegExit(_Strict):
    """A leg's target or stop loss, from its entry fill: POINTS of premium or PCT of the entry premium. For a buy
    leg the target is above the entry and the stop below; for a sell leg the other way round."""

    unit: Literal["POINTS", "PCT"]
    value: Decimal = Field(gt=0, le=100_000)

    @model_validator(mode="after")
    def _range(self) -> LegExit:
        if self.unit == "PCT" and self.value > 1000:
            raise ValueError("a percentage must be at most 1000%")
        return self

    def text(self) -> str:
        return f"{_n(self.value)} points" if self.unit == "POINTS" else f"{_n(self.value)}%"


class Momentum(_Strict):
    """Wait, after the entry time, until the premium moves by `value` (points, or % of the premium at the entry
    time) in the given direction before entering. Not triggered by the end of the entry day (INTRADAY: the exit
    time) means not traded."""

    move: Literal["POINTS_UP", "POINTS_DOWN", "PCT_UP", "PCT_DOWN"]
    value: Decimal = Field(gt=0, le=100_000)

    @model_validator(mode="after")
    def _range(self) -> Momentum:
        if self.move.startswith("PCT") and self.value > 1000:
            raise ValueError("a percentage must be at most 1000%")
        if self.move == "PCT_DOWN" and self.value >= 100:
            raise ValueError("a premium cannot fall 100% or more")
        return self

    def text(self) -> str:
        return MOVE_TEXT[self.move].format(v=_n(self.value))


class Leg(_Strict):
    lots: int = Field(1, ge=1, le=50)
    position: Literal["BUY", "SELL"] = "BUY"
    option_type: Literal["CE", "PE"] = "CE"
    expiry: Literal["WEEKLY", "NEXT_WEEKLY", "MONTHLY", "NEXT_MONTHLY"] = "WEEKLY"
    strike: StrikeCriteria = StrikeCriteria()
    target: LegExit | None = None  # None: off
    stop_loss: LegExit | None = None
    momentum: Momentum | None = None

    @model_validator(mode="after")
    def _check(self) -> Leg:
        if self.position == "BUY" and self.stop_loss and self.stop_loss.unit == "PCT" and self.stop_loss.value >= 100:
            raise ValueError("a buy leg's stop loss must be below 100% (a premium cannot fall below zero)")
        if self.position == "SELL" and self.target and self.target.unit == "PCT" and self.target.value >= 100:
            raise ValueError("a sell leg's target must be below 100% (a premium cannot fall below zero)")
        return self

    def text(self, i: int) -> str:
        side = "Buy" if self.position == "BUY" else "Sell"
        kind = "call" if self.option_type == "CE" else "put"
        parts = [f"Leg {i}: {side} {self.lots} lot{'s' if self.lots > 1 else ''} {EXPIRY_TEXT[self.expiry]} "
                 f"{kind}, {self.strike.text()}"]
        if self.momentum:
            parts.append(f"enter when its premium {self.momentum.text()}")
        if self.target:
            parts.append(f"target {self.target.text()}")
        if self.stop_loss:
            parts.append(f"stop loss {self.stop_loss.text()}")
        return "; ".join(parts)


class OverallExit(_Strict):
    """Overall stop loss / target on the legs' combined P&L: MAX_AMOUNT rupees, or PREMIUM_PCT of the total entry
    premium (sum over legs of entry premium x quantity)."""

    mode: Literal["MAX_AMOUNT", "PREMIUM_PCT"]
    value: Decimal = Field(gt=0, le=100_000_000)

    @model_validator(mode="after")
    def _range(self) -> OverallExit:
        if self.mode == "PREMIUM_PCT" and self.value > 1000:
            raise ValueError("a percentage must be at most 1000%")
        return self

    def text(self) -> str:
        return f"₹{self.value:,.0f}" if self.mode == "MAX_AMOUNT" else f"{_n(self.value)}% of the total premium"


class OptionLegs(_Strict):
    """A multi-leg options strategy. INTRADAY enters at `entry_time` and exits at `exit_time` the same day. BTST
    (buy today, sell tomorrow) and STBT (sell today, buy tomorrow) enter at `entry_time` and exit at `exit_time` on
    the next trading day; on an expiry day they use the next expiry of the chosen kind, as the position is held
    overnight. Expiries come from the listed calendar: weekly = the nearest listed expiry, next weekly = the one
    after; monthly = the nearest month-end expiry, next monthly = the one after."""

    kind: Literal["option_legs"]
    underlying: Literal["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"] = "NIFTY"
    strategy_type: Literal["INTRADAY", "BTST", "STBT"] = "INTRADAY"
    entry_time: time = time(9, 20)
    exit_time: time = time(15, 15)
    legs: list[Leg] = Field(min_length=1, max_length=MAX_LEGS)
    overall_stop_loss: OverallExit | None = None
    overall_target: OverallExit | None = None
    overall_momentum: Momentum | None = None
    # After a leg's stop loss, legs still waiting for their momentum are cancelled for the day (BTST 9:20: one
    # stop a day cancels the other side).
    stop_cancels_waiting: bool = False

    @model_validator(mode="after")
    def _check(self) -> OptionLegs:
        for name, t in (("entry", self.entry_time), ("exit", self.exit_time)):
            if not SESSION_OPEN <= t <= SESSION_CLOSE or t.second:
                raise ValueError(f"{name} time must be a minute between 09:15 and 15:30")
        if self.strategy_type == "INTRADAY" and self.exit_time <= self.entry_time:
            raise ValueError("an intraday exit time must be after the entry time")
        if self.entry_time >= SESSION_CLOSE:
            raise ValueError("the entry time must be before 15:30")
        if self.overall_momentum and any(leg.momentum for leg in self.legs):
            raise ValueError("use either overall momentum or each leg's own momentum, not both")
        return self

    @property
    def direction(self) -> str:
        return "BOTH"

    @property
    def overnight(self) -> bool:
        return self.strategy_type != "INTRADAY"


TYPE_TEXT = {"INTRADAY": "Intraday", "BTST": "BTST (buy today, sell tomorrow)",
             "STBT": "STBT (sell today, buy tomorrow)"}


def legs_summary(d: OptionLegs) -> list[str]:
    exit_when = (f"exit at {d.exit_time:%H:%M}" if d.strategy_type == "INTRADAY" else
                 f"exit at {d.exit_time:%H:%M} on the next trading day (on an expiry day, the next expiry is used)")
    out = [f"{TYPE_TEXT[d.strategy_type]} on {d.underlying}: enter at {d.entry_time:%H:%M}, {exit_when}"]
    out += [leg.text(i) for i, leg in enumerate(d.legs, 1)]
    if d.overall_momentum:
        out.append(f"Enter all legs when their combined premium {d.overall_momentum.text()}")
    if d.overall_stop_loss:
        out.append(f"Overall stop loss: exit every leg at a combined loss of {d.overall_stop_loss.text()}")
    if d.overall_target:
        out.append(f"Overall target: exit every leg at a combined profit of {d.overall_target.text()}")
    if d.stop_cancels_waiting:
        out.append("After a stop loss, legs still waiting to enter are cancelled for the day")
    return out


def legs_trade_text(d: OptionLegs) -> str:
    n = len(d.legs)
    sells = sum(1 for leg in d.legs if leg.position == "SELL")
    return f"{n} leg{'s' if n > 1 else ''}" + (f", {sells} sold" if sells else "")

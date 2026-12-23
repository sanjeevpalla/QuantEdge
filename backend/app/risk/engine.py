"""Risk engine (spec §3.1, §11 as changed in v1.8). Pure: inputs are the day's state, the limits and a setup.

The engine is the only component that can authorise a paper position. Since spec v1.8 (owner decision,
2026-12-20) there is no rupee loss cap per trade or per day: every allowed trade is exactly `lots_per_trade`
lots (default 1). The checks that remain are pause, data health, the daily trade count, the strategy flag,
setup validity and that the premium (long) or margin (spread) fits the free capital.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.options.setups import OptionSetup


class RiskState(StrEnum):
    NORMAL = "NORMAL"
    TRADE_LIMIT_REACHED = "TRADE_LIMIT_REACHED"
    DATA_GUARD = "DATA_GUARD"
    MANUAL_PAUSE = "MANUAL_PAUSE"


# reason codes
TRADE_LIMIT = "TRADE_LIMIT_REACHED"
MANUAL_PAUSED = "MANUAL_PAUSE"
FEED_UNHEALTHY = "FEED_UNHEALTHY"
BROKER_SESSION_INVALID = "BROKER_SESSION_INVALID"
INSTRUMENT_MASTER_STALE = "INSTRUMENT_MASTER_STALE"
MARKET_CLOSED = "MARKET_CLOSED"
STRATEGY_NOT_ENABLED = "STRATEGY_NOT_ENABLED"
SETUP_INVALID = "SETUP_INVALID"
CAPITAL_EXCEEDED = "CAPITAL_EXCEEDED"


def _r2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RiskLimits:
    max_trades: int
    lots_per_trade: int = 1


@dataclass(frozen=True)
class Health:
    feed_ok: bool
    broker_ok: bool
    master_ok: bool
    market_open: bool

    def reasons(self) -> list[str]:
        out = []
        if not self.feed_ok:
            out.append(FEED_UNHEALTHY)
        if not self.broker_ok:
            out.append(BROKER_SESSION_INVALID)
        if not self.master_ok:
            out.append(INSTRUMENT_MASTER_STALE)
        if not self.market_open:
            out.append(MARKET_CLOSED)
        return out


@dataclass(frozen=True)
class DayRisk:
    """One strategy account's trading day across both indices (spec v1.11: every strategy has its own account):
    trade count, P&L and capital in use."""

    trading_date: date
    start_capital: Decimal
    opened_trades: int = 0
    realized_pnl: Decimal = Decimal(0)  # gross, closed positions
    unrealized_pnl: Decimal = Decimal(0)  # mark to market of open positions
    charges: Decimal = Decimal(0)  # closed positions
    open_risk: Decimal = Decimal(0)  # loss at the current stops of open positions (information)
    capital_in_use: Decimal = Decimal(0)
    locked: frozenset[str] = field(default_factory=frozenset)  # sticky for the day: TRADE_LIMIT
    manual_pause: bool = False
    account: str = ""  # the strategy whose account this is (empty in pure tests and backtests)

    @property
    def daily_net_pnl(self) -> Decimal:
        return self.realized_pnl + self.unrealized_pnl - self.charges

    def with_locks(self, limits: RiskLimits) -> "DayRisk":
        """Apply the sticky trade-count lock. Only the next session clears it (a new DayRisk)."""
        locked = set(self.locked) - {"DAILY_RISK_LOCKED"}  # retired in spec v1.8
        if self.opened_trades >= limits.max_trades:
            locked.add(RiskState.TRADE_LIMIT_REACHED)
        return replace(self, locked=frozenset(locked))

    def state(self, limits: RiskLimits, health: Health) -> RiskState:
        s = self.with_locks(limits)
        if s.manual_pause:
            return RiskState.MANUAL_PAUSE
        if health.reasons():
            return RiskState.DATA_GUARD
        if RiskState.TRADE_LIMIT_REACHED in s.locked:
            return RiskState.TRADE_LIMIT_REACHED
        return RiskState.NORMAL


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    lots: int
    quantity: int
    risk_inr: Decimal | None  # loss at the initial stop (long) or maximum loss (spread), charges included
    capital_inr: Decimal | None
    charges_inr: Decimal | None
    reasons: tuple[str, ...]
    state: RiskState
    one_lot_risk: Decimal | None

    def as_dict(self) -> dict:
        def s(x):
            return None if x is None else str(_r2(x))

        return {"allowed": self.allowed, "lots": self.lots, "quantity": self.quantity, "risk_inr": s(self.risk_inr),
                "capital_inr": s(self.capital_inr), "charges_inr": s(self.charges_inr),
                "reasons": list(self.reasons), "state": self.state.value, "one_lot_risk": s(self.one_lot_risk)}


def evaluate(setup: OptionSetup, day: DayRisk, limits: RiskLimits, health: Health, available_capital: Decimal,
             strategy_enabled: bool = True) -> RiskDecision:
    """Pre-trade checks (spec §11.1 as changed in v1.8), then a fixed size of `lots_per_trade` lots."""
    day = day.with_locks(limits)
    state = day.state(limits, health)
    reasons: list[str] = []
    if day.manual_pause:
        reasons.append(MANUAL_PAUSED)
    reasons += health.reasons()
    if RiskState.TRADE_LIMIT_REACHED in day.locked:
        reasons.append(TRADE_LIMIT)
    if not strategy_enabled:
        reasons.append(STRATEGY_NOT_ENABLED)
    if not setup.valid:
        reasons.append(SETUP_INVALID)
        reasons += setup.reasons
    lots = limits.lots_per_trade
    one_lot = setup.risk_for(1) if setup.valid else None
    if setup.valid and setup.capital_for(lots) > max(available_capital - day.capital_in_use, Decimal(0)):
        reasons.append(CAPITAL_EXCEEDED)
    allowed = not reasons
    return RiskDecision(
        allowed=allowed,
        lots=lots if allowed else 0,
        quantity=lots * setup.lot_size if allowed else 0,
        risk_inr=setup.risk_for(lots) if allowed else None,
        capital_inr=setup.capital_for(lots) if allowed else None,
        charges_inr=setup.charges_for(lots).total if allowed else None,
        reasons=tuple(dict.fromkeys(reasons)),
        state=state,
        one_lot_risk=one_lot,
    )


def record_close(day: DayRisk, planned_loss: Decimal, realized_pnl: Decimal, charges: Decimal,
                 released_risk: Decimal, released_capital: Decimal) -> tuple[DayRisk, Decimal]:
    """Book a closed position; returns the new state and the stop overrun (realised loss beyond the planned
    loss at the stop; 0 when none)."""
    overrun = max(-realized_pnl - planned_loss, Decimal(0)) if realized_pnl < 0 else Decimal(0)
    new = replace(day, realized_pnl=day.realized_pnl + realized_pnl, charges=day.charges + charges,
                  open_risk=max(day.open_risk - released_risk, Decimal(0)),
                  capital_in_use=max(day.capital_in_use - released_capital, Decimal(0)))
    return new, overrun


def record_open(day: DayRisk, decision: RiskDecision) -> DayRisk:
    """Book an opened position: one trade, its risk at the stop and its capital (spec §3.1: each open counts)."""
    if not decision.allowed:
        raise ValueError("cannot open a position the risk engine rejected")
    return replace(day, opened_trades=day.opened_trades + 1, open_risk=day.open_risk + decision.risk_inr,
                   capital_in_use=day.capital_in_use + decision.capital_inr)

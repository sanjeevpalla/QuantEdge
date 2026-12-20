"""Risk engine (spec §3.1, §11). Pure: inputs are the day's risk state, the limits and a setup.

The engine is the only component that can authorise a paper position. It never rounds risk up: if one lot does
not fit the remaining budget, the setup is rejected.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.options.setups import OptionSetup, max_lots_by


class RiskState(StrEnum):
    NORMAL = "NORMAL"
    TRADE_LIMIT_REACHED = "TRADE_LIMIT_REACHED"
    DAILY_RISK_LOCKED = "DAILY_RISK_LOCKED"
    DATA_GUARD = "DATA_GUARD"
    MANUAL_PAUSE = "MANUAL_PAUSE"


# reason codes
TRADE_LIMIT = "TRADE_LIMIT_REACHED"
DAILY_LOCKED = "DAILY_RISK_LOCKED"
MANUAL_PAUSED = "MANUAL_PAUSE"
FEED_UNHEALTHY = "FEED_UNHEALTHY"
BROKER_SESSION_INVALID = "BROKER_SESSION_INVALID"
INSTRUMENT_MASTER_STALE = "INSTRUMENT_MASTER_STALE"
MARKET_CLOSED = "MARKET_CLOSED"
STRATEGY_NOT_ENABLED = "STRATEGY_NOT_ENABLED"
SETUP_INVALID = "SETUP_INVALID"
RISK_OVER_TRADE_CAP = "RISK_OVER_TRADE_CAP"
SPREAD_MAX_LOSS_OVER_CAP = "SPREAD_MAX_LOSS_OVER_CAP"  # spec §22 item 9: recorded so the effect is visible
RISK_OVER_DAILY_BUDGET = "RISK_OVER_DAILY_BUDGET"
CAPITAL_EXCEEDED = "CAPITAL_EXCEEDED"
BELOW_ONE_LOT = "BELOW_ONE_LOT"


def _r2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RiskLimits:
    per_trade_cap: Decimal
    daily_loss_limit: Decimal
    max_trades: int
    max_lots: int

    @classmethod
    def from_pcts(cls, start_capital: Decimal, per_trade_pct: float, daily_pct: float, max_trades: int,
                  max_lots: int) -> "RiskLimits":
        """Spec §3: caps are a percentage of start-of-day capital/equity."""
        return cls(_r2(start_capital * Decimal(str(per_trade_pct)) / 100),
                   _r2(start_capital * Decimal(str(daily_pct)) / 100), max_trades, max_lots)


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
    """One trading day's risk state across both indices (spec §3.1: the budget is shared)."""

    trading_date: date
    start_capital: Decimal
    opened_trades: int = 0
    realized_pnl: Decimal = Decimal(0)  # gross, closed positions; a stop overrun counts at its full loss
    unrealized_pnl: Decimal = Decimal(0)  # mark to market of open positions
    charges: Decimal = Decimal(0)  # estimated or actual, opened and closed positions
    open_risk: Decimal = Decimal(0)  # remaining stop-based risk (long) or remaining max loss (spread)
    capital_in_use: Decimal = Decimal(0)
    locked: frozenset[str] = field(default_factory=frozenset)  # sticky for the day: TRADE_LIMIT / DAILY lock
    manual_pause: bool = False

    @property
    def daily_net_pnl(self) -> Decimal:
        return self.realized_pnl + self.unrealized_pnl - self.charges

    def remaining_daily_risk(self, limits: RiskLimits) -> Decimal:
        """Budget left for a new trade: the daily limit less today's net loss (profits never enlarge it) less the
        risk still open (spec §11.2: do not rely only on closed P&L)."""
        loss = max(-self.daily_net_pnl, Decimal(0))
        return max(limits.daily_loss_limit - loss - self.open_risk, Decimal(0))

    def with_locks(self, limits: RiskLimits) -> "DayRisk":
        """Apply the sticky locks. Only the next session clears them (a new DayRisk)."""
        locked = set(self.locked)
        if self.opened_trades >= limits.max_trades:
            locked.add(RiskState.TRADE_LIMIT_REACHED)
        if self.daily_net_pnl <= -limits.daily_loss_limit:
            locked.add(RiskState.DAILY_RISK_LOCKED)
        return replace(self, locked=frozenset(locked))

    def state(self, limits: RiskLimits, health: Health) -> RiskState:
        s = self.with_locks(limits)
        if s.manual_pause:
            return RiskState.MANUAL_PAUSE
        if health.reasons():
            return RiskState.DATA_GUARD
        if RiskState.DAILY_RISK_LOCKED in s.locked:
            return RiskState.DAILY_RISK_LOCKED
        if RiskState.TRADE_LIMIT_REACHED in s.locked:
            return RiskState.TRADE_LIMIT_REACHED
        return RiskState.NORMAL


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    lots: int
    quantity: int
    risk_inr: Decimal | None
    capital_inr: Decimal | None
    charges_inr: Decimal | None
    reasons: tuple[str, ...]
    state: RiskState
    per_trade_cap: Decimal
    remaining_daily_risk: Decimal
    one_lot_risk: Decimal | None

    def as_dict(self) -> dict:
        def s(x):
            return None if x is None else str(_r2(x))

        return {"allowed": self.allowed, "lots": self.lots, "quantity": self.quantity, "risk_inr": s(self.risk_inr),
                "capital_inr": s(self.capital_inr), "charges_inr": s(self.charges_inr),
                "reasons": list(self.reasons), "state": self.state.value, "per_trade_cap": s(self.per_trade_cap),
                "remaining_daily_risk": s(self.remaining_daily_risk), "one_lot_risk": s(self.one_lot_risk)}


def evaluate(setup: OptionSetup, day: DayRisk, limits: RiskLimits, health: Health, available_capital: Decimal,
             strategy_enabled: bool = True) -> RiskDecision:
    """Spec §11.1 pre-trade checks, then §11.2 sizing."""
    day = day.with_locks(limits)
    state = day.state(limits, health)
    remaining = day.remaining_daily_risk(limits)
    reasons: list[str] = []
    if day.manual_pause:
        reasons.append(MANUAL_PAUSED)
    reasons += health.reasons()
    if RiskState.TRADE_LIMIT_REACHED in day.locked:
        reasons.append(TRADE_LIMIT)
    if RiskState.DAILY_RISK_LOCKED in day.locked:
        reasons.append(DAILY_LOCKED)
    if not strategy_enabled:
        reasons.append(STRATEGY_NOT_ENABLED)
    if not setup.valid:
        reasons.append(SETUP_INVALID)
        reasons += setup.reasons
    one_lot = setup.risk_for(1) if setup.valid else None
    free_capital = max(available_capital - day.capital_in_use, Decimal(0))

    lots = 0
    if setup.valid:
        cap = min(limits.per_trade_cap, remaining)
        lots = max_lots_by(cap, setup, limits.max_lots)
        if lots == 0:
            if one_lot > limits.per_trade_cap:
                reasons.append(SPREAD_MAX_LOSS_OVER_CAP if setup.is_spread else RISK_OVER_TRADE_CAP)
            else:
                reasons.append(RISK_OVER_DAILY_BUDGET)
            reasons.append(BELOW_ONE_LOT)
        else:
            while lots > 0 and setup.capital_for(lots) > free_capital:
                lots -= 1
            if lots == 0:
                reasons += [CAPITAL_EXCEEDED, BELOW_ONE_LOT]

    allowed = not reasons and lots >= 1
    return RiskDecision(
        allowed=allowed,
        lots=lots if allowed else 0,
        quantity=lots * setup.lot_size if allowed else 0,
        risk_inr=setup.risk_for(lots) if allowed else None,
        capital_inr=setup.capital_for(lots) if allowed else None,
        charges_inr=setup.charges_for(lots).total if allowed else None,
        reasons=tuple(dict.fromkeys(reasons)),
        state=state,
        per_trade_cap=limits.per_trade_cap,
        remaining_daily_risk=remaining,
        one_lot_risk=one_lot,
    )


def record_close(day: DayRisk, planned_loss: Decimal, realized_pnl: Decimal, charges: Decimal,
                 released_risk: Decimal, released_capital: Decimal) -> tuple[DayRisk, Decimal]:
    """Book a closed position. The realised loss counts in full even when it exceeds the planned loss (a stop
    overrun, spec §3.1); returns the new state and the overrun amount (0 when none)."""
    overrun = max(-realized_pnl - planned_loss, Decimal(0)) if realized_pnl < 0 else Decimal(0)
    new = replace(day, realized_pnl=day.realized_pnl + realized_pnl, charges=day.charges + charges,
                  open_risk=max(day.open_risk - released_risk, Decimal(0)),
                  capital_in_use=max(day.capital_in_use - released_capital, Decimal(0)))
    return new, overrun


def record_open(day: DayRisk, decision: RiskDecision) -> DayRisk:
    """Book an opened position: one trade, its counted risk and capital (spec §3.1: each open counts)."""
    if not decision.allowed:
        raise ValueError("cannot open a position the risk engine rejected")
    return replace(day, opened_trades=day.opened_trades + 1, open_risk=day.open_risk + decision.risk_inr,
                   capital_in_use=day.capital_in_use + decision.capital_inr)

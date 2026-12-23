"""Validated application configuration (spec §21).

Safety rule: the trade-count limit approved in the spec is a ceiling for the book strategies; an account may make
it stricter, never looser. The paper-only and no-naked-selling switches cannot be changed at all. Spec v1.8 (owner
decision 2026-12-20) removed the rupee loss caps per trade and per day: every trade is one lot.

Spec v1.11 (owner decision 2026-12-23): capital, the daily trade limit and the gap buffer are no longer global
Settings. Each strategy has its own paper account (`strategies.accounts`), and a backtest takes them per strategy.
Stored settings versions from before keep loading: their capital and limits become the account of every strategy
that was enabled.
"""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SPEC_MAX_TRADES_PER_DAY = 2
RETIRED_RISK_KEYS = ("max_risk_per_trade_pct", "max_daily_loss_pct")  # spec v1.8; dropped from stored versions
ACCOUNT_RISK_KEYS = ("max_trades_per_day", "slippage_gap_buffer_pct_of_stop")  # spec v1.11: per strategy now
MAX_ACCOUNT_TRADES_PER_DAY = 10  # strategy-builder strategies; the book strategies keep the spec ceiling
SPEC_MIN_GAP_BUFFER_PCT = 20


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppSection(_Strict):
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    mode: Literal["PAPER"] = "PAPER"
    live_order_execution_enabled: Literal[False] = False


class StrategyAccount(_Strict):
    """One strategy's own paper account and limits (spec v1.11). Also the per-strategy inputs of a backtest."""

    capital_inr: int = Field(100_000, ge=10_000, le=100_000_000)
    max_trades_per_day: int = Field(SPEC_MAX_TRADES_PER_DAY, ge=1, le=MAX_ACCOUNT_TRADES_PER_DAY)
    gap_buffer_pct_of_stop: int = Field(SPEC_MIN_GAP_BUFFER_PCT, ge=SPEC_MIN_GAP_BUFFER_PCT, le=100)


DEFAULT_ACCOUNT = StrategyAccount()


def check_accounts(accounts: dict[str, StrategyAccount]) -> None:
    """Ids must be known; the book strategies (S01-S15) stay within the spec's trade ceiling."""
    unknown = sorted(x for x in accounts if not is_strategy_id(x))
    if unknown:
        raise ValueError(f"unknown strategy ids: {unknown}")
    over = sorted(k for k, a in accounts.items()
                  if k in STRATEGY_IDS and a.max_trades_per_day > SPEC_MAX_TRADES_PER_DAY)
    if over:
        raise ValueError(f"book strategies allow at most {SPEC_MAX_TRADES_PER_DAY} trades a day: {over}")


class RiskSection(_Strict):
    """Fixed rules shared by every strategy. The limits that can be set live in each strategy's account."""

    lots_per_trade: Literal[1] = 1  # spec v1.8: always one lot, no rupee loss cap
    include_unrealized_pnl: Literal[True] = True
    include_estimated_charges: Literal[True] = True
    allow_scale_in: Literal[False] = False
    block_naked_option_selling: Literal[True] = True
    long_option_risk_model: Literal["STOP_BASED"] = "STOP_BASED"
    require_option_stop: Literal[True] = True
    credit_spread_risk_model: Literal["WIDTH_BASED"] = "WIDTH_BASED"
    check_capital_deployed: Literal[True] = True

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, v):
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k not in RETIRED_RISK_KEYS + ACCOUNT_RISK_KEYS}
        return v


class MarketSection(_Strict):
    underlyings: list[Literal["NIFTY", "BANKNIFTY"]] = Field(default_factory=lambda: ["NIFTY", "BANKNIFTY"],
                                                             min_length=1)
    signal_timeframe: Literal["5m"] = "5m"
    exchange_timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    square_off_time: str = "15:20"

    @field_validator("square_off_time")
    @classmethod
    def _square_off(cls, v: str) -> str:
        if not re.fullmatch(r"\d{2}:\d{2}", v):
            raise ValueError("use HH:MM")
        h, m = map(int, v.split(":"))
        if not (9 * 60 + 15 < h * 60 + m <= 15 * 60 + 25):
            raise ValueError("square-off must be after 09:15 and no later than 15:25 IST")
        return v

    @field_validator("underlyings")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("duplicate underlying")
        return v


class OptionsSection(_Strict):
    """Spec §10.3. Modes are tried in the listed order; the first setup the risk engine allows is selected."""

    modes: list[Literal["BUY_OPTIONS", "DEFINED_RISK_SELLING"]] = Field(
        default_factory=lambda: ["BUY_OPTIONS", "DEFINED_RISK_SELLING"], min_length=1)
    default_strike_selection: Literal["ATM", "ITM1", "OTM1"] = "ATM"
    expiry_selection: Literal["NEAREST_VALID_LISTED"] = "NEAREST_VALID_LISTED"
    min_days_to_expiry: int = Field(0, ge=0, le=7)
    require_live_bid_ask: Literal[True] = True
    max_quote_age_seconds: int = Field(5, ge=1, le=30)
    max_bid_ask_spread_pct: float = Field(3.0, gt=0, le=20)
    min_open_interest: int = Field(50_000, ge=0)
    min_volume: int = Field(50_000, ge=0)
    min_premium_inr: float = Field(10, ge=0.05)
    max_premium_inr: float = Field(1000, gt=0)
    max_lots: int = Field(10, ge=1, le=50)
    entry_slippage_ticks: int = Field(1, ge=0, le=20)
    min_stop_to_spread_multiple: float = Field(2.0, ge=1, le=10)
    reprice_stop_at_square_off: bool = True
    risk_free_rate_pct: float = Field(6.5, ge=0, le=15)
    brokerage_per_order_inr: float = Field(20, ge=0, le=100)
    spread_short_strike: Literal["ATM", "OTM1"] = "ATM"
    spread_width_strikes: int = Field(1, ge=1, le=10)
    max_signal_age_seconds: int = Field(240, ge=60, le=900)
    chain_strike_count: int = Field(5, ge=2, le=15)

    @field_validator("modes")
    @classmethod
    def _unique_modes(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("duplicate mode")
        return v

    @model_validator(mode="after")
    def _premium_range(self) -> "OptionsSection":
        if self.max_premium_inr <= self.min_premium_inr:
            raise ValueError("max_premium_inr must be above min_premium_inr")
        return self


class AlertsSection(_Strict):
    telegram_enabled: bool = True
    dashboard_enabled: bool = True


class ExecutionSection(_Strict):
    """Paper engine (spec §13). `paper_paused` is the global pause: no new paper entries on any day until resumed;
    open positions are still managed to their exit."""

    paper_trading_enabled: bool = True
    live_orders_enabled: Literal[False] = False
    paper_paused: bool = False
    exit_slippage_ticks: int = Field(1, ge=0, le=20)  # ticks worse than the bid (sell) or ask (buy) on exits
    max_exit_quote_age_seconds: int = Field(15, ge=2, le=120)  # older quotes never trigger an exit
    last_quote_close_after_minutes: int = Field(10, ge=1, le=60)  # square-off with no fresh quote: last quote


class ReconciliationSection(_Strict):
    max_close_diff_pct: float = Field(0.50, gt=0, le=5)
    max_mismatched_candles: int = Field(3, ge=0, le=75)
    allow_merged_contract_days: bool = False


class DataSection(_Strict):
    history_provider_order: list[Literal["FYERS", "BREEZE", "DHAN"]] = Field(
        default_factory=lambda: ["FYERS", "BREEZE", "DHAN"], min_length=1)
    reconciliation: ReconciliationSection = Field(default_factory=ReconciliationSection)


class ContextSection(_Strict):
    """Rulebook §2 parameters approved 2026-12-20. Changing them changes strategy behaviour: confirm required."""

    cpr_class_lookback_days: int = Field(60, ge=20, le=250)
    cpr_narrow_below_percentile: float = Field(30, gt=0, lt=100)
    cpr_wide_above_percentile: float = Field(70, gt=0, lt=100)
    cpr_very_wide_above_percentile: float = Field(90, gt=0, lt=100)
    virgin_max_wick_entries: int = Field(2, ge=0, le=5)
    virgin_max_age_days: int = Field(6, ge=1, le=14)
    gap_min_size_pct: float = Field(0.15, gt=0, le=2)
    gap_big_size_pct: float = Field(0.50, gt=0, le=5)
    gap_max_days_open: int = Field(3, ge=1, le=10)
    swing_daily_bars: int = Field(2, ge=1, le=5)
    swing_intraday_bars: int = Field(3, ge=1, le=6)
    near_level_tolerance_pct: float = Field(0.10, gt=0, le=1)
    candle_finalization_grace_seconds: int = Field(5, ge=1, le=60)
    feed_stale_seconds: int = Field(30, ge=5, le=300)

    @model_validator(mode="after")
    def _ordered(self) -> "ContextSection":
        if not (self.cpr_narrow_below_percentile < self.cpr_wide_above_percentile
                < self.cpr_very_wide_above_percentile):
            raise ValueError("CPR percentiles must be narrow < wide < very wide")
        if self.gap_big_size_pct < self.gap_min_size_pct:
            raise ValueError("gap_big_size_pct must be at least gap_min_size_pct")
        return self


STRATEGY_IDS = tuple(f"S{i:02d}" for i in range(1, 16))
CUSTOM_ID = re.compile(r"^C\d{3}(?:v([2-9]|[1-9]\d{1,4}))?$")  # strategy builder: C002 (version 1), C002v2, ...


def is_strategy_id(x: str) -> bool:
    return x in STRATEGY_IDS or bool(CUSTOM_ID.match(x))


class BacktestConfig(_Strict):
    """One strategy's own backtest inputs (spec §12.1, v1.15), kept between runs. `account` None = the strategy's
    paper account. Option strategies pick their own index, so `underlyings` applies to index strategies only."""

    start_date: date | None = None
    end_date: date | None = None
    underlyings: list[Literal["NIFTY", "BANKNIFTY"]] = Field(default_factory=lambda: ["NIFTY", "BANKNIFTY"],
                                                             min_length=1)
    mode: Literal["OPTIONS", "UNDERLYING_SIGNAL_BACKTEST"] = "OPTIONS"
    trigger_model: Literal["OPTION_PREMIUM", "UNDERLYING_TOUCH", "UNDERLYING_CLOSE"] = "OPTION_PREMIUM"
    spread_pct: float = Field(1.0, ge=0, le=20)
    slippage_ticks: int = Field(1, ge=0, le=20)
    account: StrategyAccount | None = None

    @model_validator(mode="after")
    def _dates(self) -> "BacktestConfig":
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        return self


class StrategiesSection(_Strict):
    """Per-strategy feature flags (spec §19 Phase 3). A strategy paper trades (emits production signals) only when
    it is listed in `enabled` and its rulebook status is READY. Backtest (v1.14, owner request 2026-12-24): every
    strategy is on for backtest unless listed in `backtest_disabled`, so a new strategy can be backtested at once."""

    enabled: list[str] = Field(default_factory=list)  # on for paper trading
    backtest_disabled: list[str] = Field(default_factory=list)  # off for backtest
    accounts: dict[str, StrategyAccount] = Field(default_factory=dict)  # kept when a strategy is switched off
    backtests: dict[str, BacktestConfig] = Field(default_factory=dict)  # each strategy's own backtest inputs

    def backtest_on(self, sid: str) -> bool:
        return sid not in self.backtest_disabled

    @field_validator("enabled", "backtest_disabled")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        unknown = sorted(x for x in set(v) if not is_strategy_id(x))
        if unknown:
            raise ValueError(f"unknown strategy ids: {unknown}")
        return sorted(set(v))

    @model_validator(mode="after")
    def _accounts(self) -> "StrategiesSection":
        check_accounts(self.accounts)
        check_accounts({k: v.account for k, v in self.backtests.items() if v.account})
        unknown = sorted(x for x in self.backtests if not is_strategy_id(x))
        if unknown:
            raise ValueError(f"unknown strategy ids: {unknown}")
        self.backtests = dict(sorted(self.backtests.items()))
        for sid in self.enabled:  # an enabled strategy always has an account; the default when none was given
            self.accounts.setdefault(sid, DEFAULT_ACCOUNT.model_copy())
        self.accounts = dict(sorted(self.accounts.items()))
        return self

    def account(self, sid: str) -> StrategyAccount:
        return self.accounts.get(sid) or DEFAULT_ACCOUNT


class AppConfig(_Strict):
    app: AppSection = Field(default_factory=AppSection)
    risk: RiskSection = Field(default_factory=RiskSection)
    market: MarketSection = Field(default_factory=MarketSection)
    options: OptionsSection = Field(default_factory=OptionsSection)
    alerts: AlertsSection = Field(default_factory=AlertsSection)
    execution: ExecutionSection = Field(default_factory=ExecutionSection)
    data: DataSection = Field(default_factory=DataSection)
    context: ContextSection = Field(default_factory=ContextSection)
    strategies: StrategiesSection = Field(default_factory=StrategiesSection)

    @model_validator(mode="before")
    @classmethod
    def _legacy_capital_and_limits(cls, v):
        """Versions stored before v1.11: global capital and limits become every enabled strategy's account."""
        if not isinstance(v, dict) or ("capital" not in v and not set(ACCOUNT_RISK_KEYS) & set(v.get("risk") or {})):
            return v
        v = dict(v)
        cap = (v.pop("capital", None) or {}).get("initial_capital_inr")
        risk = v.get("risk") or {}
        legacy = {k: x for k, x in (("capital_inr", cap), ("max_trades_per_day", risk.get("max_trades_per_day")),
                                    ("gap_buffer_pct_of_stop", risk.get("slippage_gap_buffer_pct_of_stop")))
                  if x is not None}
        st = dict(v.get("strategies") or {})
        accounts = dict(st.get("accounts") or {})
        for sid in st.get("enabled") or []:
            accounts.setdefault(sid, legacy)
        st["accounts"] = accounts
        v["strategies"] = st
        return v


EDITABLE_SECTIONS = {"market", "options", "alerts", "execution", "data", "context", "strategies"}
CONFIRM_REQUIRED = {"options", "context", "strategies"}  # spec §14.3: risk and rules

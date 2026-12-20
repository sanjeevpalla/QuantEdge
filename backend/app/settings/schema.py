"""Validated application configuration (spec §21).

Safety rule: the risk limits approved in the spec are ceilings. Settings may make them stricter, never looser,
and the paper-only and no-naked-selling switches cannot be changed at all.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SPEC_MAX_TRADES_PER_DAY = 2
SPEC_MAX_RISK_PER_TRADE_PCT = 0.50
SPEC_MAX_DAILY_LOSS_PCT = 1.00
SPEC_MIN_GAP_BUFFER_PCT = 20


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AppSection(_Strict):
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    mode: Literal["PAPER"] = "PAPER"
    live_order_execution_enabled: Literal[False] = False


class CapitalSection(_Strict):
    initial_capital_inr: int = Field(100_000, ge=10_000, le=100_000_000)


class RiskSection(_Strict):
    max_trades_per_day: int = Field(SPEC_MAX_TRADES_PER_DAY, ge=1, le=SPEC_MAX_TRADES_PER_DAY)
    max_risk_per_trade_pct: float = Field(SPEC_MAX_RISK_PER_TRADE_PCT, gt=0, le=SPEC_MAX_RISK_PER_TRADE_PCT)
    max_daily_loss_pct: float = Field(SPEC_MAX_DAILY_LOSS_PCT, gt=0, le=SPEC_MAX_DAILY_LOSS_PCT)
    include_unrealized_pnl: Literal[True] = True
    include_estimated_charges: Literal[True] = True
    allow_scale_in: Literal[False] = False
    block_naked_option_selling: Literal[True] = True
    long_option_risk_model: Literal["STOP_BASED"] = "STOP_BASED"
    require_option_stop: Literal[True] = True
    slippage_gap_buffer_pct_of_stop: int = Field(SPEC_MIN_GAP_BUFFER_PCT, ge=SPEC_MIN_GAP_BUFFER_PCT, le=100)
    credit_spread_risk_model: Literal["WIDTH_BASED"] = "WIDTH_BASED"
    check_capital_deployed: Literal[True] = True

    @model_validator(mode="after")
    def _daily_at_least_one_trade(self) -> "RiskSection":
        if self.max_daily_loss_pct < self.max_risk_per_trade_pct:
            raise ValueError("max_daily_loss_pct must be at least max_risk_per_trade_pct")
        return self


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
    modes: list[Literal["BUY_OPTIONS", "DEFINED_RISK_SELLING"]] = Field(
        default_factory=lambda: ["BUY_OPTIONS", "DEFINED_RISK_SELLING"], min_length=1)
    default_strike_selection: Literal["ATM", "ITM1", "OTM1"] = "ATM"
    expiry_selection: Literal["NEAREST_VALID_LISTED"] = "NEAREST_VALID_LISTED"
    require_live_bid_ask: Literal[True] = True
    max_quote_age_seconds: int = Field(5, ge=1, le=30)


class AlertsSection(_Strict):
    telegram_enabled: bool = True
    dashboard_enabled: bool = True


class ExecutionSection(_Strict):
    paper_trading_enabled: bool = True
    live_orders_enabled: Literal[False] = False


class ReconciliationSection(_Strict):
    max_close_diff_pct: float = Field(0.50, gt=0, le=5)
    max_mismatched_candles: int = Field(3, ge=0, le=75)
    allow_merged_contract_days: bool = False


class DataSection(_Strict):
    history_provider_order: list[Literal["FYERS", "BREEZE", "DHAN"]] = Field(
        default_factory=lambda: ["FYERS", "BREEZE", "DHAN"], min_length=1)
    reconciliation: ReconciliationSection = Field(default_factory=ReconciliationSection)


class AppConfig(_Strict):
    app: AppSection = Field(default_factory=AppSection)
    capital: CapitalSection = Field(default_factory=CapitalSection)
    risk: RiskSection = Field(default_factory=RiskSection)
    market: MarketSection = Field(default_factory=MarketSection)
    options: OptionsSection = Field(default_factory=OptionsSection)
    alerts: AlertsSection = Field(default_factory=AlertsSection)
    execution: ExecutionSection = Field(default_factory=ExecutionSection)
    data: DataSection = Field(default_factory=DataSection)

    def risk_amounts_inr(self) -> dict[str, float]:
        cap = self.capital.initial_capital_inr
        return {"max_risk_per_trade_inr": round(cap * self.risk.max_risk_per_trade_pct / 100, 2),
                "max_daily_loss_inr": round(cap * self.risk.max_daily_loss_pct / 100, 2)}


EDITABLE_SECTIONS = {"capital", "risk", "market", "options", "alerts", "execution", "data"}
CONFIRM_REQUIRED = {"capital", "risk"}  # spec §14.3: confirm changes to risk limits

"""Run a backtest: replay stored days through the strategies, fetch the option prices the chosen contracts
need, simulate, compute metrics and store the run (spec §12)."""

import hashlib
import os
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.backtest import data as bd
from app.backtest.contracts import window
from app.backtest.metrics import compute, split_days
from app.backtest.reference import lot_table_hash
from app.backtest.sim import (
    SPOT_STUDY_LABEL,
    TRIGGER_MODEL,
    DayMarket,
    SignalIn,
    SimParams,
    TradeResult,
    simulate_day,
    simulate_spot_day,
)
from app.broker.fyers.history import FyersHistoryClient
from app.context.builder import CONTEXT_VERSION
from app.core.clock import IST, now_utc
from app.db.models import BacktestRun, BacktestTrade
from app.market_data.ingest import weekdays
from app.options.charges import SCHEDULES
from app.options.service import setup_params
from app.risk.engine import DayRisk, RiskLimits
from app.settings.schema import (
    SPEC_MAX_DAILY_LOSS_PCT,
    SPEC_MAX_RISK_PER_TRADE_PCT,
    SPEC_MAX_TRADES_PER_DAY,
    STRATEGY_IDS,
)
from app.settings.service import get_active
from app.strategies.config import load_shared, load_strategy_configs
from app.strategies.engine import run_day
from app.strategies.registry import build_strategies
from app.strategies.service import build_context


class BacktestRequest(BaseModel):
    """Spec §12.1 inputs. Capital may differ from Settings (to study the effect of capital); risk percentages
    stay within the spec ceilings."""

    model_config = ConfigDict(extra="forbid")

    start_date: date
    end_date: date
    underlyings: list[Literal["NIFTY", "BANKNIFTY"]] = Field(
        default_factory=lambda: ["NIFTY", "BANKNIFTY"], min_length=1
    )
    strategies: list[str] = Field(default_factory=lambda: list(STRATEGY_IDS), min_length=1)
    mode: Literal["OPTIONS", "UNDERLYING_SIGNAL_BACKTEST"] = "OPTIONS"
    option_modes: list[Literal["BUY_OPTIONS", "DEFINED_RISK_SELLING"]] | None = None  # None = Settings
    strike_selection: Literal["ATM", "ITM1", "OTM1"] | None = None
    capital_inr: int | None = Field(None, ge=10_000, le=100_000_000)
    max_risk_per_trade_pct: float | None = Field(None, gt=0, le=SPEC_MAX_RISK_PER_TRADE_PCT)
    max_daily_loss_pct: float | None = Field(None, gt=0, le=SPEC_MAX_DAILY_LOSS_PCT)
    max_trades_per_day: int | None = Field(None, ge=1, le=SPEC_MAX_TRADES_PER_DAY)
    spread_pct: float = Field(1.0, ge=0, le=20)
    slippage_ticks: int = Field(1, ge=0, le=20)
    min_bar_volume: int = Field(1, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "BacktestRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        if (self.end_date - self.start_date).days > 800:
            raise ValueError("at most about two years per run")
        unknown = sorted(set(self.strategies) - set(STRATEGY_IDS))
        if unknown:
            raise ValueError(f"unknown strategies {unknown}")
        return self


def versions(settings_version: int) -> dict:
    rules = {c.strategy_id: c.version for c in load_strategy_configs().values()}
    return {
        "code": os.environ.get("BUILD_SHA", "unknown"),
        "rulebook": load_shared().version,
        "rules": rules,
        "context": CONTEXT_VERSION,
        "settings": settings_version,
        "lot_sizes": lot_table_hash(),
        "charges": [f"{s.effective_from}:{s.source}" for s in SCHEDULES],
        "trigger_model": TRIGGER_MODEL,
    }


def _signal_in(und: str, s) -> SignalIn:
    e = s.evaluation
    return SignalIn(
        s.dedupe_key,
        und,
        tuple(s.strategy_ids),
        e.direction.value,
        e.candle_ts,
        e.entry,
        e.stop,
        e.targets[0].price if e.targets else None,
    )


def _sim_params(config, req: BacktestRequest) -> SimParams:
    sp = setup_params(config)
    sp = replace(
        sp,
        min_volume=req.min_bar_volume,
        max_quote_age_seconds=10**9,
        max_bid_ask_spread_pct=max(sp.max_bid_ask_spread_pct, Decimal(str(req.spread_pct))),
        strike_selection=req.strike_selection or sp.strike_selection,
    )
    modes = tuple(req.option_modes or config.options.modes)
    h, m = map(int, config.market.square_off_time.split(":"))
    return SimParams(
        setup=sp,
        option_modes=modes,
        spread_pct=Decimal(str(req.spread_pct)),
        slippage_ticks=req.slippage_ticks,
        square_off=time(h, m),
        min_bar_volume=req.min_bar_volume,
        min_days_to_expiry=config.options.min_days_to_expiry,
    )


def _prepare_market(
    db: Session,
    client: FyersHistoryClient | None,
    day: date,
    today: date,
    signals: list[SignalIn],
    spot: dict,
    calendars: dict,
    p: SimParams,
    cov: dict,
    sources: dict,
) -> DayMarket:
    m = DayMarket(spot=spot, contracts={}, bars={})
    each_side = p.setup.spread_width_strikes + 2
    for sig in signals:
        t = sig.entry_ts
        if (sig.underlying, t) in m.windows:
            continue
        bar = next((b for b in spot.get(sig.underlying, []) if b.ts == t), None)
        cal = calendars[sig.underlying]
        expiry = cal.nearest(day, p.min_days_to_expiry)
        if bar is None or expiry is None:
            m.windows[(sig.underlying, t)] = (expiry, [], [])
            continue
        symbols = bd.contract_symbols(db, client, sig.underlying, expiry, expiry in cal.monthly, today)
        keys: dict[str, list[str]] = {"CE": [], "PE": []}
        for ot in ("CE", "PE"):
            strikes = [k for (k, t_) in symbols if t_ == ot]
            for k in window(strikes, bar.open, each_side):
                info = bd.contract_for(sig.underlying, expiry, k, ot, symbols[(k, ot)])
                if info is None:
                    continue  # LOT_SIZE_UNKNOWN
                if info.contract_key not in m.contracts:
                    status, inst_id = bd.ensure_option_day(db, client, info, day, today)
                    cov[status or "MISSING"] = cov.get(status or "MISSING", 0) + 1
                    m.contracts[info.contract_key] = info
                    m.bars[info.contract_key] = bd.load_option_bars(db, inst_id, day)
                    sources[info.contract_key + "@" + day.isoformat()] = bd.reconcile_single_source(
                        db, inst_id, day, status
                    )
                keys[ot].append(info.contract_key)
        m.windows[(sig.underlying, t)] = (expiry, keys["CE"], keys["PE"])
    return m


def execute(db: Session, run: BacktestRun, client: FyersHistoryClient | None, log=print) -> None:
    req = BacktestRequest.model_validate(run.params)
    settings_version, config = get_active(db)
    today = now_utc().astimezone(IST).date()
    p = _sim_params(config, req)
    strategies = build_strategies()
    capital = Decimal(req.capital_inr or config.capital.initial_capital_inr)
    per_trade = req.max_risk_per_trade_pct or config.risk.max_risk_per_trade_pct
    daily = req.max_daily_loss_pct or config.risk.max_daily_loss_pct
    max_trades = req.max_trades_per_day or config.risk.max_trades_per_day
    spot_only = req.mode == "UNDERLYING_SIGNAL_BACKTEST"
    calendars = (
        {}
        if spot_only
        else {u: bd.calendar(db, client, u, req.start_date, req.end_date, today) for u in req.underlyings}
    )
    results: list[TradeResult] = []
    strategy_rejections: dict[str, int] = {}
    traded_days: list[date] = []
    cov: dict[str, int] = {}
    sources: dict[str, str | None] = {}
    spot_cov = {"days_with_candles": 0, "days_missing": []}
    for day in weekdays(req.start_date, min(req.end_date, today - timedelta(days=1))):
        sigs: list[SignalIn] = []
        spot: dict = {}
        for und in req.underlyings:
            candles, sctx, notes = build_context(db, und, day)
            if sctx is None or not candles:
                if not candles:
                    spot_cov["days_missing"].append(f"{und}:{day}")
                continue
            spot[und] = candles
            for s in run_day(und, candles, sctx, strategies, req.strategies):
                if s.status == "CONFIRMED" and not s.research:
                    sigs.append(_signal_in(und, s))
                elif s.status != "CONFIRMED":
                    for r in s.reason_codes:
                        strategy_rejections[r] = strategy_rejections.get(r, 0) + 1
        if not spot:
            continue
        spot_cov["days_with_candles"] += 1
        traded_days.append(day)
        if spot_only:
            results += simulate_spot_day(day, sigs, spot, max_trades, p)
            continue
        if not sigs:
            continue
        market = _prepare_market(db, client, day, today, sigs, spot, calendars, p, cov, sources)
        risk = DayRisk(day, capital)
        limits = RiskLimits.from_pcts(capital, per_trade, daily, max_trades, config.options.max_lots)
        day_results, end = simulate_day(day, sigs, market, risk, limits, p)
        for r in day_results:
            for leg in r.payload.get("entries", []):
                leg["reconciliation_id"] = sources.get(leg["contract_key"] + "@" + day.isoformat())
        results += day_results
        capital = capital + end.realized_pnl - end.charges  # next day's start-of-day capital
        db.flush()
        log(f"{day}: {len(sigs)} signals, {sum(1 for r in day_results if r.outcome == 'TRADE')} trades")
    metrics = compute(results, traded_days, spot_only, split_days(traded_days))
    metrics["strategy_rejections"] = dict(sorted(strategy_rejections.items(), key=lambda kv: -kv[1]))
    if not spot_only:
        metrics["end_capital"] = str(capital)
    run.metrics = metrics
    run.coverage = {
        "spot": spot_cov,
        "option_contract_days": cov,
        "reconciliation": "SINGLE_SOURCE (FYERS); CONFLICT days would be excluded",
    }
    run.versions = versions(settings_version)
    run.assumptions = assumptions(req, p, spot_only)
    for i, r in enumerate(sorted(results, key=lambda r: (r.signal.entry_ts, r.signal.key))):
        db.add(
            BacktestTrade(
                run_id=run.id,
                seq=i,
                trading_date=r.signal.entry_ts.astimezone(IST).date(),
                underlying=r.signal.underlying,
                strategy_ids=list(r.signal.strategy_ids),
                direction=r.signal.direction,
                outcome=r.outcome,
                structure=r.structure,
                entry_ts=r.entry_ts,
                exit_ts=r.exit_ts,
                exit_reason=r.exit_reason,
                lots=r.lots,
                planned_risk=r.planned_risk,
                gross_pnl=r.gross,
                charges=r.charges,
                net_pnl=r.net,
                r_multiple=r.r_multiple,
                reasons=r.reasons,
                payload=r.payload
                | {
                    "signal": r.signal.key,
                    "spot_entry": str(r.signal.entry),
                    "spot_stop": str(r.signal.stop),
                    "spot_target": str(r.signal.target) if r.signal.target else None,
                    "expiry": r.expiry.isoformat() if r.expiry else None,
                    "overrun": str(r.overrun),
                },
            )
        )


def assumptions(req: BacktestRequest, p: SimParams, spot_only: bool) -> list[str]:
    if spot_only:
        return [
            SPOT_STUDY_LABEL,
            "Entry at the open of the bar after the signal candle.",
            "Exit on the spot stop (checked before the target in the same bar), target, or square-off at "
            f"{p.square_off:%H:%M} IST.",
            "No options, charges or rupee P&L.",
        ]
    return [
        "Signals come from the strategy engine replayed on stored 5-minute index candles (no look-ahead).",
        "Contracts: nearest listed expiry as of the trade date from the FYERS expiry calendar; strikes from the "
        "contract list FYERS reports for that expiry (no survivorship bias).",
        "Lot sizes from app/backtest/reference/lot_sizes.yaml (NSE circulars); dates without an entry are "
        "rejected (LOT_SIZE_UNKNOWN).",
        f"No historical bid/ask: the bar open is the mid; spread assumed {p.spread_pct}% of premium; "
        f"{p.slippage_ticks} tick(s) slippage per fill.",
        "Entry at the open of the option bar after the signal candle.",
        "Long-option stop: Black-Scholes repricing at the spot stop (as live, spec §10.4); trigger on the option "
        "premium; stop checked before target in the same bar; a gap through the stop fills at the bar open.",
        f"Credit spreads have no stop and close at square-off ({p.square_off:%H:%M} IST).",
        "Charges from the dated schedule in force on each trade date (spec §10.4).",
        "Risk engine identical to live; caps on start-of-day capital, which carries the previous days' net P&L.",
        "Option OI comes from the candle data; the live 'min day volume' filter is replaced by a per-bar volume "
        f"minimum of {p.min_bar_volume}.",
        "Train/validation/test segments are chronological 60/20/20 splits of the trading days; parameters were "
        "not optimised in this run.",
    ]


def request_hash(params: dict) -> str:
    return hashlib.sha256(repr(sorted(params.items())).encode()).hexdigest()[:12]


def mark(run: BacktestRun, status: str, error: str | None = None) -> None:
    run.status = status
    if status == "RUNNING":
        run.started_at = now_utc()
    if status in ("DONE", "FAILED"):
        run.finished_at = now_utc()
    run.error = error


__all__ = ["BacktestRequest", "execute", "mark", "datetime"]

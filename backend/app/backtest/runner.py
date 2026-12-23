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

from app.backtest import btst
from app.backtest import data as bd
from app.backtest.contracts import window
from app.backtest.metrics import compute, split_days
from app.backtest.reference import lot_table_hash
from app.backtest.sim import (
    SPOT_STUDY_LABEL,
    TRIGGER_MODEL,
    DayMarket,
    SignalIn,
    SignalOptions,
    SimParams,
    TradeResult,
    params_for,
    simulate_day,
    simulate_spot_day,
    window_key,
)
from app.broker.fyers.history import FyersHistoryClient
from app.context.builder import CONTEXT_VERSION
from app.core.clock import IST, now_utc
from app.db.models import BacktestRun, BacktestTrade
from app.market_data.ingest import weekdays
from app.options.charges import SCHEDULES
from app.options.service import setup_params
from app.risk.engine import DayRisk, RiskLimits
from app.risk.trailing import trail_levels
from app.settings.schema import RETIRED_RISK_KEYS, SPEC_MAX_TRADES_PER_DAY, STRATEGY_IDS, is_strategy_id
from app.settings.service import get_active
from app.strategies.config import load_shared, load_strategy_configs
from app.strategies.custom import PremiumStrategy, plan_for
from app.strategies.engine import run_day
from app.strategies.registry import build_strategies
from app.strategies.service import build_context


class BacktestRequest(BaseModel):
    """Spec §12.1 inputs. Capital may differ from Settings (it bounds premium and margin only: every trade is one
    lot since spec v1.8); the trade count stays within the spec ceiling."""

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
    max_trades_per_day: int | None = Field(None, ge=1, le=SPEC_MAX_TRADES_PER_DAY)
    spread_pct: float = Field(1.0, ge=0, le=20)
    slippage_ticks: int = Field(1, ge=0, le=20)
    min_bar_volume: int = Field(1, ge=0)
    trigger_model: Literal["OPTION_PREMIUM", "UNDERLYING_TOUCH", "UNDERLYING_CLOSE"] = "OPTION_PREMIUM"

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, v):
        """Runs stored before spec v1.8 may carry the retired cap overrides; they no longer apply."""
        if isinstance(v, dict):
            v = {k: x for k, x in v.items() if k not in RETIRED_RISK_KEYS}
        return v

    @model_validator(mode="after")
    def _check(self) -> "BacktestRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date is before start_date")
        if (self.end_date - self.start_date).days > 800:
            raise ValueError("at most about two years per run")
        unknown = sorted(x for x in set(self.strategies) if not is_strategy_id(x))
        if unknown:
            raise ValueError(f"unknown strategies {unknown}")
        return self


def versions(settings_version: int, strategies: dict | None = None) -> dict:
    rules = {c.strategy_id: c.version for c in load_strategy_configs().values()}
    rules.update({sid: s.version for sid, s in (strategies or {}).items()})
    return {
        "code": os.environ.get("BUILD_SHA", "unknown"),
        "rulebook": load_shared().version,
        "rules": rules,
        "context": CONTEXT_VERSION,
        "settings": settings_version,
        "lot_sizes": lot_table_hash(),
        "charges": [f"{s.effective_from}:{s.source}" for s in SCHEDULES],
        "trigger_model_default": TRIGGER_MODEL,
    }


def _signal_in(und: str, s, strategies: dict | None = None) -> SignalIn:
    e = s.evaluation
    plan = plan_for((strategies or {}).get(s.strategy_ids[0])) if len(s.strategy_ids) == 1 else None
    opts = SignalOptions(tuple(plan.modes), plan.strike_selection, plan.spread_short_strike,
                         plan.spread_width_strikes, plan.min_days_to_expiry) if plan else None
    return SignalIn(
        s.dedupe_key,
        und,
        tuple(s.strategy_ids),
        e.direction.value,
        e.candle_ts,
        e.entry,
        e.stop,
        e.targets[0].price if e.targets else None,
        opts,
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
        use_target_exit=load_shared().target.fixed_exit,
        trailing=load_shared().target.trailing_enabled,
        trigger_model=req.trigger_model,
    )


def _day_levels(sctx) -> list[Decimal]:
    tr = load_shared().target.trailing
    if tr is None:
        return []
    return trail_levels(sctx.pivots.get("daily", {}), sctx.cpr_top, sctx.cpr_bottom, list(tr.levels))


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
    base = p
    for sig in signals:
        p = params_for(base, sig)  # the strategy's own option plan, if any
        each_side = p.setup.spread_width_strikes + 2
        t = sig.entry_ts
        wk = window_key(sig, p)
        if wk in m.windows:
            continue
        bar = next((b for b in spot.get(sig.underlying, []) if b.ts == t), None)
        cal = calendars[sig.underlying]
        expiry = cal.nearest(day, p.min_days_to_expiry)
        if bar is None or expiry is None:
            m.windows[wk] = (expiry, [], [])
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
        m.windows[wk] = (expiry, keys["CE"], keys["PE"])
    return m


def execute(db: Session, run: BacktestRun, client: FyersHistoryClient | None, log=print) -> None:
    req = BacktestRequest.model_validate(run.params)
    settings_version, config = get_active(db)
    today = now_utc().astimezone(IST).date()
    p = _sim_params(config, req)
    strategies = build_strategies(db=db)
    capital = Decimal(req.capital_inr or config.capital.initial_capital_inr)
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
    spot_cov: dict = {"days_with_candles": 0, "days_missing": []}
    requested = weekdays(req.start_date, min(req.end_date, today - timedelta(days=1)))
    for day in requested:
        sigs: list[SignalIn] = []
        spot: dict = {}
        levels: dict[str, list[Decimal]] = {}
        for und in req.underlyings:
            candles, sctx, notes = build_context(db, und, day)
            if sctx is None or not candles:
                if not candles:
                    spot_cov["days_missing"].append(f"{und}:{day}")
                continue
            spot[und] = candles
            levels[und] = _day_levels(sctx)
            for s in run_day(und, candles, sctx, strategies, req.strategies):
                if s.status == "CONFIRMED" and not s.research:
                    sigs.append(_signal_in(und, s, strategies))
                elif s.status != "CONFIRMED":
                    for r in s.reason_codes:
                        strategy_rejections[r] = strategy_rejections.get(r, 0) + 1
        if not spot:
            continue
        spot_cov["days_with_candles"] += 1
        traded_days.append(day)
        if spot_only:
            results += simulate_spot_day(day, sigs, spot, max_trades, p, levels)
            continue
        if not sigs:
            continue
        market = _prepare_market(db, client, day, today, sigs, spot, calendars, p, cov, sources)
        market.trail_levels = levels
        risk = DayRisk(day, capital)
        limits = RiskLimits(max_trades=max_trades, lots_per_trade=config.risk.lots_per_trade)
        day_results, end = simulate_day(day, sigs, market, risk, limits, p)
        for r in day_results:
            for leg in r.payload.get("entries", []):
                leg["reconciliation_id"] = sources.get(leg["contract_key"] + "@" + day.isoformat())
        results += day_results
        capital = capital + end.realized_pnl - end.charges  # next day's start-of-day capital
        db.flush()
        log(f"{day}: {len(sigs)} signals, {sum(1 for r in day_results if r.outcome == 'TRADE')} trades")
    premium = {sid: strategies[sid].d for sid in req.strategies if isinstance(strategies.get(sid), PremiumStrategy)}
    if premium and not spot_only:
        gaps: dict[str, dict] = {}
        for sid, d in sorted(premium.items()):
            results += btst.run_strategy(db, client, sid, d, req.start_date, req.end_date, today, p, max_trades,
                                         Decimal(req.capital_inr or config.capital.initial_capital_inr), cov,
                                         sources, log)
            if d.underlying not in gaps:
                days_u = btst.trading_days(db, d.underlying, req.start_date, req.end_date + timedelta(days=10))
                gaps[d.underlying] = btst.index_gaps(db, d.underlying, days_u)
        traded_days = sorted(set(traded_days) | {r.signal.entry_ts.astimezone(IST).date() for r in results})
    metrics = compute(results, traded_days, spot_only, split_days(traded_days))
    if premium:
        metrics["premium_breakout"] = (
            {"skipped": "premium-breakout strategies need an options backtest"} if spot_only
            else btst.report(results, gaps))
    metrics["strategy_rejections"] = dict(sorted(strategy_rejections.items(), key=lambda kv: -kv[1]))
    if not spot_only:
        metrics["end_capital"] = str(capital)
    run.metrics = metrics
    spot_cov |= {"weekdays_requested": len(requested),
                 "first_day": traded_days[0].isoformat() if traded_days else None,
                 "last_day": traded_days[-1].isoformat() if traded_days else None}
    run.coverage = {
        "spot": spot_cov,
        "option_contract_days": cov,
        "reconciliation": "SINGLE_SOURCE (FYERS); CONFLICT days would be excluded",
    }
    run.versions = versions(settings_version, strategies)
    run.assumptions = assumptions(req, p, spot_only) + (btst.assumptions(premium) if premium and not spot_only
                                                         else [])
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
                payload=r.payload | {"signal": r.signal.key, "expiry": r.expiry.isoformat() if r.expiry else None,
                                     "overrun": str(r.overrun)} if r.payload.get("kind") == btst.KIND
                else r.payload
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
            "Exit on the spot stop (checked before the target in the same bar), "
            + ("target, " if p.use_target_exit else "")
            + f"or square-off at {p.square_off:%H:%M} IST."
            + (" The stop trails behind each daily pivot or CPR edge a candle closes beyond (rulebook §2.9.1)."
               if p.trailing else ""),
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
        ("Long-option stop: Black-Scholes repricing at the spot stop (as live, spec §10.4); trigger on the option "
         "premium; a gap through the stop fills at the bar open. " if p.trigger_model == "OPTION_PREMIUM" else
         "Long-option stop on the index: exit when the index bar trades through the spot stop, sold at the option "
         "bar's low (worst price of the bar), or at its open if the index opened through the stop. "
         if p.trigger_model == "UNDERLYING_TOUCH" else
         "Long-option stop on the index: exit when a 5-minute index candle closes beyond the spot stop, sold at "
         "the next option bar's open. ")
        + ("Target exit at the 2R option premium (stop checked first in a bar). " if p.use_target_exit
           else "No fixed target exit: the 2R target is a reference (rulebook 0.18). ")
        + ("After each bar the spot stop trails behind any daily pivot or CPR edge the bar closed beyond, and the "
           "stop is moved for the following bars." if p.trailing else ""),
        f"Credit spreads have no stop and close at square-off ({p.square_off:%H:%M} IST).",
        "Charges from the dated schedule in force on each trade date (spec §10.4).",
        "Risk engine identical to live: one lot per trade, no rupee loss cap (spec v1.8); premium or margin must fit "
        "start-of-day capital, which carries the previous days' net P&L.",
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


def data_span(start: date, end: date, ran_on: date, underlyings: list[str], coverage: dict) -> dict | None:
    """The days a finished run actually had index candles for, against the weekdays it asked for. A request
    reaching past the stored history still runs, over the days that exist; this makes that visible. Weekdays
    without data include exchange holidays (there is no holiday calendar). Runs stored before `first_day` was
    recorded are reconstructed from `days_missing`."""
    spot = (coverage or {}).get("spot")
    if not spot:
        return None
    if "first_day" in spot:
        first, last, asked = spot["first_day"], spot["last_day"], spot["weekdays_requested"]
    else:
        missing = set(spot.get("days_missing", []))
        days = weekdays(start, min(end, ran_on - timedelta(days=1)))
        held = [d for d in days if not all(f"{u}:{d}" in missing for u in underlyings)]
        first = held[0].isoformat() if held else None
        last = held[-1].isoformat() if held else None
        asked = len(days)
    with_data = spot.get("days_with_candles", 0)
    # A few days of slack at either end for weekends and holidays.
    slack = timedelta(days=4)
    stop = min(end, ran_on - timedelta(days=1))
    partial = first is None or date.fromisoformat(first) > start + slack or date.fromisoformat(last) < stop - slack
    return {"data_from": first, "data_to": last, "days_with_data": with_data, "weekdays_requested": asked,
            "weekdays_without_data": asked - with_data, "partial": partial}

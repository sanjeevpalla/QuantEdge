"""Options and risk service (DB + FYERS layer): confirmed signal -> option setups -> risk decision -> stored.

The first allowed setup is marked `selected`; for a live signal with paper trading active it is opened as a
paper position (Phase 6, `app.paper.service`).
"""

import json
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from redis import Redis
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.broker.fyers.auth import active_token
from app.broker.fyers.quotes import FyersQuoteClient
from app.core.clock import IST, in_regular_session, now_utc
from app.core.config import get_settings
from app.db.models import (
    DailyRiskState,
    Instrument,
    InstrumentMasterSnapshot,
    InstrumentVersion,
    OptionSetupRow,
    RiskEvent,
    StrategySignal,
)
from app.market_data.backfill import SPOT_SYMBOLS
from app.options.chain import ChainSnapshot, ContractInfo, parse_fyers_chain, select_expiry
from app.options.setups import (
    QUOTE_UNAVAILABLE,
    SIGNAL_INCOMPLETE,
    SIGNAL_STALE,
    OptionSetup,
    SetupParams,
    build_credit_spread,
    build_long_option,
    signal_age_ok,
)
from app.risk.engine import DayRisk, Health, RiskDecision, RiskLimits, RiskState, evaluate
from app.settings.schema import DEFAULT_ACCOUNT, AppConfig, StrategyAccount
from app.settings.service import get_active

ChainFetcher = Callable[[str, date, int], dict]


def with_strategy_options(db: Session, sig: StrategySignal, config: AppConfig) -> tuple[AppConfig, str]:
    """A signal from one strategy-builder strategy with its own option plan uses that plan instead of
    Settings -> options. Merged signals (several strategies on one candle) keep the Settings defaults."""
    from app.db.models import CustomStrategyVersion
    from app.strategies.custom import OptionPlan, split_id

    ids = list(sig.strategy_ids or [sig.strategy_id])
    key = split_id(ids[0]) if len(ids) == 1 else None
    if key is None:
        return config, "SETTINGS"
    row = db.get(CustomStrategyVersion, key)
    plan = (row.definition or {}).get("options") if row else None
    if not plan:
        return config, "SETTINGS"
    opts = config.options.model_copy(update=OptionPlan.model_validate(plan).settings_fields())
    return config.model_copy(update={"options": opts}), f"STRATEGY:{ids[0]}"


def setup_params(config: AppConfig, account: StrategyAccount | None = None) -> SetupParams:
    """Setup rules from Settings -> options; the gap buffer is the strategy account's (spec v1.11)."""
    o, m = config.options, config.market
    h, mi = map(int, m.square_off_time.split(":"))
    return SetupParams(
        strike_selection=o.default_strike_selection, spread_short_strike=o.spread_short_strike,
        spread_width_strikes=o.spread_width_strikes, max_bid_ask_spread_pct=Decimal(str(o.max_bid_ask_spread_pct)),
        min_open_interest=o.min_open_interest, min_volume=o.min_volume,
        min_premium=Decimal(str(o.min_premium_inr)), max_premium=Decimal(str(o.max_premium_inr)),
        max_quote_age_seconds=o.max_quote_age_seconds, entry_slippage_ticks=o.entry_slippage_ticks,
        min_stop_to_spread_multiple=Decimal(str(o.min_stop_to_spread_multiple)),
        gap_buffer_pct_of_stop=Decimal((account or DEFAULT_ACCOUNT).gap_buffer_pct_of_stop),
        risk_free_rate_pct=Decimal(str(o.risk_free_rate_pct)),
        brokerage_per_order=Decimal(str(o.brokerage_per_order_inr)), square_off=time(h, mi),
        reprice_at_square_off=o.reprice_stop_at_square_off)


# ---- instruments and chain ---------------------------------------------------------------------------------
def listed_expiries(db: Session, underlying: str, today: date) -> list[date]:
    return list(db.scalars(select(Instrument.expiry).where(
        Instrument.underlying == underlying, Instrument.instrument_type == "OPT", Instrument.expiry >= today)
        .distinct().order_by(Instrument.expiry)))


def contracts_for(db: Session, underlying: str, expiry: date) -> dict[str, ContractInfo]:
    """provider_symbol -> contract facts, from the current instrument-master version."""
    rows = db.execute(select(Instrument, InstrumentVersion).join(
        InstrumentVersion, InstrumentVersion.instrument_id == Instrument.id).where(
        Instrument.underlying == underlying, Instrument.instrument_type == "OPT", Instrument.expiry == expiry,
        InstrumentVersion.provider == "FYERS", InstrumentVersion.valid_to.is_(None)))
    return {v.provider_symbol: ContractInfo(i.contract_key, v.provider_symbol, i.underlying, i.expiry, i.strike,
                                            i.option_type, v.lot_size, v.tick_size) for i, v in rows}


def fyers_fetcher(db: Session) -> ChainFetcher | None:
    token = active_token(db)
    if not token:
        return None
    s = get_settings()
    client = FyersQuoteClient(s.fyers_client_id, token, s.data_dir / "logs" / "fyers")
    return lambda und, expiry, n: client.option_chain(SPOT_SYMBOLS[und], expiry, n)


def fetch_chain(db: Session, underlying: str, today: date, config: AppConfig, fetcher: ChainFetcher,
                fetched_at: datetime | None = None) -> ChainSnapshot:
    expiry = select_expiry(listed_expiries(db, underlying, today), today, config.options.min_days_to_expiry)
    if expiry is None:
        raise ValueError(f"no listed {underlying} expiry in the instrument master")
    payload = fetcher(underlying, expiry, config.options.chain_strike_count)
    return parse_fyers_chain(payload, contracts_for(db, underlying, expiry), underlying, expiry,
                             fetched_at or now_utc())


# ---- risk state --------------------------------------------------------------------------------------------
def day_risk(db: Session, d: date, config: AppConfig, sid: str) -> DayRisk:
    """Strategy `sid`'s risk row for day `d` (its own paper account, spec v1.11), created on first use with
    start-of-day capital = the account's capital + the account's net P&L of all earlier days."""
    row = db.get(DailyRiskState, (d, sid))
    if row is None:
        prior = db.execute(select(func.coalesce(func.sum(DailyRiskState.realized_pnl - DailyRiskState.charges), 0))
                           .where(DailyRiskState.trading_date < d, DailyRiskState.strategy_id == sid)).scalar_one()
        capital = config.strategies.account(sid).capital_inr
        row = DailyRiskState(trading_date=d, strategy_id=sid, start_capital=Decimal(capital) + prior,
                             opened_trades=0, realized_pnl=0, unrealized_pnl=0, charges=0, open_risk=0,
                             capital_in_use=0, locks=[], manual_pause=False)
        db.add(row)
        db.flush()
    paused = row.manual_pause or config.execution.paper_paused or not config.execution.paper_trading_enabled
    return DayRisk(d, Decimal(row.start_capital), row.opened_trades, Decimal(row.realized_pnl),
                   Decimal(row.unrealized_pnl), Decimal(row.charges), Decimal(row.open_risk),
                   Decimal(row.capital_in_use), frozenset(row.locks), paused, sid)


def limits_for(day: DayRisk, config: AppConfig) -> RiskLimits:
    """The day's limits for the account the DayRisk belongs to."""
    return RiskLimits(max_trades=config.strategies.account(day.account).max_trades_per_day,
                      lots_per_trade=config.risk.lots_per_trade)


def current_health(db: Session, now: datetime) -> Health:
    s = get_settings()
    try:
        raw = Redis.from_url(s.redis_url, socket_timeout=2).get("feed:status")
        feed_ok = bool(raw) and json.loads(raw).get("state") == "LIVE"
    except Exception:  # noqa: BLE001 - an unreachable Redis means the feed state is unknown
        feed_ok = False
    snap = db.scalar(select(func.max(InstrumentMasterSnapshot.snapshot_date)))
    return Health(feed_ok=feed_ok, broker_ok=active_token(db) is not None,
                  master_ok=snap == now.astimezone(IST).date(),
                  market_open=now.astimezone(IST).weekday() < 5 and in_regular_session(now))


def persist_locks(db: Session, day: DayRisk, limits: RiskLimits) -> None:
    locked = day.with_locks(limits).locked
    row = db.get(DailyRiskState, (day.trading_date, day.account))
    if row is not None and set(row.locks) != set(locked):
        row.locks = sorted(locked)


# ---- the pipeline ------------------------------------------------------------------------------------------
def build_setups(sig: StrategySignal, chain: ChainSnapshot | None, config: AppConfig,
                 now: datetime) -> list[OptionSetup]:
    p = setup_params(config, config.strategies.account(sig.strategy_id))
    d = now.astimezone(IST).date()
    out: list[OptionSetup] = []
    for mode in config.options.modes:
        if chain is None:
            st = OptionSetup("LONG_CALL" if sig.direction == "LONG" else "LONG_PUT", mode, d, sig.underlying,
                             None, None, reasons=[QUOTE_UNAVAILABLE])
            if mode == "DEFINED_RISK_SELLING":
                st.structure = "BULL_PUT_SPREAD" if sig.direction == "LONG" else "BEAR_CALL_SPREAD"
        elif mode == "BUY_OPTIONS":
            target = Decimal(sig.targets[0]["price"]) if sig.targets else None
            st = build_long_option(chain, sig.direction, Decimal(sig.stop), target, p, now)
        else:
            st = build_credit_spread(chain, sig.direction, p, now)
        out.append(st)
    return out


def prepare_signal(db: Session, sig: StrategySignal, fetcher: ChainFetcher | None, now: datetime | None = None,
                   health: Health | None = None) -> list[RiskDecision]:
    """Build every configured setup for one confirmed signal, run the risk engine on each in mode order and
    store setups and decisions. The first allowed setup is selected; later ones are still evaluated and
    stored so the journal shows why each structure was or was not tradable."""
    now = now or now_utc()
    version, config = get_active(db)
    config, plan_source = with_strategy_options(db, sig, config)
    d = now.astimezone(IST).date()
    reasons_common: list[str] = []
    if sig.direction is None or sig.stop is None:
        reasons_common.append(SIGNAL_INCOMPLETE)
    candle_close = sig.candle_ts + timedelta(minutes=5)
    if not signal_age_ok(candle_close, now, config.options.max_signal_age_seconds):
        reasons_common.append(SIGNAL_STALE)
    chain, chain_error = None, None
    if not reasons_common and fetcher is not None:
        try:
            chain = fetch_chain(db, sig.underlying, d, config, fetcher, fetched_at=now)
        except Exception as exc:  # noqa: BLE001 - recorded as QUOTE_UNAVAILABLE, never retried with old data
            chain_error = str(exc)[:300]
    setups = build_setups(sig, chain, config, now) if sig.direction else []
    for st in setups:
        st.reasons = list(dict.fromkeys(reasons_common + st.reasons))
    day = day_risk(db, d, config, sig.strategy_id)  # a merged signal trades in its primary strategy's account
    limits = limits_for(day, config)
    health = health or current_health(db, now)
    enabled = sig.strategy_id in config.strategies.enabled and not sig.research
    decisions: list[RiskDecision] = []
    selected = False
    chosen = None
    for st in setups:
        dec = evaluate(st, day, limits, health, day.start_capital, strategy_enabled=enabled)
        row = OptionSetupRow(signal_id=sig.id, trading_date=d, underlying=sig.underlying, structure=st.structure,
                             mode=st.mode, valid=st.valid, selected=dec.allowed and not selected,
                             reasons=st.reasons, expiry=st.expiry, lot_size=st.lot_size,
                             entry_premium=st.entry_premium, stop_premium=st.stop_premium,
                             risk_per_lot=st.risk_for(1) if st.valid else None, spot=st.spot,
                             chain_fetched_at=chain.fetched_at if chain else None,
                             payload=st.as_dict() | ({"chain_error": chain_error} if chain_error else {}))
        db.add(row)
        db.flush()
        ev = RiskEvent(trading_date=d, signal_id=sig.id, option_setup_id=row.id, allowed=dec.allowed,
                       lots=dec.lots, risk_inr=dec.risk_inr, state=dec.state.value, reasons=list(dec.reasons),
                       remaining_daily_risk=None, per_trade_cap=None,
                       details=dec.as_dict() | {"settings_version": version, "structure": st.structure,
                                                "option_plan": plan_source})
        db.add(ev)
        if dec.allowed and not selected:
            db.flush()
            chosen = (st, row, ev, dec)
        selected = selected or dec.allowed
        decisions.append(dec)
    if chosen is not None and sig.mode == "LIVE":
        from app.paper.service import open_position

        open_position(db, sig, *chosen, config, now, chain.fetched_at if chain else None)
    persist_locks(db, day_risk(db, d, config, sig.strategy_id), limits)
    db.flush()
    return decisions


def pending_signals(db: Session, d: date) -> list[StrategySignal]:
    """Today's confirmed, non-research signals that have no option setup yet."""
    done = select(OptionSetupRow.signal_id)
    return list(db.scalars(select(StrategySignal).where(
        StrategySignal.trading_date == d, StrategySignal.status == "CONFIRMED",
        StrategySignal.research.is_(False), StrategySignal.id.not_in(done)).order_by(StrategySignal.candle_ts)))


def risk_status(db: Session, now: datetime | None = None) -> dict:
    """Today's state of every enabled strategy's paper account (spec v1.11), plus the totals."""
    now = now or now_utc()
    _, config = get_active(db)
    d = now.astimezone(IST).date()
    health = current_health(db, now)
    held = db.scalars(select(DailyRiskState.strategy_id).where(  # "SHARED" = the pre-v1.11 account, history only
        DailyRiskState.trading_date == d, DailyRiskState.strategy_id != "SHARED")).all()
    accounts = []
    for sid in sorted(set(config.strategies.enabled) | set(held)):
        day = day_risk(db, d, config, sid)
        limits = limits_for(day, config)
        a = config.strategies.account(sid)
        accounts.append({
            "strategy_id": sid, "enabled": sid in config.strategies.enabled, "state": day.state(limits, health).value,
            "capital_inr": a.capital_inr, "gap_buffer_pct_of_stop": a.gap_buffer_pct_of_stop,
            "start_capital": str(day.start_capital), "max_trades": limits.max_trades,
            "opened_trades": day.opened_trades, "daily_net_pnl": str(day.daily_net_pnl),
            "open_risk": str(day.open_risk), "capital_in_use": str(day.capital_in_use),
            "locks": sorted(day.with_locks(limits).locked)})
    paused = config.execution.paper_paused or not config.execution.paper_trading_enabled
    if paused:
        state = RiskState.MANUAL_PAUSE
    elif health.reasons():
        state = RiskState.DATA_GUARD
    elif accounts and all(x["state"] == RiskState.TRADE_LIMIT_REACHED for x in accounts if x["enabled"]):
        state = RiskState.TRADE_LIMIT_REACHED
    else:
        state = RiskState.NORMAL

    def total(k: str) -> str:
        return str(sum((Decimal(x[k]) for x in accounts), Decimal(0)))

    return {
        "trading_date": d.isoformat(), "state": state.value,
        "data_guard_reasons": health.reasons() if state == RiskState.DATA_GUARD else [],
        "lots_per_trade": config.risk.lots_per_trade, "manual_pause": paused, "accounts": accounts,
        "total": {"start_capital": total("start_capital"), "daily_net_pnl": total("daily_net_pnl"),
                  "open_risk": total("open_risk"), "capital_in_use": total("capital_in_use"),
                  "opened_trades": sum(x["opened_trades"] for x in accounts)},
        "health": {"feed_ok": health.feed_ok, "broker_ok": health.broker_ok, "master_ok": health.master_ok,
                   "market_open": health.market_open},
    }

"""Paper engine, DB part (spec §13): open positions for risk-approved setups, manage them on live quotes, close
them with charges, and keep `daily_risk_state` in step. All state is in the database, so a restarted worker
picks up open positions and locks where it left off (spec §19 Phase 6, restart recovery).

Simulated only: no function here calls a broker order or transaction endpoint (CLAUDE.md, spec §13).
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.broker.fyers.auth import active_token
from app.broker.fyers.quotes import FyersQuoteClient
from app.core.clock import IST, now_utc
from app.core.config import get_settings
from app.db.models import (
    Alert,
    DailyRiskState,
    OptionSetupRow,
    PaperFill,
    PaperOrder,
    PaperPosition,
    RiskEvent,
    StrategySignal,
    SystemEvent,
)
from app.options.setups import OptionSetup
from app.paper import alerts as A
from app.paper.engine import (
    LAST_QUOTE_CLOSE,
    RECOVERY_CLOSE,
    ExitParams,
    ExitPlan,
    LegState,
    PositionState,
    Quote,
    check_exit,
    forced_exit,
    mark_to_market,
    settle,
)
from app.risk.engine import DayRisk, RiskDecision, record_close, record_open
from app.risk.trailing import option_stop, trail_levels, trail_stop
from app.settings.schema import AppConfig
from app.settings.service import get_active, update_section
from app.strategies.config import load_shared

QuoteFetcher = Callable[[list[str]], dict]
TWO = Decimal("0.01")


def _q2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(TWO)


# ---- quotes ------------------------------------------------------------------------------------------------
def fyers_quote_fetcher(db: Session) -> QuoteFetcher | None:
    token = active_token(db)
    if not token:
        return None
    s = get_settings()
    client = FyersQuoteClient(s.fyers_client_id, token, s.data_dir / "logs" / "fyers")
    return client.quotes


def _px(x) -> Decimal | None:
    if x in (None, ""):
        return None
    d = Decimal(str(x))
    return d if d > 0 else None


def parse_quotes(payload: dict, symbol_to_key: dict[str, str], fetched_at: datetime) -> dict[str, Quote]:
    """FYERS `/data/quotes` -> contract_key -> Quote. A zero or missing bid/ask is missing, never a price. The
    quote time is the fetch time (FYERS `tt` is not a quote timestamp)."""
    out: dict[str, Quote] = {}
    if payload.get("s") != "ok":
        return out
    for item in payload.get("d") or []:
        key = symbol_to_key.get(item.get("n"))
        v = item.get("v") or {}
        if key is None or item.get("s") != "ok":
            continue
        out[key] = Quote(_px(v.get("bid")), _px(v.get("ask")), fetched_at)
    return out


def fetch_quotes(fetch: QuoteFetcher | None, legs: list[dict], now: datetime) -> tuple[dict[str, Quote], str | None]:
    if fetch is None:
        return {}, "FYERS not connected"
    sym = {leg["symbol"]: leg["contract_key"] for leg in legs}
    out: dict[str, Quote] = {}
    symbols = sorted(sym)
    try:
        for i in range(0, len(symbols), 50):
            out |= parse_quotes(fetch(symbols[i:i + 50]), sym, now)
    except Exception as exc:  # noqa: BLE001 - no quote means no exit and no mark; recorded by the caller
        return out, str(exc)[:300]
    return out, None


# ---- day risk row ------------------------------------------------------------------------------------------
def _day(row: DailyRiskState) -> DayRisk:
    return DayRisk(row.trading_date, Decimal(row.start_capital), row.opened_trades, Decimal(row.realized_pnl),
                   Decimal(row.unrealized_pnl), Decimal(row.charges), Decimal(row.open_risk),
                   Decimal(row.capital_in_use), frozenset(row.locks), row.manual_pause, row.strategy_id)


def _store_day(row: DailyRiskState, day: DayRisk) -> None:
    row.opened_trades = day.opened_trades
    row.realized_pnl = _q2(day.realized_pnl)
    row.unrealized_pnl = _q2(day.unrealized_pnl)
    row.charges = _q2(day.charges)
    row.open_risk = _q2(day.open_risk)
    row.capital_in_use = _q2(day.capital_in_use)


def paper_active(config: AppConfig) -> bool:
    return config.execution.paper_trading_enabled and not config.execution.paper_paused


def exit_params(config: AppConfig, d: date) -> ExitParams:
    h, m = map(int, config.market.square_off_time.split(":"))
    e = config.execution
    return ExitParams(square_off=datetime(d.year, d.month, d.day, h, m, tzinfo=IST),
                      slippage_ticks=e.exit_slippage_ticks, max_quote_age_s=e.max_exit_quote_age_seconds,
                      last_quote_after=timedelta(minutes=e.last_quote_close_after_minutes))


def state_of(pos: PaperPosition) -> PositionState:
    return PositionState(pos.mode, pos.quantity,
                         tuple(LegState(leg["contract_key"], leg["symbol"], leg["side"], Decimal(leg["tick"]),
                                        Decimal(leg["entry"])) for leg in pos.legs),
                         None if pos.stop_premium is None else Decimal(pos.stop_premium),
                         None if pos.target_premium is None or not (pos.payload or {}).get("target_exit", True)
                         else Decimal(pos.target_premium))


def _last_quotes(pos: PaperPosition) -> dict[str, Quote]:
    return {k: Quote.from_dict(v) for k, v in (pos.last_quotes or {}).items()}


def _event(db: Session, event_type: str, severity: str, message: str, details: dict) -> None:
    db.add(SystemEvent(event_type=event_type, severity=severity, message=message, details=details))


# ---- open --------------------------------------------------------------------------------------------------
def open_position(db: Session, sig: StrategySignal, setup: OptionSetup, setup_row: OptionSetupRow,
                  event: RiskEvent, decision: RiskDecision, config: AppConfig, now: datetime,
                  chain_fetched_at: datetime | None) -> PaperPosition:
    """Fill a risk-approved setup at the quotes it was priced on (ask + slippage for buys, bid - slippage for
    sells, spec §10.4) and book it against the day's risk."""
    d = now.astimezone(IST).date()
    legs = [{"contract_key": leg.quote.contract.contract_key, "symbol": leg.quote.contract.provider_symbol,
             "side": leg.side, "strike": str(leg.quote.contract.strike), "option_type": leg.quote.contract.option_type,
             "tick": str(leg.quote.contract.tick_size), "entry": str(leg.fill)} for leg in setup.legs]
    pos = PaperPosition(trading_date=d, signal_id=sig.id, option_setup_id=setup_row.id, risk_event_id=event.id,
                        account=sig.strategy_id, underlying=sig.underlying, strategy_ids=list(sig.strategy_ids),
                        direction=sig.direction,
                        structure=setup.structure, mode=setup.mode, status="OPEN", expiry=setup.expiry,
                        lots=decision.lots, lot_size=setup.lot_size, quantity=decision.quantity, legs=legs,
                        stop_premium=setup.stop_premium, target_premium=setup.target_premium,
                        planned_risk=_q2(decision.risk_inr), capital=_q2(decision.capital_inr), opened_at=now,
                        unrealized_pnl=0, flags=[],
                        last_quotes={leg.quote.contract.contract_key: Quote(leg.quote.bid, leg.quote.ask,
                                                                            leg.quote.quote_ts).as_dict()
                                     for leg in setup.legs},
                        payload={"decision": decision.as_dict(), "entry_charges_estimate": str(decision.charges_inr),
                                 "trigger_model": "OPTION_PREMIUM", "settings_exit": config.execution.model_dump(),
                                 "target_exit": load_shared().target.fixed_exit, "pricing": setup.pricing,
                                 "spot_entry": str(sig.entry), "spot_stop": str(sig.stop),
                                 "initial_stop_premium": str(setup.stop_premium) if setup.stop_premium else None,
                                 "trail": []})
    db.add(pos)
    db.flush()
    for leg in setup.legs:
        order = PaperOrder(position_id=pos.id, trading_date=d, intent="ENTRY", reason="SIGNAL",
                           contract_key=leg.quote.contract.contract_key,
                           provider_symbol=leg.quote.contract.provider_symbol, side=leg.side,
                           quantity=decision.quantity, status="FILLED", created_at=now)
        db.add(order)
        db.flush()
        db.add(PaperFill(order_id=order.id, contract_key=order.contract_key, side=leg.side,
                         quantity=decision.quantity, price=leg.fill, bid=leg.quote.bid, ask=leg.quote.ask,
                         quote_ts=leg.quote.quote_ts, slippage_ticks=config.options.entry_slippage_ticks, ts=now))
    row = db.get(DailyRiskState, (d, pos.account))
    _store_day(row, record_open(_day(row), decision))
    A.queue(db, f"{sig.dedupe_key}|SETUP", A.SETUP_APPROVED, d,
            A.setup_message(sig, setup, decision, chain_fetched_at, list(sig.flags)), {"position_id": str(pos.id)})
    A.queue(db, f"{pos.id}|ENTRY", A.PAPER_ENTRY, d, A.entry_message(pos), {"position_id": str(pos.id)})
    db.flush()
    return pos


# ---- close -------------------------------------------------------------------------------------------------
def close_position(db: Session, pos: PaperPosition, plan: ExitPlan, config: AppConfig, now: datetime) -> None:
    st = state_of(pos)
    result = settle(st, plan.fills, pos.trading_date, Decimal(str(config.options.brokerage_per_order_inr)))
    for f in plan.fills:
        leg = next(leg for leg in pos.legs if leg["contract_key"] == f.contract_key)
        order = PaperOrder(position_id=pos.id, trading_date=pos.trading_date, intent="EXIT", reason=plan.reason,
                           contract_key=f.contract_key, provider_symbol=leg["symbol"], side=f.side,
                           quantity=pos.quantity, status="FILLED", created_at=now)
        db.add(order)
        db.flush()
        db.add(PaperFill(order_id=order.id, contract_key=f.contract_key, side=f.side, quantity=pos.quantity,
                         price=f.price, bid=f.quote.bid, ask=f.quote.ask, quote_ts=f.quote.ts,
                         slippage_ticks=config.execution.exit_slippage_ticks, ts=now, flags=list(plan.flags)))
    exits = {f.contract_key: str(f.price) for f in plan.fills}
    pos.legs = [leg | {"exit": exits[leg["contract_key"]]} for leg in pos.legs]
    row = db.get(DailyRiskState, (pos.trading_date, pos.account))
    day = _day(row)
    day = replace(day, unrealized_pnl=day.unrealized_pnl - Decimal(pos.unrealized_pnl or 0))
    day, overrun = record_close(day, Decimal(pos.planned_risk), result.gross, result.charges.total,
                                Decimal(pos.planned_risk), Decimal(pos.capital))
    _store_day(row, day)
    pos.status, pos.closed_at, pos.exit_reason = "CLOSED", now, plan.reason
    pos.gross_pnl, pos.charges, pos.net_pnl = _q2(result.gross), _q2(result.charges.total), _q2(result.net)
    pos.overrun, pos.unrealized_pnl = _q2(overrun), 0
    pos.flags = sorted(set(pos.flags) | set(plan.flags) | ({"STOP_OVERRUN"} if overrun > 0 else set()))
    pos.payload = pos.payload | {"charges": result.charges.as_dict(), "by_leg": result.by_leg,
                                 "planned_vs_realised": {"planned": str(pos.planned_risk),
                                                         "realised_loss": str(_q2(max(-result.net, Decimal(0))))}}
    A.queue(db, f"{pos.id}|EXIT", A.PAPER_EXIT, pos.trading_date, A.exit_message(pos),
            {"position_id": str(pos.id), "reason": plan.reason})
    db.flush()


# ---- monitor -----------------------------------------------------------------------------------------------
def _feed_alerts(db: Session, d: date, feed_ok: bool, market_open: bool, now: datetime) -> None:
    """Disconnect / reconnect alerts on transitions, state read from today's alerts (restart safe)."""
    last = db.scalar(select(Alert.kind).where(Alert.trading_date == d,
                                              Alert.kind.in_((A.DATA_DISCONNECT, A.DATA_RECONNECTED)))
                     .order_by(Alert.created_at.desc()).limit(1))
    if market_open and not feed_ok and last != A.DATA_DISCONNECT:
        A.queue(db, f"{d}|{A.DATA_DISCONNECT}|{now:%H%M%S}", A.DATA_DISCONNECT, d,
                f"{A.PAPER_LABEL}\nMarket data feed not live at {A.ist(now)} IST. New paper entries are blocked "
                "(data guard); open positions are managed when quotes return.")
    elif feed_ok and last == A.DATA_DISCONNECT:
        A.queue(db, f"{d}|{A.DATA_RECONNECTED}|{now:%H%M%S}", A.DATA_RECONNECTED, d,
                f"{A.PAPER_LABEL}\nMarket data feed live again at {A.ist(now)} IST.")


def _persist_locks(db: Session, d: date, account: str, config: AppConfig) -> None:
    from app.options.service import limits_for, persist_locks

    row = db.get(DailyRiskState, (d, account))
    if row is not None:
        day = _day(row)
        persist_locks(db, day, limits_for(day, config))


# ---- trailing stop (rulebook §2.9.1) -----------------------------------------------------------------------
def _trail(db: Session, pos: PaperPosition, ctx_cache: dict, today: date) -> None:
    """Step the stop of a long option behind each pivot a final 5-minute candle closed beyond since entry."""
    from app.strategies.service import build_context

    tp = load_shared().target
    pl = pos.payload or {}
    if not tp.trailing_enabled or tp.trailing is None or pos.mode != "BUY_OPTIONS" or "spot_stop" not in pl:
        return
    if pos.underlying not in ctx_cache:
        candles, sctx, _ = build_context(db, pos.underlying, today)
        lv = trail_levels(sctx.pivots.get("daily", {}), sctx.cpr_top, sctx.cpr_bottom, list(tp.trailing.levels)) \
            if sctx else []
        ctx_cache[pos.underlying] = (candles, lv)
    candles, levels = ctx_cache[pos.underlying]
    if not levels:
        return
    last = pl.get("trail_last_ts")
    spot_stop, entry = Decimal(pl["spot_stop"]), Decimal(pl["spot_entry"])
    trail = list(pl.get("trail", []))
    changed = False
    for c in candles:
        close_ts = c.ts + timedelta(minutes=5)
        if close_ts <= pos.opened_at or (last and c.ts.isoformat() <= last):
            continue
        last = c.ts.isoformat()
        new = trail_stop(pos.direction, entry, spot_stop, c.close, levels)
        if new == spot_stop:
            continue
        spot_stop = new
        leg = pos.legs[0]
        q = (pos.last_quotes or {}).get(leg["contract_key"]) or {}
        half = (Decimal(q["ask"]) - Decimal(q["bid"])) / 2 if q.get("bid") and q.get("ask") else Decimal(0)
        pricing = pl.get("pricing") or {}
        if pricing.get("iv") is None:
            continue
        prem = option_stop(Decimal(leg["strike"]), leg["option_type"] == "CE", pos.expiry, pricing["iv"],
                           pricing.get("rate", 0.065), new, close_ts, half, Decimal(leg["tick"]))
        if pos.stop_premium is None or prem > Decimal(pos.stop_premium):
            pos.stop_premium = prem
        trail.append({"candle_close": close_ts.isoformat(), "spot_close": str(c.close), "spot_stop": str(new),
                      "stop_premium": str(pos.stop_premium)})
        A.queue(db, f"{pos.id}|TRAIL|{new}", A.PAPER_TRAIL, pos.trading_date,
                f"{A.PAPER_LABEL}\nTrailing stop {pos.underlying} {pos.structure.replace('_', ' ').lower()}: spot "
                f"stop {new} after a close at {c.close} ({A.ist(close_ts)} IST); option stop {pos.stop_premium}.",
                {"position_id": str(pos.id)})
        changed = True
    pos.payload = pl | {"trail_last_ts": last, "spot_stop": str(spot_stop), "trail": trail}
    if changed:
        db.flush()


def _premium_exit(pos: PaperPosition, config: AppConfig, now: datetime, live: bool) -> ExitParams | None:
    """Exit parameters for a premium-breakout position, or None when it must not be managed now (outside a live
    session: overnight, a weekend or a holiday). Its time exit is its own (app.paper.premium.exit_due_at)."""
    from app.paper.premium import exit_due_at

    if not live:
        return None
    h, m = map(int, config.market.square_off_time.split(":"))
    due = exit_due_at(pos.payload or {}, pos.trading_date, now.astimezone(IST).date(), time(h, m))
    p = exit_params(config, pos.trading_date)
    return replace(p, square_off=due or datetime(9999, 1, 1, tzinfo=IST))


def monitor(db: Session, fetch: QuoteFetcher | None, now: datetime | None = None,
            feed_ok: bool | None = None, market_open: bool | None = None) -> dict:
    """One pass: recover positions left from earlier days, check exits, mark the rest, update the day row and
    alerts. Idempotent; safe to run every few seconds. Premium-breakout positions follow their own holding rule
    and are managed only in a live session (market open and feed live)."""
    from app.core.clock import in_regular_session

    now = now or now_utc()
    live = (in_regular_session(now) and now.astimezone(IST).weekday() < 5 if market_open is None else market_open) \
        and feed_ok is not False
    _, config = get_active(db)
    today = now.astimezone(IST).date()
    out = {"open": 0, "closed": [], "stale": [], "error": None}
    if feed_ok is not None:
        _feed_alerts(db, today, feed_ok, bool(market_open), now)
    positions = db.scalars(select(PaperPosition).where(PaperPosition.status == "OPEN")
                           .order_by(PaperPosition.opened_at).with_for_update(skip_locked=True)).all()
    legs = [leg for p in positions for leg in p.legs]
    quotes, err = fetch_quotes(fetch, legs, now) if positions else ({}, None)
    out["error"] = err
    touched_days: set[tuple[date, str]] = set()  # (trading date, strategy account)
    ctx_cache: dict = {}
    for pos in positions:
        touched_days.add((pos.trading_date, pos.account))
        st = state_of(pos)
        fresh = {k: q for k, q in quotes.items() if k in {leg.contract_key for leg in st.legs}}
        if (pos.payload or {}).get("kind") == "option_legs":  # managed by app.paper.legs (its own exits)
            out["open"] += 1
            continue
        if (pos.payload or {}).get("kind") == "premium_breakout":
            p = _premium_exit(pos, config, now, live)
            if p is None:
                out["open"] += 1
                continue
            plan = check_exit(st, fresh, now, p, _last_quotes(pos))
            if plan is not None:
                if plan.reason == "SQUARE_OFF" and pos.payload.get("policy", {}).get("holding") == "OVERNIGHT":
                    plan = ExitPlan("TIME_EXIT", plan.fills, plan.flags)
                close_position(db, pos, plan, config, now)
                out["closed"].append({"id": str(pos.id), "reason": plan.reason})
                continue
            usable = {k: q for k, q in fresh.items() if q.fresh(now, p.max_quote_age_s)}
            if usable:
                pos.last_quotes = {**(pos.last_quotes or {}), **{k: q.as_dict() for k, q in usable.items()}}
            mtm = mark_to_market(st, _last_quotes(pos))
            if mtm is not None:
                pos.unrealized_pnl, pos.last_marked_at = _q2(mtm), now
            out["open"] += 1
            continue
        if pos.trading_date < today:
            plan = forced_exit(st, {**_last_quotes(pos)}, RECOVERY_CLOSE, exit_params(config, pos.trading_date))
            if plan is None:
                if "NO_QUOTE_FOR_RECOVERY" not in pos.flags:
                    pos.flags = [*pos.flags, "NO_QUOTE_FOR_RECOVERY"]
                    _event(db, "PAPER_RECOVERY_BLOCKED", "ERROR", "open paper position from an earlier day has no "
                           "quote to close on", {"position_id": str(pos.id)})
                continue
            plan = ExitPlan(plan.reason, plan.fills, (LAST_QUOTE_CLOSE,))
            close_position(db, pos, plan, config, now)
            _event(db, "PAPER_RECOVERY_CLOSE", "WARN", "paper position from an earlier day closed on its last quote",
                   {"position_id": str(pos.id), "trading_date": pos.trading_date.isoformat()})
            out["closed"].append({"id": str(pos.id), "reason": RECOVERY_CLOSE})
            continue
        _trail(db, pos, ctx_cache, today)
        st = state_of(pos)
        p = exit_params(config, pos.trading_date)
        plan = check_exit(st, fresh, now, p, _last_quotes(pos))
        if plan is not None:
            close_position(db, pos, plan, config, now)
            out["closed"].append({"id": str(pos.id), "reason": plan.reason})
            continue
        usable = {k: q for k, q in fresh.items() if q.fresh(now, p.max_quote_age_s)}
        if usable:
            pos.last_quotes = {**(pos.last_quotes or {}), **{k: q.as_dict() for k, q in usable.items()}}
        mtm = mark_to_market(st, _last_quotes(pos))
        if mtm is not None:
            pos.unrealized_pnl, pos.last_marked_at = _q2(mtm), now
        if len(usable) < len(st.legs):
            out["stale"].append(str(pos.id))
        out["open"] += 1
    touched_days |= {(today, a) for a in db.scalars(select(DailyRiskState.strategy_id).where(
        DailyRiskState.trading_date == today)).all()}
    for d, account in sorted(touched_days):
        row = db.get(DailyRiskState, (d, account))
        if row is not None:
            opens = db.scalars(select(PaperPosition.unrealized_pnl).where(
                PaperPosition.trading_date == d, PaperPosition.account == account,
                PaperPosition.status == "OPEN")).all()
            row.unrealized_pnl = _q2(sum((Decimal(x) for x in opens), Decimal(0)))
        _persist_locks(db, d, account, config)
    db.flush()
    return out


# ---- controls ----------------------------------------------------------------------------------------------
def set_paused(db: Session, paused: bool, actor: str) -> AppConfig:
    values = {"paper_paused": paused} | ({} if paused else {"paper_trading_enabled": True})
    _, config = update_section(db, "execution", values, actor)
    d = now_utc().astimezone(IST).date()
    if paused:
        A.queue(db, f"{d}|{A.PAPER_PAUSED}|{now_utc():%H%M%S}", A.PAPER_PAUSED, d,
                f"{A.PAPER_LABEL}\nPaper trading paused by {actor}. No new paper entries until resumed.")
    return config


def close_now(db: Session, pos: PaperPosition, fetch: QuoteFetcher | None, reason: str, now: datetime,
              config: AppConfig, allow_last_quote: bool) -> bool:
    """Close one position on a fresh quote (or its last quote when allowed, flagged). False if impossible."""
    st = state_of(pos)
    p = exit_params(config, pos.trading_date)
    quotes, _ = fetch_quotes(fetch, pos.legs, now)
    fresh = {k: q for k, q in quotes.items() if q.fresh(now, p.max_quote_age_s)}
    plan = forced_exit(st, fresh, reason, p)
    if plan is None and allow_last_quote:
        plan = forced_exit(st, _last_quotes(pos), reason, p)
        if plan is not None:
            plan = ExitPlan(plan.reason, plan.fills, (LAST_QUOTE_CLOSE,))
    if plan is None:
        return False
    close_position(db, pos, plan, config, now)
    return True


def emergency_stop(db: Session, fetch: QuoteFetcher | None, actor: str, now: datetime | None = None) -> dict:
    """Pause paper trading and close every open position now (spec §13 global emergency pause)."""
    now = now or now_utc()
    config = set_paused(db, True, actor)
    closed, left = [], []
    for pos in db.scalars(select(PaperPosition).where(PaperPosition.status == "OPEN")).all():
        if close_now(db, pos, fetch, "EMERGENCY_STOP", now, config, allow_last_quote=True):
            closed.append(str(pos.id))
        else:
            left.append(str(pos.id))
    db.flush()
    return {"closed": closed, "still_open": left}


def position_dict(p: PaperPosition, detail: bool = False, db: Session | None = None) -> dict:
    def s(x):
        return None if x is None else str(x)

    out = {"id": str(p.id), "trading_date": p.trading_date.isoformat(), "underlying": p.underlying,
           "strategy_ids": p.strategy_ids, "account": p.account, "direction": p.direction,
           "structure": p.structure, "mode": p.mode,
           "status": p.status, "expiry": p.expiry.isoformat(), "lots": p.lots, "quantity": p.quantity,
           "legs": p.legs, "stop_premium": s(p.stop_premium), "target_premium": s(p.target_premium),
           "planned_risk": s(p.planned_risk), "capital": s(p.capital), "opened_at": p.opened_at.isoformat(),
           "closed_at": p.closed_at.isoformat() if p.closed_at else None, "exit_reason": p.exit_reason,
           "unrealized_pnl": s(p.unrealized_pnl), "last_quotes": p.last_quotes,
           "last_marked_at": p.last_marked_at.isoformat() if p.last_marked_at else None,
           "gross_pnl": s(p.gross_pnl), "charges": s(p.charges), "net_pnl": s(p.net_pnl), "overrun": s(p.overrun),
           "flags": p.flags, "signal_id": str(p.signal_id) if p.signal_id else None,
           "cycle_id": str(p.cycle_id) if p.cycle_id else None, "spot_stop": (p.payload or {}).get("spot_stop"),
           "trail": (p.payload or {}).get("trail", [])}
    if detail and db is not None:
        orders = db.scalars(select(PaperOrder).where(PaperOrder.position_id == p.id)
                            .order_by(PaperOrder.created_at)).all()
        fills = {f.order_id: f for f in db.scalars(select(PaperFill).where(
            PaperFill.order_id.in_([o.id for o in orders])))} if orders else {}
        out["orders"] = [{"id": str(o.id), "intent": o.intent, "reason": o.reason, "contract_key": o.contract_key,
                          "symbol": o.provider_symbol, "side": o.side, "quantity": o.quantity, "status": o.status,
                          "created_at": o.created_at.isoformat(),
                          "fill": None if o.id not in fills else {
                              "price": s(fills[o.id].price), "bid": s(fills[o.id].bid), "ask": s(fills[o.id].ask),
                              "quote_ts": fills[o.id].quote_ts.isoformat() if fills[o.id].quote_ts else None,
                              "slippage_ticks": fills[o.id].slippage_ticks, "flags": fills[o.id].flags}}
                         for o in orders]
        out["payload"] = p.payload
    return out


__all__ = ["open_position", "monitor", "close_position", "emergency_stop", "set_paused", "close_now",
           "fyers_quote_fetcher", "parse_quotes", "position_dict", "paper_active"]

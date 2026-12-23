"""Premium-breakout strategies in paper trading (spec §10.6, §13.2). Runs inside the paper monitor (every few
seconds); every decision uses only the strategy's own settings and live quotes.

A cycle per enabled strategy and trading day:
1. Selection, once, at the selection time: the option chain of the strategy's expiry (an expiry-day contract is
   skipped when the strategy says so); each side freezes the contract whose last traded price is inside the band
   and nearest the target (the backtest's rule, `app.backtest.btst.select`). A worker that reaches the selection
   time more than SELECTION_GRACE late records the day as missed: a later price is never used as the 09:20 one.
2. Entry: when a frozen contract's last traded price reaches the trigger, it is bought at the ask plus the entry
   slippage. The stop is the stop multiplier times that fill. Sizing, the trade limit and the stop-a-day limit are
   the strategy's own. These trades do not count against the Settings trade limit of the index strategies.
3. Exits are taken by the paper monitor (`app.paper.service.monitor`): stop on the bid; intraday positions close
   at the strategy's square-off; overnight positions close at the exit time of the next live session.

A session is live when the market is in its regular hours and the data feed is live (a holiday has no ticks).
Paper only: nothing here calls a broker order or transaction endpoint.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.btst import Quote as SelQuote
from app.backtest.btst import select as select_side
from app.core.clock import IST
from app.db.models import CustomStrategyVersion, DailyRiskState, PaperFill, PaperOrder, PaperPosition, PremiumCycle
from app.options.chain import parse_fyers_chain, select_expiry
from app.options.setups import tick_down, tick_up
from app.paper import alerts as A
from app.paper.engine import Quote
from app.settings.schema import AppConfig
from app.strategies.custom import PremiumBreakout, parse_definition

KIND = "premium_breakout"
SELECTION_GRACE = timedelta(minutes=2)
CHAIN_STRIKES = 40  # strikes each side of the money: wide enough for a premium band well out of the money
TWO = Decimal("0.01")

ChainFetcher = Callable[[str, date, int], dict]
QuoteFetcher = Callable[[list[str]], dict]

# side states and reasons
WAITING, OPEN, DONE = "WAITING", "OPEN", "DONE"
SELECTION_MISSED = "SELECTION_MISSED"
PAPER_INACTIVE = "PAPER_INACTIVE"
NO_EXPIRY = "NO_EXPIRY"
ENTRY_NOT_TRIGGERED = "ENTRY_NOT_TRIGGERED"
DAY_STOP_LIMIT = "DAY_STOP_LIMIT"
TRADE_LIMIT_REACHED = "TRADE_LIMIT_REACHED"
RISK_BUDGET_TOO_SMALL = "RISK_BUDGET_TOO_SMALL"
CAPITAL_EXCEEDED = "CAPITAL_EXCEEDED"


def _ist(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=IST)


def _q2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(TWO)


# ---- pure rules ----------------------------------------------------------------------------------------------
def entry_window(d: PremiumBreakout, cycle_day: date, now: datetime, square_off: time) -> str:
    """OPEN (an untriggered entry may fill now), LATER (not yet) or CLOSED (the entry expired)."""
    local = now.astimezone(IST)
    sel = _ist(cycle_day, d.selection_time)
    if local < sel:
        return "LATER"
    if local.date() == cycle_day:
        end = _ist(cycle_day, d.entry_until)
        if d.policy.holding == "INTRADAY":
            end = min(end, _ist(cycle_day, d.policy.square_off or square_off))
        if local < end:
            return "OPEN"
        return "LATER" if d.entry_validity == "UNTIL_EXIT" else "CLOSED"
    if d.entry_validity == "UNTIL_EXIT":
        return "OPEN" if local < _ist(local.date(), d.policy.exit_next_day_at) else "CLOSED"
    return "CLOSED"


def size(d: PremiumBreakout, price: Decimal, stop: Decimal, lot: int, available: Decimal) -> tuple[int, str | None]:
    """Lots for an entry at `price` with `stop`: the strategy's fixed lots, or its risk budget over the risk per lot
    (at most `policy.lots`). Then the premium must fit the capital available."""
    pol = d.policy
    if pol.sizing == "RISK_BUDGET":
        per_lot = (price - stop) * lot
        lots = min(int(Decimal(pol.risk_budget_inr) / per_lot), pol.lots) if per_lot > 0 else 0
        if lots < 1:
            return 0, RISK_BUDGET_TOO_SMALL
    else:
        lots = pol.lots
    if price * lots * lot > available:
        return 0, CAPITAL_EXCEEDED
    return lots, None


def stop_for(d: PremiumBreakout, fill: Decimal, tick: Decimal) -> Decimal:
    return _q2(tick_down(fill * d.stop_multiplier, tick))


def exit_due_at(payload: dict, trading_date: date, today: date, square_off: time) -> datetime | None:
    """When a premium-breakout position must be closed, seen from `today` (a live session): intraday at its
    square-off on its own day; overnight at the exit time of the first live session after its day."""
    pol = payload.get("policy") or {}
    if pol.get("holding") == "OVERNIGHT":
        if today <= trading_date:
            return None
        return _ist(today, time.fromisoformat(pol.get("exit_next_day_at") or "09:25"))
    sq = pol.get("square_off")
    return _ist(trading_date, time.fromisoformat(sq) if sq else square_off)


# ---- quotes --------------------------------------------------------------------------------------------------
def _px(x) -> Decimal | None:
    if x in (None, ""):
        return None
    v = Decimal(str(x))
    return v if v > 0 else None


def ltp_quotes(fetch: QuoteFetcher, symbols: list[str]) -> dict[str, tuple[Decimal | None, Decimal | None,
                                                                         Decimal | None]]:
    """symbol -> (last traded price, bid, ask) from FYERS `/data/quotes`. A zero or missing value is missing."""
    out = {}
    for i in range(0, len(symbols), 50):
        payload = fetch(symbols[i:i + 50])
        if payload.get("s") != "ok":
            continue
        for item in payload.get("d") or []:
            v = item.get("v") or {}
            if item.get("s") == "ok":
                out[item.get("n")] = (_px(v.get("lp")), _px(v.get("bid")), _px(v.get("ask")))
    return out


# ---- cycles --------------------------------------------------------------------------------------------------
def strategies(db: Session, config: AppConfig) -> list[tuple[CustomStrategyVersion, PremiumBreakout]]:
    """Enabled premium-breakout versions; each version (C002, C002v2, ...) runs as a strategy of its own."""
    from app.strategies.registry import live_versions

    enabled = set(config.strategies.enabled)
    return [(v, parse_definition(v.definition)) for v in live_versions(db, KIND) if v.id in enabled]


def _side_dict(sel, info=None, trigger=None) -> dict:
    q = sel.quote
    base = {"candidates": sel.candidates, "eligible": sel.eligible}
    if q is None or info is None:
        return base | {"state": DONE, "reason": sel.reason}
    return base | {"state": WAITING, "reason": None, "contract_key": info.contract_key,
                   "symbol": info.provider_symbol, "strike": str(info.strike), "lot_size": info.lot_size,
                   "tick": str(info.tick_size), "premium": str(q.premium), "trigger": str(trigger),
                   "position_id": None}


def select_cycle(db: Session, row: CustomStrategyVersion, d: PremiumBreakout, today: date, now: datetime,
                 fetch_chain: ChainFetcher) -> PremiumCycle:
    """Freeze each side's contract from the live option chain (raises if the chain cannot be read)."""
    from app.options.service import contracts_for, listed_expiries

    cyc = PremiumCycle(strategy_id=row.id, strategy_version=row.version, trading_date=today,
                       underlying=d.underlying, status="ACTIVE", definition=row.definition, sides={}, reasons=[],
                       selected_at=now, updated_at=now)
    expiry = select_expiry(listed_expiries(db, d.underlying, today), today, d.expiry_min_days())
    if expiry is None:
        cyc.status, cyc.reasons = "NO_TRADE", [NO_EXPIRY]
        return cyc
    chain = parse_fyers_chain(fetch_chain(d.underlying, expiry, CHAIN_STRIKES), contracts_for(db, d.underlying, expiry),
                              d.underlying, expiry, now)
    by_key = {(q.contract.strike, q.contract.option_type): q for q in chain.quotes}
    quotes = [SelQuote(q.contract.strike, q.contract.option_type, q.ltp, now, int(q.volume or 0), q.oi)
              for q in chain.quotes if q.ltp is not None]
    cyc.expiry = expiry
    sides = {}
    for s in d.sides:
        sel = select_side(quotes, s, d)
        if sel.quote is None:
            sides[s] = _side_dict(sel)
            continue
        oq = by_key[(sel.quote.strike, s)]
        sides[s] = _side_dict(sel, oq.contract, sel.quote.premium * d.entry_multiplier) | {
            "bid": None if oq.bid is None else str(oq.bid), "ask": None if oq.ask is None else str(oq.ask),
            "spot": str(chain.spot)}
    cyc.sides = sides
    if all(v["state"] == DONE for v in sides.values()):
        cyc.status = "NO_TRADE"
        cyc.reasons = sorted({v["reason"] for v in sides.values()})
    return cyc


def _stops(db: Session, cyc: PremiumCycle) -> dict[str, int]:
    rows = db.scalars(select(PaperPosition).where(PaperPosition.cycle_id == cyc.id)).all()
    out = {"ALL": 0, "CE": 0, "PE": 0}
    for p in rows:
        if p.status == "CLOSED" and p.exit_reason == "STOP":
            side = (p.payload or {}).get("side")
            out["ALL"] += 1
            out[side] = out.get(side, 0) + 1
    return out


def _open_position(db: Session, cyc: PremiumCycle, d: PremiumBreakout, side: str, sd: dict, ltp: Decimal,
                   bid: Decimal | None, ask: Decimal, lots: int, fill: Decimal, stop: Decimal, config: AppConfig,
                   now: datetime) -> PaperPosition:
    lot = int(sd["lot_size"])
    qty = lots * lot
    leg = {"contract_key": sd["contract_key"], "symbol": sd["symbol"], "side": "BUY", "strike": sd["strike"],
           "option_type": side, "tick": sd["tick"], "entry": str(fill)}
    planned = _q2((fill - stop) * qty)
    capital = _q2(fill * qty)
    pos = PaperPosition(
        trading_date=cyc.trading_date, cycle_id=cyc.id, account=cyc.strategy_id, underlying=cyc.underlying,
        strategy_ids=[cyc.strategy_id],
        direction="LONG" if side == "CE" else "SHORT", structure="LONG_" + side, mode="BUY_OPTIONS", status="OPEN",
        expiry=cyc.expiry, lots=lots, lot_size=lot, quantity=qty, legs=[leg], stop_premium=stop, target_premium=None,
        planned_risk=planned, capital=capital, opened_at=now, unrealized_pnl=0, flags=[],
        last_quotes={sd["contract_key"]: Quote(bid, ask, now).as_dict()},
        payload={"kind": KIND, "cycle_id": str(cyc.id), "side": side, "policy": d.policy.model_dump(mode="json"),
                 "selection_premium": sd["premium"], "trigger": sd["trigger"], "ltp_at_trigger": str(ltp),
                 "stop_multiplier": str(d.stop_multiplier), "target_exit": False,
                 "settings_exit": config.execution.model_dump(), "trigger_model": "OPTION_PREMIUM"})
    db.add(pos)
    db.flush()
    order = PaperOrder(position_id=pos.id, trading_date=cyc.trading_date, intent="ENTRY", reason="PREMIUM_BREAKOUT",
                       contract_key=sd["contract_key"], provider_symbol=sd["symbol"], side="BUY", quantity=qty,
                       status="FILLED", created_at=now)
    db.add(order)
    db.flush()
    db.add(PaperFill(order_id=order.id, contract_key=sd["contract_key"], side="BUY", quantity=qty, price=fill,
                     bid=bid, ask=ask, quote_ts=now, slippage_ticks=config.options.entry_slippage_ticks, ts=now,
                     flags=[] if now.astimezone(IST).date() == cyc.trading_date else ["ENTRY_NEXT_SESSION"]))
    row = db.get(DailyRiskState, (cyc.trading_date, cyc.strategy_id))  # the strategy's own account (v1.11)
    row.opened_trades += 1
    row.open_risk = _q2(Decimal(row.open_risk) + planned)
    row.capital_in_use = _q2(Decimal(row.capital_in_use) + capital)
    A.queue(db, f"{pos.id}|ENTRY", A.PAPER_ENTRY, cyc.trading_date,
            A.entry_message(pos) + f"\n{cyc.strategy_id} premium breakout: {side} frozen at {sd['premium']}, "
            f"trigger {sd['trigger']} reached (last {ltp}); stop {stop}.", {"position_id": str(pos.id)})
    return pos


def manage_cycle(db: Session, cyc: PremiumCycle, fetch_quotes: QuoteFetcher | None, now: datetime, live: bool,
                 active: bool, config: AppConfig) -> dict:
    """Entries and expiries for one active cycle. Returns what happened."""
    from app.options.service import day_risk

    d = parse_definition(cyc.definition)
    h, m = map(int, config.market.square_off_time.split(":"))
    window = entry_window(d, cyc.trading_date, now, time(h, m))
    stops = _stops(db, cyc)
    sides = {k: dict(v) for k, v in cyc.sides.items()}
    out: dict = {"entered": [], "expired": []}

    def locked(side: str) -> bool:
        return stops["ALL" if d.stop_scope == "STRATEGY" else side] >= d.max_stops_per_day

    waiting = [s for s, v in sides.items() if v["state"] == WAITING]
    for s in waiting:
        reason = DAY_STOP_LIMIT if locked(s) else ENTRY_NOT_TRIGGERED if window == "CLOSED" else None
        if reason:
            sides[s] |= {"state": DONE, "reason": reason}
            out["expired"].append((s, reason))
    waiting = [s for s, v in sides.items() if v["state"] == WAITING]
    if waiting and window == "OPEN" and live and active and fetch_quotes is not None:
        q = ltp_quotes(fetch_quotes, [sides[s]["symbol"] for s in waiting])
        trades = sum(1 for v in sides.values() if v.get("position_id"))
        max_trades = config.strategies.account(cyc.strategy_id).max_trades_per_day
        for s in waiting:
            sd = sides[s]
            ltp, bid, ask = q.get(sd["symbol"], (None, None, None))
            if ltp is None or ask is None or ltp < Decimal(sd["trigger"]):
                continue
            if trades >= max_trades:
                sides[s] |= {"state": DONE, "reason": TRADE_LIMIT_REACHED}
                continue
            tick = Decimal(sd["tick"])
            fill = _q2(tick_up(ask + config.options.entry_slippage_ticks * tick, tick))
            stop = stop_for(d, fill, tick)
            day = day_risk(db, cyc.trading_date, config, cyc.strategy_id)
            lots, why = size(d, fill, stop, int(sd["lot_size"]), day.start_capital - day.capital_in_use)
            if why:
                sides[s] |= {"state": DONE, "reason": why, "ltp_at_trigger": str(ltp), "ask_at_trigger": str(ask)}
                continue
            pos = _open_position(db, cyc, d, s, sd, ltp, bid, ask, lots, fill, stop, config, now)
            sides[s] |= {"state": OPEN, "position_id": str(pos.id), "entered_at": now.isoformat(),
                         "fill": str(fill), "stop": str(stop)}
            trades += 1
            out["entered"].append(s)
    # positions that closed since the last pass
    for s, v in sides.items():
        if v["state"] == OPEN and v.get("position_id"):
            p = db.get(PaperPosition, uuid.UUID(v["position_id"]))
            if p is not None and p.status == "CLOSED":
                sides[s] |= {"state": DONE, "reason": p.exit_reason, "net_pnl": str(p.net_pnl)}
    if sides != cyc.sides:
        cyc.sides, cyc.updated_at = sides, now
    if all(v["state"] == DONE for v in sides.values()):
        cyc.status, cyc.updated_at = "DONE", now
    return out


def run(db: Session, fetch_chain: ChainFetcher | None, fetch_quotes: QuoteFetcher | None, now: datetime,
        config: AppConfig, live: bool, active: bool) -> dict:
    """One pass for every enabled premium-breakout strategy: select at the selection time, then manage the active
    cycles (today's and any carried from earlier days). Idempotent."""
    from app.options.service import day_risk

    today = now.astimezone(IST).date()
    out: dict = {"selected": [], "missed": [], "cycles": {}}
    if live:
        for row, d in strategies(db, config):
            sel_dt = _ist(today, d.selection_time)
            if now < sel_dt or db.scalar(select(PremiumCycle.id).where(
                    PremiumCycle.strategy_id == row.id, PremiumCycle.trading_date == today)) is not None:
                continue
            day_risk(db, today, config, row.id)
            reason = None
            if not active:
                reason = PAPER_INACTIVE
            elif now > sel_dt + SELECTION_GRACE:
                reason = SELECTION_MISSED
            if reason is None and fetch_chain is not None:
                try:
                    cyc = select_cycle(db, row, d, today, now, fetch_chain)
                except Exception as exc:  # noqa: BLE001 - retried next pass until the grace period ends
                    out["missed"].append({"strategy": row.id, "error": str(exc)[:200]})
                    continue
            elif reason is None:
                continue  # FYERS not connected: retried until the grace period ends
            else:
                cyc = PremiumCycle(strategy_id=row.id, strategy_version=row.version, trading_date=today,
                                   underlying=d.underlying, status="NO_TRADE", definition=row.definition, sides={},
                                   reasons=[reason], updated_at=now)
                out["missed"].append({"strategy": row.id, "reason": reason})
            db.add(cyc)
            db.flush()
            out["selected"].append(row.id)
            A.queue(db, f"{cyc.id}|SELECTION", A.SETUP_APPROVED, today, selection_message(cyc),
                    {"cycle_id": str(cyc.id)})
    for cyc in db.scalars(select(PremiumCycle).where(PremiumCycle.status == "ACTIVE")
                          .order_by(PremiumCycle.trading_date)).all():
        if (cyc.definition or {}).get("kind") == "option_legs":  # app.paper.legs
            continue
        out["cycles"][f"{cyc.strategy_id}@{cyc.trading_date}"] = manage_cycle(db, cyc, fetch_quotes, now, live,
                                                                              active, config)
    db.flush()
    return out


def selection_message(cyc: PremiumCycle) -> str:
    head = f"{A.PAPER_LABEL}\n{cyc.strategy_id} premium breakout {cyc.underlying} {cyc.trading_date}"
    if cyc.status == "NO_TRADE" and not cyc.sides:
        return f"{head}: no selection ({', '.join(cyc.reasons).replace('_', ' ').lower()})."
    lines = [f"{head}, expiry {cyc.expiry}:"]
    for s, v in sorted(cyc.sides.items()):
        if v["state"] == DONE:
            lines.append(f"{s}: none ({(v.get('reason') or '').replace('_', ' ').lower()})")
        else:
            lines.append(f"{s}: {v['symbol']} at {v['premium']}, buy at {v['trigger']}")
    return "\n".join(lines)


def cycle_dict(c: PremiumCycle) -> dict:
    return {"id": str(c.id), "kind": (c.definition or {}).get("kind") or KIND,
            "strategy_id": c.strategy_id, "strategy_version": c.strategy_version,
            "trading_date": c.trading_date.isoformat(), "underlying": c.underlying,
            "expiry": c.expiry.isoformat() if c.expiry else None, "status": c.status, "sides": c.sides,
            "reasons": c.reasons, "selected_at": c.selected_at.isoformat() if c.selected_at else None,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None}

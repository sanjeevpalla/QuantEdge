"""Multi-leg option strategies in paper trading (spec §10.7, §13.2). Runs inside the paper monitor every few seconds
and uses only the strategy's own settings and live quotes (`app.options.legs` holds the rules shared with the
backtest).

A cycle per enabled strategy and trading day (a `premium_cycles` row whose definition has kind `option_legs`;
`sides` holds one entry per leg, "L1", "L2", ..., and "OVERALL"):
1. Selection, once, at the entry time: each leg's expiry from the listed expiries, its contract from that expiry's
   live option chain, its premium then. A worker that reaches the entry time more than SELECTION_GRACE late records
   the day as missed. If a leg has no contract, no leg trades, unless every leg has its own simple momentum.
2. Entry: legs without momentum enter together at the entry time (one trade); legs with simple momentum enter on
   their own when their last traded price moves by the set amount (one trade each); with overall momentum all legs
   enter together when their combined last traded price moves by it. A buy fills at the ask plus the entry
   slippage, a sell at the bid less it. Each leg is a paper position of its own in the strategy's account.
3. Exits: a leg's target or stop on its closing price (bid for a bought leg, ask for a sold one); the overall stop
   loss or target on the combined P&L of the entered legs; the time exit at the exit time (BTST/STBT: of the next
   live session). With no fresh quote then, the last quote is used after `last_quote_close_after_minutes`, flagged.

The paper monitor (`app.paper.service.monitor`) leaves these positions to this module. Paper only: nothing here
calls a broker order or transaction endpoint.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import IST
from app.db.models import (
    CustomStrategyVersion,
    DailyRiskState,
    Instrument,
    PaperFill,
    PaperOrder,
    PaperPosition,
    PremiumCycle,
)
from app.options import legs as R
from app.options.chain import parse_fyers_chain
from app.options.setups import tick_down, tick_up
from app.paper import alerts as A
from app.paper.engine import LAST_QUOTE_CLOSE, ExitFill, ExitPlan, Quote, close_side, exit_price
from app.paper.premium import ltp_quotes
from app.settings.schema import AppConfig
from app.strategies.custom import parse_definition
from app.strategies.option_legs import OptionLegs

KIND = "option_legs"
SELECTION_GRACE = timedelta(minutes=2)
CHAIN_STRIKES = 40
TWO = Decimal("0.01")
SESSION_END = time(15, 30)
WAITING, OPEN, DONE = "WAITING", "OPEN", "DONE"
SELECTION_MISSED = "SELECTION_MISSED"
PAPER_INACTIVE = "PAPER_INACTIVE"

ChainFetcher = Callable[[str, date, int], dict]
QuoteFetcher = Callable[[list[str]], dict]


def _q2(x: Decimal) -> Decimal:
    return Decimal(x).quantize(TWO)


def _ist(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=IST)


def _s(x) -> str | None:
    return None if x is None else str(x)


def _d(x) -> Decimal | None:
    return None if x in (None, "") else Decimal(str(x))


def strategies(db: Session, config: AppConfig) -> list[tuple[CustomStrategyVersion, OptionLegs]]:
    from app.strategies.registry import live_versions

    enabled = set(config.strategies.enabled)
    return [(v, parse_definition(v.definition)) for v in live_versions(db, KIND) if v.id in enabled]


def leg_keys(sides: dict) -> list[str]:
    return sorted((k for k in sides if k.startswith("L")), key=lambda k: int(k[1:]))


# ---- selection ---------------------------------------------------------------------------------------------------
def _monthly_flags(db: Session, und: str, today: date) -> set[date]:
    return set(db.scalars(select(Instrument.expiry).where(
        Instrument.underlying == und, Instrument.instrument_type == "FUT", Instrument.expiry >= today)))


def select_cycle(db: Session, row: CustomStrategyVersion, d: OptionLegs, today: date, now: datetime,
                 fetch_chain: ChainFetcher) -> PremiumCycle:
    """Freeze every leg's contract and entry-time premium from the live option chains (raises if a chain cannot be
    read, retried until the grace period ends)."""
    from app.options.service import contracts_for, listed_expiries

    cyc = PremiumCycle(strategy_id=row.id, strategy_version=row.version, trading_date=today, underlying=d.underlying,
                       status="ACTIVE", definition=row.definition, sides={}, reasons=[], selected_at=now,
                       updated_at=now)
    listed = listed_expiries(db, d.underlying, today)
    flags = _monthly_flags(db, d.underlying, today)
    expiries = {i: R.resolve_expiry(leg.expiry, listed, today, d.overnight, flags) for i, leg in enumerate(d.legs)}
    chains = {}
    for e in sorted({e for e in expiries.values() if e is not None}):
        chains[e] = parse_fyers_chain(fetch_chain(d.underlying, e, CHAIN_STRIKES),
                                      contracts_for(db, d.underlying, e), d.underlying, e, now)
    sides: dict = {}
    spot = next((c.spot for c in chains.values() if c.spot is not None), None)
    for i, leg in enumerate(d.legs):
        base = {"n": i + 1, "position": leg.position, "option_type": leg.option_type, "lots": leg.lots,
                "expiry_kind": leg.expiry, "position_id": None}
        e = expiries[i]
        if e is None:
            sides[f"L{i + 1}"] = base | {"state": DONE, "reason": R.NO_EXPIRY}
            continue
        chain = chains[e]
        by_strike = {q.contract.strike: q for q in chain.quotes if q.contract.option_type == leg.option_type}
        strikes = sorted(by_strike)
        priced = [R.Priced(q.contract.strike, leg.option_type, q.ltp, int(q.volume or 0), q.oi)
                  for q in by_strike.values() if q.ltp is not None]
        pick = R.pick_strike(leg.strike, leg.option_type, strikes, chain.spot or spot, priced)
        oq = by_strike.get(pick.strike) if pick.strike is not None else None
        if pick.reason or oq is None or oq.ltp is None:
            sides[f"L{i + 1}"] = base | {"state": DONE, "expiry": e.isoformat(),
                                         "reason": pick.reason or R.NO_OPTION_DATA, "candidates": pick.candidates}
            continue
        c = oq.contract
        trigger = R.momentum_level(leg.momentum, oq.ltp) if leg.momentum else None
        sides[f"L{i + 1}"] = base | {
            "state": WAITING, "reason": None, "expiry": e.isoformat(), "contract_key": c.contract_key,
            "symbol": c.provider_symbol, "strike": str(c.strike), "lot_size": c.lot_size, "tick": str(c.tick_size),
            "premium": str(oq.ltp), "bid": _s(oq.bid), "ask": _s(oq.ask), "candidates": pick.candidates,
            "trigger": _s(trigger.quantize(TWO)) if trigger is not None else None,
            "momentum": leg.momentum.model_dump(mode="json") if leg.momentum else None}
    independent = all(leg.momentum for leg in d.legs)
    missing = [k for k, v in sides.items() if v["state"] == DONE]
    if missing and not independent:
        for k, v in sides.items():
            if v["state"] == WAITING:
                sides[k] = v | {"state": DONE, "reason": R.LEG_NOT_SELECTED}
    overall: dict = {"spot": _s(spot), "trades": 0, "exit": None}
    if d.overall_momentum and all(v["state"] == WAITING for v in sides.values()):
        total = sum((Decimal(v["premium"]) for v in sides.values()), Decimal(0))
        overall |= {"premium": str(total), "trigger": str(_q2(R.momentum_level(d.overall_momentum, total)))}
    sides["OVERALL"] = overall
    cyc.expiry = min((e for e in expiries.values() if e is not None), default=None)
    cyc.sides = sides
    if all(sides[k]["state"] == DONE for k in leg_keys(sides)):
        cyc.status = "NO_TRADE"
        cyc.reasons = sorted({sides[k]["reason"] for k in leg_keys(sides)})
    return cyc


# ---- positions ---------------------------------------------------------------------------------------------------
def _entry_fill(sd: dict, bid: Decimal | None, ask: Decimal | None, slip: int) -> Decimal | None:
    tick = Decimal(sd["tick"])
    if sd["position"] == "BUY":
        return None if ask is None else _q2(tick_up(ask + slip * tick, tick))
    return None if bid is None else _q2(max(tick_down(bid - slip * tick, tick), tick))


def _direction(sd: dict) -> str:
    bullish = (sd["position"] == "BUY") == (sd["option_type"] == "CE")
    return "LONG" if bullish else "SHORT"


def _open(db: Session, cyc: PremiumCycle, d: OptionLegs, key: str, sd: dict, fill: Decimal, bid, ask,
          lb: R.LegBook, target, stop, config: AppConfig, now: datetime) -> PaperPosition:
    lot = int(sd["lot_size"])
    qty = sd["lots"] * lot
    side = sd["position"]
    leg = {"contract_key": sd["contract_key"], "symbol": sd["symbol"], "side": side, "strike": sd["strike"],
           "option_type": sd["option_type"], "tick": sd["tick"], "entry": str(fill)}
    pos = PaperPosition(
        trading_date=cyc.trading_date, cycle_id=cyc.id, account=cyc.strategy_id, underlying=cyc.underlying,
        strategy_ids=[cyc.strategy_id], direction=_direction(sd),
        structure=("LONG_" if side == "BUY" else "SHORT_") + sd["option_type"],
        mode="LEG_BUY" if side == "BUY" else "LEG_SELL", status="OPEN", expiry=date.fromisoformat(sd["expiry"]),
        lots=sd["lots"], lot_size=lot, quantity=qty, legs=[leg], stop_premium=stop, target_premium=target,
        planned_risk=_q2(lb.risk), capital=_q2(lb.capital), opened_at=now, unrealized_pnl=0, flags=[],
        last_quotes={sd["contract_key"]: Quote(bid, ask, now).as_dict()},
        payload={"kind": KIND, "cycle_id": str(cyc.id), "leg": key, "strategy_type": d.strategy_type,
                 "selection_premium": sd["premium"], "trigger": sd.get("trigger"), "target_exit": False,
                 "settings_exit": config.execution.model_dump(), "trigger_model": "OPTION_PREMIUM"})
    db.add(pos)
    db.flush()
    order = PaperOrder(position_id=pos.id, trading_date=cyc.trading_date, intent="ENTRY", reason="OPTION_LEGS",
                       contract_key=sd["contract_key"], provider_symbol=sd["symbol"], side=side, quantity=qty,
                       status="FILLED", created_at=now)
    db.add(order)
    db.flush()
    db.add(PaperFill(order_id=order.id, contract_key=sd["contract_key"], side=side, quantity=qty, price=fill,
                     bid=bid, ask=ask, quote_ts=now, slippage_ticks=config.options.entry_slippage_ticks, ts=now,
                     flags=[]))
    row = db.get(DailyRiskState, (cyc.trading_date, cyc.strategy_id))
    row.open_risk = _q2(Decimal(row.open_risk) + lb.risk)
    row.capital_in_use = _q2(Decimal(row.capital_in_use) + lb.capital)
    A.queue(db, f"{pos.id}|ENTRY", A.PAPER_ENTRY, cyc.trading_date,
            A.entry_message(pos) + f"\n{cyc.strategy_id} leg {sd['n']}" +
            (f": target {target}" if target else "") + (f", stop {stop}" if stop else ""),
            {"position_id": str(pos.id)})
    return pos


def _enter(db: Session, cyc: PremiumCycle, d: OptionLegs, sides: dict, keys: list[str], quotes: dict,
           config: AppConfig, now: datetime) -> str | None:
    """Enter `keys` together as one trade. Returns a reason when they cannot be entered (they are then DONE),
    or None when entered; "WAIT" when a quote is missing (tried again on the next pass)."""
    from app.options.service import day_risk

    slip = config.options.entry_slippage_ticks
    fills = {}
    for k in keys:
        _, bid, ask = quotes.get(sides[k]["symbol"], (None, None, None))
        f = _entry_fill(sides[k], bid, ask, slip)
        if f is None:
            return "WAIT"
        fills[k] = (f, bid, ask)
    row = db.get(DailyRiskState, (cyc.trading_date, cyc.strategy_id))
    if row.opened_trades >= config.strategies.account(cyc.strategy_id).max_trades_per_day:
        return R.TRADE_LIMIT_REACHED
    sized, levels = [], {}
    for k in leg_keys(sides):
        sd = sides[k]
        if sd["state"] != OPEN and k not in keys:
            continue
        leg = d.legs[sd["n"] - 1]
        entry = fills[k][0] if k in keys else Decimal(sd["fill"])
        target, stop = R.exit_levels(leg, entry, Decimal(sd["tick"]))
        levels[k] = (target, stop)
        sized.append(R.Sized(sd["n"] - 1, sd["position"], sd["option_type"], date.fromisoformat(sd["expiry"]),
                             Decimal(sd["strike"]), sd["lots"] * int(sd["lot_size"]), entry, stop))
    spot = _d(sides["OVERALL"].get("spot")) or Decimal(0)
    books = R.book(sized, spot)
    need = sum((books[sides[k]["n"] - 1].capital for k in keys), Decimal(0))
    day = day_risk(db, cyc.trading_date, config, cyc.strategy_id)
    if need > day.start_capital - day.capital_in_use:
        return R.CAPITAL_EXCEEDED
    row.opened_trades += 1
    for k in keys:
        f, bid, ask = fills[k]
        target, stop = levels[k]
        pos = _open(db, cyc, d, k, sides[k], f, bid, ask, books[sides[k]["n"] - 1], target, stop, config, now)
        sides[k] = sides[k] | {"state": OPEN, "position_id": str(pos.id), "entered_at": now.isoformat(),
                               "fill": str(f), "target": _s(target), "stop": _s(stop)}
    sides["OVERALL"] = sides["OVERALL"] | {"trades": sides["OVERALL"].get("trades", 0) + 1}
    return None


def _close(db: Session, pos: PaperPosition, reason: str, bid, ask, config: AppConfig, now: datetime,
           flags: tuple[str, ...] = ()) -> None:
    from app.paper.service import close_position, state_of

    leg = state_of(pos).legs[0]
    q = Quote(bid, ask, now)
    px = exit_price(leg, q, config.execution.exit_slippage_ticks)
    close_position(db, pos, ExitPlan(reason, (ExitFill(leg.contract_key, close_side(leg.side), px, q),), flags),
                   config, now)


# ---- management --------------------------------------------------------------------------------------------------
def manage_cycle(db: Session, cyc: PremiumCycle, fetch_quotes: QuoteFetcher | None, now: datetime, live: bool,
                 active: bool, config: AppConfig) -> dict:
    """Entries, exits and marks for one active cycle. Managed only in a live session. Returns what happened."""
    d: OptionLegs = parse_definition(cyc.definition)
    sides = {k: dict(v) for k, v in cyc.sides.items()}
    out: dict = {"entered": [], "closed": [], "expired": []}
    keys = leg_keys(sides)
    positions = {k: db.get(PaperPosition, uuid.UUID(sides[k]["position_id"])) for k in keys
                 if sides[k].get("position_id")}
    # positions closed elsewhere (manual close, emergency stop)
    for k, p in positions.items():
        if sides[k]["state"] == OPEN and p is not None and p.status == "CLOSED":
            sides[k] |= {"state": DONE, "reason": p.exit_reason, "net_pnl": str(p.net_pnl)}

    def expire(reason: str, which=None) -> None:
        for k in which or keys:
            if sides[k]["state"] == WAITING:
                sides[k] |= {"state": DONE, "reason": reason}
                out["expired"].append((k, reason))

    if live:
        today = now.astimezone(IST).date()
        entry_dt = _ist(cyc.trading_date, d.entry_time)
        due_dt = R.due(d, cyc.trading_date, today)
        window_end = _ist(cyc.trading_date, SESSION_END if d.overnight else d.exit_time)
        live_keys = [k for k in keys if sides[k]["state"] in (WAITING, OPEN)]
        quotes = {}
        if live_keys and fetch_quotes is not None:
            try:
                quotes = ltp_quotes(fetch_quotes, sorted({sides[k]["symbol"] for k in live_keys}))
            except Exception as exc:  # noqa: BLE001 - no quote, no decision; retried next pass
                out["error"] = str(exc)[:200]

        def q(k):
            return quotes.get(sides[k]["symbol"], (None, None, None))

        if today > cyc.trading_date or now >= window_end:
            expire(R.ENTRY_NOT_TRIGGERED)
        # ---- time exit
        if due_dt is not None and now >= due_dt:
            expire(R.ENTRY_NOT_TRIGGERED)
            late = now >= due_dt + timedelta(minutes=config.execution.last_quote_close_after_minutes)
            for k in keys:
                p = positions.get(k)
                if sides[k]["state"] != OPEN or p is None or p.status != "OPEN":
                    continue
                _, bid, ask = q(k)
                flags: tuple[str, ...] = ()
                if bid is None or ask is None:
                    if not late:
                        continue
                    last = Quote.from_dict((p.last_quotes or {}).get(sides[k]["contract_key"]) or
                                           {"quote_ts": now.isoformat()})
                    bid, ask, flags = last.bid, last.ask, (LAST_QUOTE_CLOSE,)
                    if bid is None or ask is None:
                        continue
                _close(db, p, R.TIME_EXIT, bid, ask, config, now, flags)
                sides[k] |= {"state": DONE, "reason": R.TIME_EXIT, "net_pnl": str(p.net_pnl)}
                out["closed"].append((k, R.TIME_EXIT))
        else:
            # ---- entries
            waiting = [k for k in keys if sides[k]["state"] == WAITING]
            on_day = today == cyc.trading_date and entry_dt <= now < window_end
            if waiting and on_day and active and fetch_quotes is not None:
                groups: list[list[str]] = []
                if d.overall_momentum:
                    ov = sides["OVERALL"]
                    ltps = [q(k)[0] for k in waiting]
                    if ov.get("trigger") and None not in ltps and R.momentum_hit(
                            d.overall_momentum, Decimal(ov["trigger"]), sum(ltps, Decimal(0))):
                        groups.append(waiting)
                else:
                    plain = [k for k in waiting if not sides[k].get("momentum")]
                    if plain:
                        if now <= entry_dt + SELECTION_GRACE:
                            groups.append(plain)
                        else:
                            expire(R.NO_QUOTE_AT_ENTRY, plain)
                    for k in waiting:
                        m = d.legs[sides[k]["n"] - 1].momentum
                        ltp = q(k)[0]
                        if m and ltp is not None and R.momentum_hit(m, Decimal(sides[k]["trigger"]), ltp):
                            groups.append([k])
                for g in groups:
                    why = _enter(db, cyc, d, sides, g, quotes, config, now)
                    if why is None:
                        out["entered"] += g
                        positions |= {k: db.get(PaperPosition, uuid.UUID(sides[k]["position_id"])) for k in g}
                    elif why != "WAIT":
                        expire(why, g)
            # ---- leg exits
            stopped = False
            for k in keys:
                p = positions.get(k)
                if sides[k]["state"] != OPEN or p is None or p.status != "OPEN":
                    continue
                _, bid, ask = q(k)
                price = bid if sides[k]["position"] == "BUY" else ask
                if bid is None or ask is None:
                    continue
                hit = R.leg_exit_hit(sides[k]["position"], _d(sides[k].get("target")), _d(sides[k].get("stop")),
                                     price)
                if hit:
                    _close(db, p, hit, bid, ask, config, now)
                    sides[k] |= {"state": DONE, "reason": hit, "net_pnl": str(p.net_pnl)}
                    out["closed"].append((k, hit))
                    stopped |= hit == R.STOP
            if stopped and d.stop_cancels_waiting:
                expire(R.CANCELLED_AFTER_STOP)
            # ---- overall exits on the combined P&L of the entered legs
            entered = [k for k in keys if k in positions and positions[k] is not None]
            open_now = [k for k in entered if positions[k].status == "OPEN"]
            if entered and open_now and (d.overall_stop_loss or d.overall_target):
                marks = {}
                for k in open_now:
                    _, bid, ask = q(k)
                    px = bid if sides[k]["position"] == "BUY" else ask
                    if px is None:
                        break
                    marks[k] = px
                if len(marks) == len(open_now):
                    pnl = sum((Decimal(positions[k].gross_pnl or 0) for k in entered if k not in open_now),
                              Decimal(0))
                    pnl += sum((R.leg_pnl(sides[k]["position"], Decimal(sides[k]["fill"]), marks[k],
                                          positions[k].quantity) for k in open_now), Decimal(0))
                    total = sum((Decimal(sides[k]["fill"]) * positions[k].quantity for k in entered), Decimal(0))
                    hit = R.overall_hit(d, pnl, total)
                    if hit:
                        for k in open_now:
                            _, bid, ask = q(k)
                            if bid is None or ask is None:
                                continue
                            _close(db, positions[k], hit, bid, ask, config, now)
                            sides[k] |= {"state": DONE, "reason": hit, "net_pnl": str(positions[k].net_pnl)}
                            out["closed"].append((k, hit))
                        sides["OVERALL"] = sides["OVERALL"] | {"exit": hit, "exit_pnl": str(_q2(pnl))}
                        expire(R.CANCELLED_BY_OVERALL_EXIT)
        # ---- marks
        for k in keys:
            p = positions.get(k)
            if p is None or p.status != "OPEN":
                continue
            _, bid, ask = q(k)
            if bid is not None and ask is not None:
                p.last_quotes = {**(p.last_quotes or {}), sides[k]["contract_key"]: Quote(bid, ask, now).as_dict()}
                px = bid if sides[k]["position"] == "BUY" else ask
                p.unrealized_pnl = _q2(R.leg_pnl(sides[k]["position"], Decimal(sides[k]["fill"]), px, p.quantity))
                p.last_marked_at = now
    for k in keys:  # closed by this pass's exits or elsewhere
        p = positions.get(k)
        if sides[k]["state"] == OPEN and p is not None and p.status == "CLOSED":
            sides[k] |= {"state": DONE, "reason": p.exit_reason, "net_pnl": str(p.net_pnl)}
    if sides != cyc.sides:
        cyc.sides, cyc.updated_at = sides, now
    if all(sides[k]["state"] == DONE for k in keys):
        cyc.status, cyc.updated_at = "DONE", now
    return out


def run(db: Session, fetch_chain: ChainFetcher | None, fetch_quotes: QuoteFetcher | None, now: datetime,
        config: AppConfig, live: bool, active: bool) -> dict:
    """One pass for every enabled multi-leg strategy: select at the entry time, then manage the active cycles
    (today's and any carried overnight). Idempotent."""
    from app.options.service import day_risk

    today = now.astimezone(IST).date()
    out: dict = {"selected": [], "missed": [], "cycles": {}}
    if live:
        for row, d in strategies(db, config):
            sel_dt = _ist(today, d.entry_time)
            if now < sel_dt or db.scalar(select(PremiumCycle.id).where(
                    PremiumCycle.strategy_id == row.id, PremiumCycle.trading_date == today)) is not None:
                continue
            day_risk(db, today, config, row.id)
            reason = PAPER_INACTIVE if not active else SELECTION_MISSED if now > sel_dt + SELECTION_GRACE else None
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
                                   underlying=d.underlying, status="NO_TRADE", definition=row.definition,
                                   sides={}, reasons=[reason], updated_at=now)
                out["missed"].append({"strategy": row.id, "reason": reason})
            db.add(cyc)
            db.flush()
            out["selected"].append(row.id)
            A.queue(db, f"{cyc.id}|SELECTION", A.SETUP_APPROVED, today, selection_message(cyc),
                    {"cycle_id": str(cyc.id)})
    for cyc in db.scalars(select(PremiumCycle).where(PremiumCycle.status == "ACTIVE")
                          .order_by(PremiumCycle.trading_date)).all():
        if (cyc.definition or {}).get("kind") != KIND:
            continue
        out["cycles"][f"{cyc.strategy_id}@{cyc.trading_date}"] = manage_cycle(db, cyc, fetch_quotes, now, live,
                                                                              active, config)
    db.flush()
    return out


def selection_message(cyc: PremiumCycle) -> str:
    head = f"{A.PAPER_LABEL}\n{cyc.strategy_id} option legs {cyc.underlying} {cyc.trading_date}"
    if cyc.status == "NO_TRADE" and not cyc.sides:
        return f"{head}: no selection ({', '.join(cyc.reasons).replace('_', ' ').lower()})."
    lines = [f"{head}:"]
    for k in leg_keys(cyc.sides):
        v = cyc.sides[k]
        what = f"{k} {v['position'].lower()} {v['lots']} lot(s) {v['option_type']}"
        if v["state"] == DONE:
            lines.append(f"{what}: none ({(v.get('reason') or '').replace('_', ' ').lower()})")
        else:
            lines.append(f"{what}: {v['symbol']} at {v['premium']}"
                         + (f", enter at {v['trigger']}" if v.get("trigger") else ""))
    ov = cyc.sides.get("OVERALL") or {}
    if ov.get("trigger"):
        lines.append(f"Combined premium {ov['premium']}, enter all at {ov['trigger']}")
    return "\n".join(lines)

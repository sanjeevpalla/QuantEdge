"""Premium-breakout backtest (strategy builder kind `premium_breakout`, spec §10.6, §12.6).

Each trading day is one cycle per strategy. At the selection time every side (CE, PE) takes the contract of the
chosen expiry whose last traded premium is inside the band and nearest the target, and freezes it. The contract is
bought when its premium reaches `entry_multiplier` x the frozen premium; the stop is `stop_multiplier` x the entry
fill. Positions close at the strategy's own square-off (intraday) or at its exit time on the next trading day
(overnight). Only stored 5-minute candles are used; a missing price is never filled in.

Fill model (no historical bid/ask, as `app.backtest.sim`): a price level is the mid; a buy fills at mid x (1 +
spread/2) plus slippage ticks, a sell at mid x (1 - spread/2) less slippage ticks, rounded against us.
- Selection premium: the close of the contract's latest candle at or before the selection time that day (its last
  traded price then). A contract with no trade that day before the selection time has no premium and is skipped.
- Entry: a candle opening at or above the trigger fills at its open (gap); one trading up to it fills at the
  trigger. Candles from the one opening at the selection time onwards.
- Stop: a candle after the entry candle opening at or below the stop fills at its open (gap, loss beyond the
  nominal stop); one trading down to it fills at the stop. An entry candle that reached the trigger on its high
  and also traded down to the stop is ambiguous (the order of the two is unknown): it is counted as stopped and
  flagged `AMBIGUOUS_BAR`.
- Time exit: the open of the first candle at or after the exit time; with none that day, the last close seen
  (`EXIT_ON_LAST_PRICE`).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal

from app.backtest.sim import FIVE, Fill, OptBar, SignalIn, SimParams, TradeResult, _buy, _sell
from app.core.clock import IST
from app.options.chain import ContractInfo
from app.options.charges import order_charges
from app.strategies.custom import PremiumBreakout

D0 = Decimal(0)
KIND = "premium_breakout"
SIDES = ("CE", "PE")
# reason codes
NO_EXPIRY = "NO_EXPIRY"
NO_CONTRACT_LIST = "NO_CONTRACT_LIST"
NO_OPTION_DATA = "NO_OPTION_DATA"
NO_ELIGIBLE_CONTRACT = "NO_ELIGIBLE_CONTRACT"
SELECTION_DATA_INCOMPLETE = "SELECTION_DATA_INCOMPLETE"
LOT_SIZE_UNKNOWN = "LOT_SIZE_UNKNOWN"
ENTRY_NOT_TRIGGERED = "ENTRY_NOT_TRIGGERED"
DAY_STOP_LIMIT = "DAY_STOP_LIMIT"
TRADE_LIMIT_REACHED = "TRADE_LIMIT_REACHED"
RISK_BUDGET_TOO_SMALL = "RISK_BUDGET_TOO_SMALL"
CAPITAL_EXCEEDED = "CAPITAL_EXCEEDED"


@dataclass(frozen=True)
class Quote:
    """A contract's premium at the selection time: the close of its latest candle at or before it."""

    strike: Decimal
    option_type: str
    premium: Decimal
    bar_ts: datetime  # open of the candle the premium comes from (UTC)
    volume: int
    oi: int | None


@dataclass(frozen=True)
class Selection:
    quote: Quote | None
    reason: str | None  # None when a contract was selected
    candidates: int  # contracts with a premium at the selection time
    eligible: int  # of those, inside the band


def select(quotes: list[Quote], side: str, d: PremiumBreakout) -> Selection:
    """The side's contract: inside [premium_min, premium_max] (inclusive), nearest premium_target; ties go to the
    higher candle volume, then the higher OI, then the lower strike. If the stored contracts stop short on the
    out-of-the-money side while still priced above the target, a contract further out could be nearer the target:
    the selection is incomplete and nothing is chosen (never a guess)."""
    qs = [q for q in quotes if q.option_type == side]
    if not qs:
        return Selection(None, NO_OPTION_DATA, 0, 0)
    eligible = [q for q in qs if d.premium_min <= q.premium <= d.premium_max]
    outer = max(qs, key=lambda q: q.strike) if side == "CE" else min(qs, key=lambda q: q.strike)
    if outer.premium > d.premium_target:
        return Selection(None, SELECTION_DATA_INCOMPLETE, len(qs), len(eligible))
    if not eligible:
        return Selection(None, NO_ELIGIBLE_CONTRACT, len(qs), 0)
    best = min(eligible, key=lambda q: (abs(q.premium - d.premium_target), -q.volume, -(q.oi or 0), q.strike))
    return Selection(best, None, len(qs), len(eligible))


@dataclass
class SideData:
    """One side's frozen contract and its candles for the selection day and the next trading day."""

    info: ContractInfo
    selection: Selection
    bars_day: list[OptBar]
    bars_next: list[OptBar]


@dataclass
class _Leg:
    side: str
    data: SideData
    trigger: Decimal
    state: str = "WAITING"  # WAITING | OPEN | DONE
    entry: Fill | None = None
    entry_level: Decimal | None = None
    entry_gap: bool = False
    qty: int = 0
    lots: int = 0
    stop: Decimal | None = None
    exit: Fill | None = None
    exit_reason: str | None = None
    exit_level: Decimal | None = None
    flags: list[str] = field(default_factory=list)
    last_close: Decimal | None = None


@dataclass(frozen=True)
class CycleParams:
    sim: SimParams  # spread, slippage, brokerage
    max_trades: int  # the strategy's own limit, else Settings
    square_off: time  # intraday holding: the strategy's own, else Settings
    capital: Decimal  # available at the start of the cycle


def _floor_tick(x: Decimal, tick: Decimal) -> Decimal:
    return (x / tick).to_integral_value(rounding=ROUND_FLOOR) * tick


def _ist(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=IST)


def run_cycle(
    sid: str, d: PremiumBreakout, day: date, next_day: date | None, expiry: date, sides: dict[str, SideData],
    rejected: dict[str, tuple[str, Selection | None]], cp: CycleParams,
) -> list[TradeResult]:
    """Simulate one strategy cycle (selection day `day`, held until `next_day` when overnight). `sides` holds
    the sides that selected a contract; `rejected` the others with their reason. Pure."""
    pol = d.policy
    overnight = pol.holding == "OVERNIGHT"
    sel_dt = _ist(day, d.selection_time)
    until_dt = _ist(day, d.entry_until)
    sq_dt = _ist(day, pol.square_off or cp.square_off)
    exit_dt = _ist(next_day, pol.exit_next_day_at) if overnight and next_day else None
    out: list[TradeResult] = [_rejected(sid, d, day, side, expiry, reason, sel) for side, (reason, sel) in
                              sorted(rejected.items())]
    legs = {s: _Leg(s, x, x.selection.quote.premium * d.entry_multiplier) for s, x in sorted(sides.items())}
    stops: Counter[str] = Counter()  # stop events: "ALL" (strategy scope) or per side
    trades = 0
    open_cost = D0
    per_leg_results: list[TradeResult] = []

    def locked(side: str) -> bool:
        return stops["ALL" if d.stop_scope == "STRATEGY" else side] >= d.max_stops_per_day

    def entry_open(t: datetime) -> bool:
        if t < sel_dt:
            return False
        if t.astimezone(IST).date() == day:
            return t < until_dt and (overnight or t < sq_dt)
        return d.entry_validity == "UNTIL_EXIT" and exit_dt is not None and t < exit_dt

    def close(leg: _Leg, level: Decimal, t: datetime, reason: str) -> None:
        nonlocal open_cost
        tick = leg.data.info.tick_size
        leg.exit = Fill(leg.data.info.contract_key, "SELL", _sell(level, cp.sim, tick), level, t)
        leg.exit_level, leg.exit_reason, leg.state = level, reason, "DONE"
        open_cost -= leg.entry.price * leg.qty
        per_leg_results.append(_trade(sid, d, day, leg, expiry, cp, overnight))
        if reason == "STOP":
            stops["ALL"] += 1
            stops[leg.side] += 1

    timeline = sorted({b.ts for x in sides.values() for b in x.bars_day + x.bars_next})
    bars = {s: {b.ts: b for b in x.bars_day + x.bars_next} for s, x in sides.items()}
    for t in timeline:
        t_ist = t.astimezone(IST)
        on_day = t_ist.date() == day
        for s, leg in legs.items():
            b = bars[s].get(t)
            if b is None or leg.state == "DONE":
                continue
            # time exits first: the position is closed at this candle's open
            if leg.state == "OPEN":
                if (not overnight and on_day and t >= sq_dt) or (exit_dt is not None and t >= exit_dt):
                    close(leg, b.open, t, "SQUARE_OFF" if not overnight else "TIME_EXIT")
                    continue
                if not overnight and not on_day:
                    continue
                if b.open <= leg.stop:
                    leg.flags.append("STOP_GAP")
                    close(leg, b.open, t, "STOP")
                elif b.low <= leg.stop:
                    close(leg, leg.stop, t, "STOP")
                else:
                    leg.last_close = b.close
                continue
            # WAITING
            if not entry_open(t) or locked(s):
                continue
            if b.high < leg.trigger:
                continue
            gap = b.open >= leg.trigger
            level = b.open if gap else leg.trigger
            if trades >= cp.max_trades:
                leg.state = "DONE"
                out.append(_rejected(sid, d, day, s, expiry, TRADE_LIMIT_REACHED, leg.data.selection,
                                     leg.trigger, t))
                continue
            tick = leg.data.info.tick_size
            price = _buy(level, cp.sim, tick)
            stop = _floor_tick(price * d.stop_multiplier, tick)
            lot = leg.data.info.lot_size
            if pol.sizing == "RISK_BUDGET":
                per_lot = (price - stop) * lot
                lots = min(int(Decimal(pol.risk_budget_inr) / per_lot), pol.lots) if per_lot > 0 else 0
                if lots < 1:
                    leg.state = "DONE"
                    out.append(_rejected(sid, d, day, s, expiry, RISK_BUDGET_TOO_SMALL, leg.data.selection,
                                         leg.trigger, t))
                    continue
            else:
                lots = pol.lots
            qty = lots * lot
            if price * qty > cp.capital - open_cost:
                leg.state = "DONE"
                out.append(_rejected(sid, d, day, s, expiry, CAPITAL_EXCEEDED, leg.data.selection, leg.trigger, t))
                continue
            trades += 1
            leg.entry = Fill(leg.data.info.contract_key, "BUY", price, level, t)
            leg.entry_level, leg.entry_gap, leg.qty, leg.lots, leg.stop = level, gap, qty, lots, stop
            leg.state, leg.flags = "OPEN", (["ENTRY_GAP"] if gap else []) + ([] if on_day else ["ENTRY_NEXT_SESSION"])
            open_cost += price * qty
            leg.last_close = b.close
            # the entry candle: a stop inside it after a gap entry is certain; after a trigger touch, ambiguous
            if b.low <= stop:
                if not gap:
                    leg.flags.append("AMBIGUOUS_BAR")
                close(leg, stop, t, "STOP")
        # a stop limit reached: sides still waiting expire
        for s, leg in legs.items():
            if leg.state == "WAITING" and locked(s):
                leg.state = "DONE"
                out.append(_rejected(sid, d, day, s, expiry, DAY_STOP_LIMIT, leg.data.selection, leg.trigger))
    for s, leg in legs.items():
        if leg.state == "WAITING":
            out.append(_rejected(sid, d, day, s, expiry, ENTRY_NOT_TRIGGERED, leg.data.selection, leg.trigger))
        elif leg.state == "OPEN":  # no candle at or after the exit: last price seen
            seen = [b for b in leg.data.bars_day + leg.data.bars_next if b.ts >= leg.entry.ts]
            last = seen[-1] if seen else None
            reason = "DATA_END" if overnight and next_day is None else ("TIME_EXIT" if overnight else "SQUARE_OFF")
            leg.flags.append("EXIT_ON_LAST_PRICE")
            close(leg, last.close if last else leg.entry.mid, last.ts if last else leg.entry.ts, reason)
    return out + per_leg_results


def _signal(sid: str, d: PremiumBreakout, day: date, side: str, trigger: Decimal | None) -> SignalIn:
    sel_bar = _ist(day, d.selection_time) - FIVE
    return SignalIn(f"{sid}:{day.isoformat()}:{side}", d.underlying, (sid,), "LONG" if side == "CE" else "SHORT",
                    sel_bar.astimezone(IST), trigger or D0, D0, None)


def _selection_payload(sel: Selection | None) -> dict | None:
    if sel is None:
        return None
    q = sel.quote
    return {"candidates": sel.candidates, "eligible": sel.eligible,
            "premium": str(q.premium) if q else None, "strike": str(q.strike) if q else None,
            "premium_bar_ts": q.bar_ts.isoformat() if q else None}


def _rejected(sid: str, d: PremiumBreakout, day: date, side: str, expiry: date | None, reason: str,
              sel: Selection | None, trigger: Decimal | None = None, at: datetime | None = None) -> TradeResult:
    return TradeResult(_signal(sid, d, day, side, trigger), "REJECTED", [reason], expiry=expiry,
                       payload={"kind": KIND, "side": side, "selection": _selection_payload(sel),
                                "trigger": str(trigger) if trigger is not None else None,
                                "at": at.isoformat() if at else None})


def _trade(sid: str, d: PremiumBreakout, day: date, leg: _Leg, expiry: date, cp: CycleParams,
           overnight: bool) -> TradeResult:
    q = leg.qty
    buy_value, sell_value = leg.entry.price * q, leg.exit.price * q
    gross = sell_value - buy_value
    ch = order_charges(buy_value, sell_value, 2, cp.sim.setup.brokerage_per_order, day)
    net = gross - ch.total
    planned = (leg.entry.price - leg.stop) * q
    half = cp.sim.spread_pct / 200
    spread_cost = (leg.entry.mid + leg.exit.mid) * half * q
    slip = (leg.entry.price - leg.entry.mid + leg.exit.mid - leg.exit.price) * q - spread_cost
    overrun = max(-gross - planned, D0)
    exit_day = leg.exit.ts.astimezone(IST).date()
    return TradeResult(
        _signal(sid, d, day, leg.side, leg.trigger), "TRADE", [], structure="LONG_" + leg.side, lots=leg.lots,
        planned_risk=planned.quantize(Decimal("0.01")), gross=gross.quantize(Decimal("0.01")), charges=ch.total,
        net=net.quantize(Decimal("0.01")),
        r_multiple=(net / planned).quantize(Decimal("0.001")) if planned > 0 else None,
        overrun=overrun.quantize(Decimal("0.01")), exit_reason=leg.exit_reason, entry_ts=leg.entry.ts,
        exit_ts=leg.exit.ts, capital=buy_value, expiry=expiry,
        payload={
            "kind": KIND, "side": leg.side, "contract_key": leg.data.info.contract_key,
            "strike": str(leg.data.info.strike), "lot_size": leg.data.info.lot_size, "quantity": q,
            "selection": _selection_payload(leg.data.selection),
            "trigger": str(leg.trigger), "entry_level": str(leg.entry_level), "entry_gap": leg.entry_gap,
            "stop": str(leg.stop), "exit_level": str(leg.exit_level),
            "held_overnight": exit_day != day, "exit_date": exit_day.isoformat(),
            "entries": [leg.entry.as_dict()], "exits": [leg.exit.as_dict()],
            "charges": ch.as_dict(),
            "costs": {"spread": str(spread_cost.quantize(Decimal("0.01"))),
                      "slippage": str(max(slip, D0).quantize(Decimal("0.01")))},
            "policy": d.policy.model_dump(mode="json"), "flags": list(leg.flags),
        },
    )


# ---- reporting (spec §12.6) -------------------------------------------------------------------------------------
def report(results: list[TradeResult], index_gaps: dict[str, dict[date, Decimal]] | None = None) -> dict:
    """Per premium-breakout strategy: selection funnel, results by side, year, days to expiry, overnight index
    gap and exit reason, and the execution flags (gap fills, ambiguous candles, losses beyond the stop)."""
    from app.backtest.metrics import _summary

    by_sid: dict[str, list[TradeResult]] = defaultdict(list)
    for r in results:
        if r.payload.get("kind") == KIND:
            by_sid[r.signal.strategy_ids[0]].append(r)
    out: dict = {}
    for sid, rs in sorted(by_sid.items()):
        trades = sorted([r for r in rs if r.outcome == "TRADE"], key=lambda t: (t.entry_ts, t.signal.key))
        rej = [r for r in rs if r.outcome == "REJECTED"]

        def group(key, ts=trades) -> dict:
            g: dict[str, list[TradeResult]] = defaultdict(list)
            for t in ts:
                g[key(t)].append(t)
            return {k: _summary(v) for k, v in sorted(g.items())}

        def gap_class(t: TradeResult) -> str:
            if not t.payload.get("held_overnight"):
                return "closed same day"
            g = (index_gaps or {}).get(t.signal.underlying, {}).get(date.fromisoformat(t.payload["exit_date"]))
            if g is None:
                return "unknown"
            return "gap up (>0.25%)" if g > Decimal("0.25") else "gap down (<-0.25%)" if g < Decimal("-0.25") \
                else "flat"

        flags = Counter(f for t in trades for f in t.payload.get("flags", []))
        out[sid] = {
            "cycles": len({r.signal.key.rsplit(":", 1)[0] for r in rs}),
            "side_days": len(rs),
            "entries": len(trades),
            "not_entered": dict(Counter(x for r in rej for x in r.reasons).most_common()),
            "by_side": group(lambda t: t.payload["side"]),
            "by_year": group(lambda t: t.entry_ts.astimezone(IST).strftime("%Y")),
            "by_days_to_expiry": group(
                lambda t: str((t.expiry - t.signal.entry_ts.astimezone(IST).date()).days) if t.expiry else "?"),
            "by_overnight_index_gap": group(gap_class),
            "by_exit_reason": group(lambda t: t.exit_reason or "?"),
            "held_overnight": sum(1 for t in trades if t.payload.get("held_overnight")),
            "entry_gaps": flags.get("ENTRY_GAP", 0),
            "entries_next_session": flags.get("ENTRY_NEXT_SESSION", 0),
            "stop_gaps": flags.get("STOP_GAP", 0),
            "ambiguous_bars": flags.get("AMBIGUOUS_BAR", 0),
            "exits_on_last_price": flags.get("EXIT_ON_LAST_PRICE", 0),
            "losses_beyond_stop": sum(1 for t in trades if t.overrun > 0),
        }
    return out


def assumptions(d_by_sid: dict[str, PremiumBreakout]) -> list[str]:
    lines = [
        "Premium-breakout strategies are replayed on stored 5-minute option candles (no bid/ask history). The "
        "selection premium is the close of each contract's latest candle at or before the selection time that day; "
        "contracts come from the FYERS contract list of the expiry (no survivorship bias) and must have stored "
        "candles.",
        "If the stored contracts end on the out-of-the-money side at a premium above the target, a contract further "
        "out could have been nearer the target: that side is not traded that day (SELECTION_DATA_INCOMPLETE).",
        "Entry: a candle opening at or above the trigger fills at its open, otherwise at the trigger; the stop is "
        "the multiplier times the simulated entry fill. A later candle opening at or below the stop fills at its "
        "open (loss beyond the stop); an entry candle that also reached the stop is counted as stopped "
        "(AMBIGUOUS_BAR, order inside the candle unknown).",
        "Overnight positions close at the open of the first candle at or after the exit time on the next day with "
        "index candles; with no option candle then, at the last close seen (EXIT_ON_LAST_PRICE).",
        "Re-entry after a stop is not modelled: each side enters at most once per cycle.",
        "Premium-breakout strategies track their own capital from the run's starting capital; a cycle's capital "
        "check counts its own open positions, not a previous cycle's position still open until its exit.",
        "Results are attributed to the selection day (the cycle), also when the exit is on the next day.",
    ]
    for sid, d in sorted(d_by_sid.items()):
        lines.append(f"{sid}: {d.model_dump_json(exclude={'kind'})}")
    return lines


# ---- data (DB + FYERS) ------------------------------------------------------------------------------------------
def trading_days(db, und: str, start: date, end: date) -> list[date]:
    """Days with stored index candles (the trading calendar the backtest uses)."""
    from app.backtest.data import spot_ranges

    return sorted(spot_ranges(db, und, start, end))


def index_gaps(db, und: str, days: list[date]) -> dict[date, Decimal]:
    """Each day's opening gap in % (first 5-minute open vs the previous stored day's last close)."""
    from sqlalchemy import text

    from app.market_data.candles_repo import INDEX_KEYS, REST_SOURCE

    if not days:
        return {}
    rows = db.execute(text(
        "select c.trading_date, (array_agg(c.open order by c.ts))[1], (array_agg(c.close order by c.ts desc))[1] "
        "from candles c join instruments i on i.id = c.instrument_id "
        "where i.contract_key = :k and c.timeframe = '5m' and c.source = :src "
        "and c.trading_date between :a and :b group by c.trading_date order by c.trading_date"),
        {"k": INDEX_KEYS[und], "src": REST_SOURCE, "a": days[0] - timedelta(days=10), "b": days[-1]}).all()
    out, prev = {}, None
    for d_, o, c in rows:
        if prev is not None and prev:
            out[d_] = ((Decimal(o) - prev) / prev * 100).quantize(Decimal("0.01"))
        prev = Decimal(c)
    return out


def selection_quotes(db, und: str, expiry: date, day: date, at: time) -> list[Quote]:
    """Every stored contract of `expiry`: the close of its latest candle at or before `at` on `day`."""
    from sqlalchemy import text

    from app.market_data.candles_repo import REST_SOURCE

    last_bar = (_ist(day, at) - FIVE)
    rows = db.execute(text(
        "select distinct on (c.instrument_id) i.strike, i.option_type, c.close, c.ts, c.volume, c.open_interest "
        "from candles c join instruments i on i.id = c.instrument_id "
        "where i.underlying = :u and i.instrument_type = 'OPT' and i.expiry = :e and c.timeframe = '5m' "
        "and c.source = :src and c.trading_date = :d and c.ts <= :t "
        "order by c.instrument_id, c.ts desc"),
        {"u": und, "e": expiry, "src": REST_SOURCE, "d": day, "t": last_bar}).all()
    return [Quote(Decimal(k), ot, Decimal(c), ts, int(v or 0), oi) for k, ot, c, ts, v, oi in rows]


def run_strategy(db, client, sid: str, d: PremiumBreakout, start: date, end: date, today: date, sim: SimParams,
                 max_trades: int, capital: Decimal, cov: dict, sources: dict, log=print) -> list[TradeResult]:
    """Replay one premium-breakout strategy over [start, end]. Capital carries each cycle's net P&L forward."""
    from app.backtest import data as bd

    und = d.underlying
    last = min(end, today - timedelta(days=1))
    days = trading_days(db, und, start, last + timedelta(days=10))
    in_range = [x for x in days if x <= last]
    nxt = {a: b for a, b in zip(days, days[1:], strict=False)}
    cal = bd.calendar(db, client, und, start, end, today)
    symbols_cache: dict[date, dict] = {}
    overnight = d.policy.holding == "OVERNIGHT"
    max_trades = d.policy.max_trades_per_day or max_trades
    results: list[TradeResult] = []
    for day in in_range:
        next_day = nxt.get(day) if overnight else None
        if next_day is not None and next_day >= today:
            next_day = None  # the next session has no stored candles yet
        expiry = cal.nearest(day, d.expiry_min_days())
        if expiry is None:
            results += [_rejected(sid, d, day, s, None, NO_EXPIRY, None) for s in d.sides]
            continue
        if expiry not in symbols_cache:
            symbols_cache[expiry] = bd.contract_symbols(db, client, und, expiry, expiry in cal.monthly, today)
        listed = symbols_cache[expiry]
        if not listed:
            results += [_rejected(sid, d, day, s, expiry, NO_CONTRACT_LIST, None) for s in d.sides]
            continue
        quotes = [q for q in selection_quotes(db, und, expiry, day, d.selection_time)
                  if (q.strike, q.option_type) in listed]
        sides: dict[str, SideData] = {}
        rejected: dict[str, tuple[str, Selection | None]] = {}
        for s in d.sides:
            sel = select(quotes, s, d)
            if sel.quote is None:
                rejected[s] = (sel.reason, sel)
                continue
            info = bd.contract_for(und, expiry, sel.quote.strike, s, listed[(sel.quote.strike, s)])
            if info is None:
                rejected[s] = (LOT_SIZE_UNKNOWN, sel)
                continue
            loaded = []
            for x in [day] + ([next_day] if next_day else []):
                status, inst_id = bd.ensure_option_day(db, client, info, x, today)
                cov[status or "MISSING"] = cov.get(status or "MISSING", 0) + 1
                sources[info.contract_key + "@" + x.isoformat()] = bd.reconcile_single_source(db, inst_id, x, status)
                loaded.append(bd.load_option_bars(db, inst_id, x))
            sides[s] = SideData(info, sel, loaded[0], loaded[1] if len(loaded) > 1 else [])
        cp = CycleParams(sim, max_trades, sim.square_off, capital)
        cycle = run_cycle(sid, d, day, next_day, expiry, sides, rejected, cp)
        for r in cycle:
            for leg in r.payload.get("entries", []):
                x = r.exit_ts.astimezone(IST).date() if r.exit_ts else day
                leg["reconciliation_id"] = sources.get(leg["contract_key"] + "@" + day.isoformat())
                leg["exit_reconciliation_id"] = sources.get(leg["contract_key"] + "@" + x.isoformat())
            if r.outcome == "TRADE":
                capital += r.net
        results += cycle
        db.flush()
    log(f"{sid}: {len(in_range)} days, {sum(1 for r in results if r.outcome == 'TRADE')} trades")
    return results

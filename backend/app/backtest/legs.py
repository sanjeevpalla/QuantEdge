"""Multi-leg option strategy backtest (strategy builder kind `option_legs`, spec §10.7, §12.6). The rules are the
ones paper trading uses (`app.options.legs`), replayed on stored 5-minute option candles. A missing price is never
filled in.

Each trading day is one cycle per strategy. At the entry time every leg takes its expiry (from the expiry calendar
of that day) and its contract (strike type: from the listed strikes and the index close of the last candle before
the entry time; premium criteria: from the stored contracts' premium, the close of their latest candle at or before
the entry time).

Fill model (no historical bid/ask, as `app.backtest.sim`): a price level is the mid; a buy fills at mid x (1 +
spread/2) plus slippage ticks, a sell at mid x (1 - spread/2) less slippage ticks, rounded against us.
- Entry without momentum: the open of the first candle at or after the entry time that every such leg has (within
  ENTRY_WAIT; flagged `ENTRY_DELAYED` when not the first). Simple momentum: a candle opening beyond the trigger fills
  at its open (gap), one trading through it at the trigger. Overall momentum: checked on candle closes (the sum of
  each leg's latest close), entered at those closes (`OVERALL_ON_CLOSE`).
- Leg exits: a candle opening beyond the stop or target fills at its open (gap), one trading through it at the
  level; a candle reaching both, or the entry candle reaching the stop, counts as stopped (`AMBIGUOUS_BAR`).
- Overall stop loss and target: on candle closes, every open leg closed at its close (`OVERALL_ON_CLOSE`).
- Time exit: the open of the first candle at or after the exit time (BTST/STBT: on the next trading day); with none,
  the last close seen (`EXIT_ON_LAST_PRICE`).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.backtest.sim import FIVE, Fill, OptBar, SignalIn, SimParams, TradeResult, _buy, _sell
from app.core.clock import IST
from app.options import legs as R
from app.options.chain import ContractInfo
from app.options.charges import order_charges
from app.strategies.option_legs import OptionLegs

D0 = Decimal(0)
KIND = "option_legs"
ENTRY_WAIT = timedelta(minutes=10)
SESSION_END = time(15, 30)
LOT_SIZE_UNKNOWN = "LOT_SIZE_UNKNOWN"
NO_CONTRACT_LIST = "NO_CONTRACT_LIST"


def _ist(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=IST)


@dataclass
class LegData:
    """One leg's frozen contract and candles for the entry day and the next trading day."""

    info: ContractInfo
    base: Decimal | None  # premium at the entry time (close of the latest candle before it)
    bars_day: list[OptBar]
    bars_next: list[OptBar]
    candidates: int = 0


@dataclass
class _Leg:
    n: int
    data: LegData
    position: str
    lots: int
    trigger: Decimal | None = None
    state: str = "WAITING"
    entry: Fill | None = None
    entry_level: Decimal | None = None
    qty: int = 0
    target: Decimal | None = None
    stop: Decimal | None = None
    book: R.LegBook | None = None
    exit: Fill | None = None
    exit_reason: str | None = None
    flags: list[str] = field(default_factory=list)
    last_close: Decimal | None = None

    def gross(self, price: Decimal) -> Decimal:
        return R.leg_pnl(self.position, self.entry.price, price, self.qty)


@dataclass(frozen=True)
class CycleParams:
    sim: SimParams
    max_trades: int
    capital: Decimal
    spot: Decimal | None


def _signal(sid: str, d: OptionLegs, day: date, n: int, position: str, ot: str) -> SignalIn:
    bullish = (position == "BUY") == (ot == "CE")
    return SignalIn(f"{sid}:{day.isoformat()}:L{n}", d.underlying, (sid,), "LONG" if bullish else "SHORT",
                    (_ist(day, d.entry_time) - FIVE).astimezone(IST), D0, D0, None)


def rejected(sid: str, d: OptionLegs, day: date, n: int, reason: str, expiry: date | None = None,
             at: datetime | None = None, extra: dict | None = None) -> TradeResult:
    leg = d.legs[n - 1]
    return TradeResult(_signal(sid, d, day, n, leg.position, leg.option_type), "REJECTED", [reason], expiry=expiry,
                       payload={"kind": KIND, "leg": f"L{n}", "position": leg.position,
                                "option_type": leg.option_type, "at": at.isoformat() if at else None}
                       | (extra or {}))


def run_cycle(sid: str, d: OptionLegs, day: date, next_day: date | None, legs: dict[int, LegData],
              missing: dict[int, tuple[str, date | None]], cp: CycleParams) -> list[TradeResult]:
    """Simulate one strategy cycle. `legs` holds the legs (numbered from 1) that have a contract; `missing` the
    others with their reason. Pure."""
    out: list[TradeResult] = [rejected(sid, d, day, n, why, e) for n, (why, e) in sorted(missing.items())]
    if missing and not all(leg.momentum for leg in d.legs):
        return out + [rejected(sid, d, day, n, R.LEG_NOT_SELECTED, x.info.expiry) for n, x in sorted(legs.items())]
    p = cp.sim
    entry_dt = _ist(day, d.entry_time)
    window_end = _ist(day, SESSION_END if d.overnight else d.exit_time)
    exit_dt = (_ist(next_day, d.exit_time) if next_day else None) if d.overnight else _ist(day, d.exit_time)
    L = {n: _Leg(n, x, d.legs[n - 1].position, d.legs[n - 1].lots) for n, x in sorted(legs.items())}
    for n, leg in L.items():
        m = d.legs[n - 1].momentum
        if m is not None:
            if leg.data.base is None:
                leg.state = "DONE"
                out.append(rejected(sid, d, day, n, R.NO_OPTION_DATA, leg.data.info.expiry))
            else:
                leg.trigger = R.momentum_level(m, leg.data.base)
    overall_trigger = None
    if d.overall_momentum:
        bases = [leg.data.base for leg in L.values()]
        if None in bases:
            for n, leg in L.items():
                leg.state = "DONE"
                out.append(rejected(sid, d, day, n, R.NO_OPTION_DATA, leg.data.info.expiry))
        else:
            overall_trigger = R.momentum_level(d.overall_momentum, sum(bases, D0))
    trades = 0
    results: list[TradeResult] = []
    closed_gross = D0
    stopped = False

    def open_cost() -> Decimal:
        return sum((x.book.capital for x in L.values() if x.state == "OPEN"), D0)

    def enter(group: list[_Leg], levels: dict[int, Decimal], t: datetime, flags: list[str]) -> None:
        nonlocal trades
        if trades >= cp.max_trades:
            for x in group:
                x.state = "DONE"
                out.append(rejected(sid, d, day, x.n, R.TRADE_LIMIT_REACHED, x.data.info.expiry, t))
            return
        prices = {x.n: (_buy if x.position == "BUY" else _sell)(levels[x.n], p, x.data.info.tick_size)
                  for x in group}
        sized, lv = [], {}
        for x in L.values():
            if x.state != "OPEN" and x not in group:
                continue
            e = prices[x.n] if x in group else x.entry.price
            tg, st = R.exit_levels(d.legs[x.n - 1], e, x.data.info.tick_size) if x in group else (x.target, x.stop)
            lv[x.n] = (tg, st)
            sized.append(R.Sized(x.n - 1, x.position, x.data.info.option_type, x.data.info.expiry,
                                 x.data.info.strike, x.lots * x.data.info.lot_size, e, st))
        books = R.book(sized, cp.spot or D0)
        need = sum((books[x.n - 1].capital for x in group), D0)
        if need > cp.capital - open_cost():
            for x in group:
                x.state = "DONE"
                out.append(rejected(sid, d, day, x.n, R.CAPITAL_EXCEEDED, x.data.info.expiry, t))
            return
        trades += 1
        for x in group:
            x.entry = Fill(x.data.info.contract_key, x.position, prices[x.n], levels[x.n], t)
            x.entry_level, x.qty, x.book = levels[x.n], x.lots * x.data.info.lot_size, books[x.n - 1]
            x.target, x.stop = lv[x.n]
            x.state, x.flags = "OPEN", list(flags)

    def close(x: _Leg, level: Decimal, t: datetime, reason: str) -> None:
        nonlocal closed_gross, stopped
        side = "SELL" if x.position == "BUY" else "BUY"
        price = (_sell if side == "SELL" else _buy)(level, p, x.data.info.tick_size)
        x.exit, x.exit_reason, x.state = Fill(x.data.info.contract_key, side, price, level, t), reason, "DONE"
        closed_gross += x.gross(price)
        results.append(_trade(sid, d, day, x, p))
        stopped |= reason == R.STOP

    bars = {n: {b.ts: b for b in x.data.bars_day + x.data.bars_next} for n, x in L.items()}
    timeline = sorted({t for b in bars.values() for t in b if t >= entry_dt})
    plain = [x for x in L.values() if x.state == "WAITING" and not d.legs[x.n - 1].momentum and not d.overall_momentum]
    for t in timeline:
        on_day = t.astimezone(IST).date() == day
        # ---- time exit at the candle's open
        if exit_dt is not None and t >= exit_dt:
            for x in L.values():
                b = bars[x.n].get(t)
                if x.state == "OPEN" and b is not None:
                    close(x, b.open, t, R.TIME_EXIT)
            if all(x.state != "OPEN" for x in L.values()):
                break
            continue
        entered_now: set[int] = set()
        # ---- entries (entry day only, inside the window)
        if on_day and t < window_end:
            if plain and all(x.state == "WAITING" for x in plain):
                if t < entry_dt + ENTRY_WAIT and all(t in bars[x.n] for x in plain):
                    enter(plain, {x.n: bars[x.n][t].open for x in plain}, t,
                          ["ENTRY_DELAYED"] if t > timeline[0] else [])
                    entered_now |= {x.n for x in plain if x.state == "OPEN"}
                elif t >= entry_dt + ENTRY_WAIT:
                    for x in plain:
                        if x.state == "WAITING":
                            x.state = "DONE"
                            out.append(rejected(sid, d, day, x.n, R.NO_QUOTE_AT_ENTRY, x.data.info.expiry))
            for x in L.values():
                m = d.legs[x.n - 1].momentum
                b = bars[x.n].get(t)
                if x.state != "WAITING" or m is None or b is None or x.trigger is None:
                    continue
                up = m.move.endswith("UP")
                if (b.high >= x.trigger) if up else (b.low <= x.trigger):
                    gap = (b.open >= x.trigger) if up else (b.open <= x.trigger)
                    enter([x], {x.n: b.open if gap else x.trigger}, t, ["ENTRY_GAP"] if gap else [])
                    entered_now |= {x.n} if x.state == "OPEN" else set()
        # ---- leg exits
        for x in L.values():
            b = bars[x.n].get(t)
            if x.state != "OPEN" or b is None:
                continue
            buy = x.position == "BUY"
            if x.n in entered_now:  # the entry candle: what happened after the entry is partly unknown
                at_open = x.entry_level == b.open
                hs = x.stop is not None and R.leg_exit_hit(x.position, None, x.stop, b.low if buy else b.high)
                ht = at_open and x.target is not None and R.leg_exit_hit(x.position, x.target, None,
                                                                          b.high if buy else b.low)
                if hs:
                    if not at_open or ht:
                        x.flags.append("AMBIGUOUS_BAR")
                    close(x, x.stop, t, R.STOP)
                elif ht:
                    close(x, x.target, t, R.TARGET)
                else:
                    x.last_close = b.close
                continue
            gap_stop = x.stop is not None and R.leg_exit_hit(x.position, None, x.stop, b.open)
            gap_target = x.target is not None and R.leg_exit_hit(x.position, x.target, None, b.open)
            hit_stop = x.stop is not None and R.leg_exit_hit(x.position, None, x.stop, b.low if buy else b.high)
            hit_target = x.target is not None and R.leg_exit_hit(x.position, x.target, None,
                                                                  b.high if buy else b.low)
            if gap_stop:
                x.flags.append("STOP_GAP")
                close(x, b.open, t, R.STOP)
            elif gap_target:
                close(x, b.open, t, R.TARGET)
            elif hit_stop:
                if hit_target:
                    x.flags.append("AMBIGUOUS_BAR")
                close(x, x.stop, t, R.STOP)
            elif hit_target:
                close(x, x.target, t, R.TARGET)
            else:
                x.last_close = b.close
        if stopped and d.stop_cancels_waiting:
            for x in L.values():
                if x.state == "WAITING":
                    x.state = "DONE"
                    out.append(rejected(sid, d, day, x.n, R.CANCELLED_AFTER_STOP, x.data.info.expiry, t))
        for x in L.values():
            b = bars[x.n].get(t)
            if b is not None and x.state == "WAITING":
                x.last_close = b.close
        # ---- overall momentum on closes
        if overall_trigger is not None and on_day and t < window_end and all(x.state == "WAITING" for x in L.values()):
            closes = [x.last_close for x in L.values()]
            if None not in closes and R.momentum_hit(d.overall_momentum, overall_trigger, sum(closes, D0)):
                enter(list(L.values()), {x.n: x.last_close for x in L.values()}, t, ["OVERALL_ON_CLOSE"])
        # ---- overall exits on closes
        entered = [x for x in L.values() if x.entry is not None]
        live = [x for x in entered if x.state == "OPEN"]
        if live and (d.overall_stop_loss or d.overall_target) and all(x.last_close is not None for x in live):
            pnl = closed_gross + sum((x.gross(x.last_close) for x in live), D0)
            total = sum((x.entry.price * x.qty for x in entered), D0)
            hit = R.overall_hit(d, pnl, total)
            if hit:
                for x in live:
                    x.flags.append("OVERALL_ON_CLOSE")
                    close(x, x.last_close, t, hit)
                for x in L.values():
                    if x.state == "WAITING":
                        x.state = "DONE"
                        out.append(rejected(sid, d, day, x.n, R.CANCELLED_BY_OVERALL_EXIT, x.data.info.expiry, t))
        if not on_day and not d.overnight:
            break
    for x in L.values():
        if x.state == "WAITING":
            out.append(rejected(sid, d, day, x.n, R.ENTRY_NOT_TRIGGERED, x.data.info.expiry))
        elif x.state == "OPEN":
            seen = [b for b in x.data.bars_day + x.data.bars_next if b.ts >= x.entry.ts]
            last = seen[-1] if seen else None
            x.flags.append("EXIT_ON_LAST_PRICE")
            reason = "DATA_END" if d.overnight and next_day is None else R.TIME_EXIT
            close(x, last.close if last else x.entry.mid, last.ts if last else x.entry.ts, reason)
    return out + results


def _trade(sid: str, d: OptionLegs, day: date, x: _Leg, p: SimParams) -> TradeResult:
    q = x.qty
    buy_px, sell_px = (x.entry.price, x.exit.price) if x.position == "BUY" else (x.exit.price, x.entry.price)
    gross = (sell_px - buy_px) * q
    ch = order_charges(buy_px * q, sell_px * q, 2, p.setup.brokerage_per_order, day)
    net = gross - ch.total
    planned = x.book.risk
    exit_day = x.exit.ts.astimezone(IST).date()
    info = x.data.info
    return TradeResult(
        _signal(sid, d, day, x.n, x.position, info.option_type), "TRADE", [],
        structure=("LONG_" if x.position == "BUY" else "SHORT_") + info.option_type, lots=x.lots,
        planned_risk=planned.quantize(Decimal("0.01")), gross=gross.quantize(Decimal("0.01")), charges=ch.total,
        net=net.quantize(Decimal("0.01")),
        r_multiple=(net / planned).quantize(Decimal("0.001")) if planned > 0 else None,
        overrun=max(-gross - planned, D0).quantize(Decimal("0.01")) if x.stop is not None else D0,
        exit_reason=x.exit_reason, entry_ts=x.entry.ts, exit_ts=x.exit.ts, capital=x.book.capital.quantize(
            Decimal("0.01")), expiry=info.expiry,
        payload={
            "kind": KIND, "leg": f"L{x.n}", "position": x.position, "option_type": info.option_type,
            "contract_key": info.contract_key, "strike": str(info.strike), "lot_size": info.lot_size, "quantity": q,
            "base_premium": str(x.data.base) if x.data.base is not None else None,
            "trigger": str(x.trigger) if x.trigger is not None else None, "entry_level": str(x.entry_level),
            "target": str(x.target) if x.target is not None else None,
            "stop": str(x.stop) if x.stop is not None else None,
            "held_overnight": exit_day != day, "exit_date": exit_day.isoformat(),
            "entries": [x.entry.as_dict()], "exits": [x.exit.as_dict()], "charges": ch.as_dict(),
            "margin_or_premium": str(x.book.capital.quantize(Decimal("0.01"))), "flags": list(x.flags),
        },
    )


# ---- reporting ---------------------------------------------------------------------------------------------------
def report(results: list[TradeResult]) -> dict:
    """Per multi-leg strategy: cycles, legs entered and not, results by leg, exit reason and year, the P&L of whole
    cycles (all legs of a day together) and the execution flags."""
    from app.backtest.metrics import _s, _summary

    by_sid: dict[str, list[TradeResult]] = defaultdict(list)
    for r in results:
        if r.payload.get("kind") == KIND:
            by_sid[r.signal.strategy_ids[0]].append(r)
    out: dict = {}
    for sid, rs in sorted(by_sid.items()):
        trades = sorted([r for r in rs if r.outcome == "TRADE"], key=lambda t: (t.entry_ts, t.signal.key))

        def group(key, ts=trades) -> dict:
            g: dict[str, list[TradeResult]] = defaultdict(list)
            for t in ts:
                g[key(t)].append(t)
            return {k: _summary(v) for k, v in sorted(g.items())}

        cycles: dict[str, Decimal] = defaultdict(lambda: D0)
        for t in trades:
            cycles[t.signal.key.rsplit(":", 1)[0]] += t.net
        cyc = list(cycles.values())
        wins = [x for x in cyc if x > 0]
        flags = Counter(f for t in trades for f in t.payload.get("flags", []))
        out[sid] = {
            "cycles": len({r.signal.key.rsplit(":", 1)[0] for r in rs}),
            "cycles_traded": len(cyc),
            "legs_entered": len(trades),
            "not_entered": dict(Counter(x for r in rs if r.outcome == "REJECTED" for x in r.reasons).most_common()),
            "by_leg": group(lambda t: f"{t.payload['leg']} {t.payload['position'].lower()} {t.payload['option_type']}"),
            "by_exit_reason": group(lambda t: t.exit_reason or "?"),
            "by_year": group(lambda t: t.entry_ts.astimezone(IST).strftime("%Y")),
            "cycle_pnl": {"cycles": len(cyc), "net_pnl": _s(sum(cyc, D0)),
                          "win_rate_pct": _s(Decimal(len(wins)) / len(cyc) * 100) if cyc else None,
                          "best": _s(max(cyc)) if cyc else None, "worst": _s(min(cyc)) if cyc else None},
            "held_overnight": sum(1 for t in trades if t.payload.get("held_overnight")),
            "flags": dict(flags.most_common()),
            "losses_beyond_stop": sum(1 for t in trades if t.overrun > 0),
        }
    return out


def assumptions(d_by_sid: dict[str, OptionLegs]) -> list[str]:
    lines = R.assumptions_text() + [
        "Multi-leg strategies are replayed on stored 5-minute option candles (no bid/ask history). Strike-type legs "
        "use the index close of the last candle before the entry time; premium legs the close of each stored "
        "contract's latest candle at or before it.",
        "Legs without momentum enter at the open of the first candle at or after the entry time that each has "
        f"(within {int(ENTRY_WAIT.total_seconds() // 60)} minutes). Overall momentum and the overall stop loss and "
        "target are checked on candle closes and filled at those closes (OVERALL_ON_CLOSE): a live fill could be "
        "worse. A candle reaching a leg's stop and target counts as stopped (AMBIGUOUS_BAR).",
        "Each leg enters at most once per cycle; results are attributed to the entry day, also when the exit is on "
        "the next day.",
    ]
    for sid, d in sorted(d_by_sid.items()):
        lines.append(f"{sid}: {d.model_dump_json(exclude={'kind'})}")
    return lines


# ---- data (DB + FYERS) -------------------------------------------------------------------------------------------
def spot_before(db, und: str, day: date, at: time) -> Decimal | None:
    """The index close of the last stored 5-minute candle before `at` on `day`."""
    from sqlalchemy import text

    from app.market_data.candles_repo import INDEX_KEYS, REST_SOURCE

    v = db.execute(text(
        "select c.close from candles c join instruments i on i.id = c.instrument_id "
        "where i.contract_key = :k and c.timeframe = '5m' and c.source = :src and c.trading_date = :d "
        "and c.ts <= :t order by c.ts desc limit 1"),
        {"k": INDEX_KEYS[und], "src": REST_SOURCE, "d": day, "t": _ist(day, at) - FIVE}).scalar()
    return Decimal(v) if v is not None else None


def run_strategy(db, client, sid: str, d: OptionLegs, start: date, end: date, today: date, sim: SimParams,
                 max_trades: int, capital: Decimal, cov: dict, sources: dict, log=print) -> list[TradeResult]:
    """Replay one multi-leg strategy over [start, end]. Capital carries each cycle's net P&L forward."""
    from app.backtest import btst
    from app.backtest import data as bd

    und = d.underlying
    last = min(end, today - timedelta(days=1))
    days = btst.trading_days(db, und, start, last + timedelta(days=10))
    in_range = [x for x in days if x <= last]
    nxt = {a: b for a, b in zip(days, days[1:], strict=False)}
    cal = bd.calendar(db, client, und, start, end, today)
    symbols: dict[date, dict] = {}
    results: list[TradeResult] = []
    for day in in_range:
        next_day = nxt.get(day) if d.overnight else None
        if next_day is not None and next_day >= today:
            next_day = None
        spot = spot_before(db, und, day, d.entry_time)
        legs: dict[int, LegData] = {}
        missing: dict[int, tuple[str, date | None]] = {}
        quotes_cache: dict[date, list] = {}
        for n, leg in enumerate(d.legs, 1):
            expiry = R.resolve_expiry(leg.expiry, list(cal.expiries), day, d.overnight, cal.monthly)
            if expiry is None:
                missing[n] = (R.NO_EXPIRY, None)
                continue
            if expiry not in symbols:
                symbols[expiry] = bd.contract_symbols(db, client, und, expiry, expiry in cal.monthly, today)
            listed = symbols[expiry]
            if not listed:
                missing[n] = (NO_CONTRACT_LIST, expiry)
                continue
            strikes = sorted(k for (k, t) in listed if t == leg.option_type)
            priced = []
            if leg.strike.mode != "STRIKE_TYPE":
                if expiry not in quotes_cache:
                    quotes_cache[expiry] = [q for q in btst.selection_quotes(db, und, expiry, day, d.entry_time)
                                            if (q.strike, q.option_type) in listed]
                priced = [R.Priced(q.strike, q.option_type, q.premium, q.volume, q.oi) for q in quotes_cache[expiry]]
            pick = R.pick_strike(leg.strike, leg.option_type, strikes, spot, priced)
            if pick.reason:
                missing[n] = (pick.reason, expiry)
                continue
            info = bd.contract_for(und, expiry, pick.strike, leg.option_type, listed[(pick.strike, leg.option_type)])
            if info is None:
                missing[n] = (LOT_SIZE_UNKNOWN, expiry)
                continue
            loaded = []
            for x in [day] + ([next_day] if next_day else []):
                status, inst_id = bd.ensure_option_day(db, client, info, x, today)
                cov[status or "MISSING"] = cov.get(status or "MISSING", 0) + 1
                sources[info.contract_key + "@" + x.isoformat()] = bd.reconcile_single_source(db, inst_id, x, status)
                loaded.append(bd.load_option_bars(db, inst_id, x))
            if not loaded[0]:
                missing[n] = (R.NO_OPTION_DATA, expiry)
                continue
            before = [b for b in loaded[0] if b.ts <= _ist(day, d.entry_time) - FIVE]
            legs[n] = LegData(info, before[-1].close if before else None, loaded[0],
                              loaded[1] if len(loaded) > 1 else [], pick.candidates)
        cycle = run_cycle(sid, d, day, next_day, legs, missing, CycleParams(sim, max_trades, capital, spot))
        for r in cycle:
            for leg in r.payload.get("entries", []):
                x = r.exit_ts.astimezone(IST).date() if r.exit_ts else day
                leg["reconciliation_id"] = sources.get(leg["contract_key"] + "@" + day.isoformat())
                leg["exit_reconciliation_id"] = sources.get(leg["contract_key"] + "@" + x.isoformat())
            if r.outcome == "TRADE":
                capital += r.net
        results += cycle
        db.flush()
    log(f"{sid}: {len(in_range)} days, {sum(1 for r in results if r.outcome == 'TRADE')} legs traded")
    return results

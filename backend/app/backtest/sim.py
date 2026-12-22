"""Event-driven day simulation (spec §10.2, §12). Pure: all market data is passed in.

For each trading day the simulator walks the 5-minute timeline. At each bar open it first manages open
positions on that bar, then acts on signals whose candle closed at that moment: the entry fills at the open
of the bar after the signal candle, so the signal never sees its own fill bar.

Fill model (no historical bid/ask): the bar open is taken as the mid; a buy fills at mid x (1 + spread/2)
plus slippage ticks, a sell at mid x (1 - spread/2) less slippage ticks, rounded to the tick against us.
Exit triggers (`SimParams.trigger_model`, stored on every trade):
- `OPTION_PREMIUM`: stop if the option bar opens at or below the option stop (gap: fill at the open, a stop
  overrun) or trades through it.
- `UNDERLYING_TOUCH`: stop when the index bar trades through the spot stop. The option is sold at that bar's open
  if the index opened beyond the stop, else at the option bar's low (the worst price of the bar: the exact
  moment of the touch is unknown, so this is the conservative fill).
- `UNDERLYING_CLOSE`: stop when a 5-minute index candle closes beyond the spot stop; the option is sold at the
  next bar's open.
Target (only when `use_target_exit`) if the option bar trades through it; stop and target in one bar -> stop.
Credit spreads have no stop (width-based risk, spec §22 item 9) and
are closed at square-off.

Trailing (rulebook §2.9.1): after each bar, a long option's spot stop steps behind any pivot the spot bar closed
beyond; the option stop is repriced from it and applies from the next bar on (no look-ahead).
"""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.context.bars import Bar
from app.core.clock import IST
from app.options.chain import ChainSnapshot, ContractInfo, OptionQuote
from app.options.charges import order_charges
from app.options.setups import OptionSetup, SetupParams, build_credit_spread, build_long_option
from app.risk.engine import DayRisk, Health, RiskDecision, RiskLimits, evaluate, record_close, record_open
from app.risk.trailing import option_stop, trail_stop

FIVE = timedelta(minutes=5)
TRIGGER_MODEL = "OPTION_PREMIUM"  # default
TRIGGER_MODELS = ("OPTION_PREMIUM", "UNDERLYING_TOUCH", "UNDERLYING_CLOSE")
NO_OPTION_DATA = "NO_OPTION_DATA"
LOT_SIZE_UNKNOWN = "LOT_SIZE_UNKNOWN"
NO_EXPIRY = "NO_EXPIRY"
NO_SPOT_BAR = "NO_SPOT_BAR"
SPOT_STUDY_LABEL = "Spot signal study — not an options P&L backtest."


@dataclass(frozen=True)
class OptBar:
    ts: datetime  # UTC, bar open
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    oi: int | None


@dataclass(frozen=True)
class SimParams:
    setup: SetupParams
    option_modes: tuple[str, ...] = ("BUY_OPTIONS", "DEFINED_RISK_SELLING")
    spread_pct: Decimal = Decimal("1.0")  # assumed bid-ask spread, % of premium
    slippage_ticks: int = 1
    square_off: time = time(15, 20)
    min_bar_volume: int = 1
    min_days_to_expiry: int = 0
    use_target_exit: bool = True  # False under rulebook 0.18: the 2R target is a reference only
    trailing: bool = False  # rulebook §2.9.1 pivot trailing stop
    trigger_model: str = TRIGGER_MODEL  # one of TRIGGER_MODELS


@dataclass(frozen=True)
class SignalOptions:
    """A strategy's own option plan (strategy builder); replaces the run's option settings for its signals."""

    modes: tuple[str, ...]
    strike_selection: str
    spread_short_strike: str
    spread_width_strikes: int
    min_days_to_expiry: int


@dataclass(frozen=True)
class SignalIn:
    """A confirmed signal as the strategy engine emitted it."""

    key: str
    underlying: str
    strategy_ids: tuple[str, ...]
    direction: str  # LONG | SHORT
    candle_ts: datetime  # open of the trigger candle (UTC)
    entry: Decimal
    stop: Decimal
    target: Decimal | None
    options: SignalOptions | None = None

    @property
    def entry_ts(self) -> datetime:
        return self.candle_ts + FIVE


def params_for(p: SimParams, sig: SignalIn) -> SimParams:
    """The run's parameters with the signal's own option plan applied, if it has one."""
    o = sig.options
    if o is None:
        return p
    return replace(p, option_modes=o.modes, min_days_to_expiry=o.min_days_to_expiry,
                   setup=replace(p.setup, strike_selection=o.strike_selection,
                                 spread_short_strike=o.spread_short_strike,
                                 spread_width_strikes=o.spread_width_strikes))


def window_key(sig: SignalIn, p: SimParams) -> tuple:
    """DayMarket.windows key: contracts around the money at entry for an expiry rule and spread width.
    `p` must already be the signal's effective parameters (params_for)."""
    return (sig.underlying, sig.entry_ts, p.min_days_to_expiry, p.setup.spread_width_strikes)


@dataclass
class DayMarket:
    """Everything the simulator may read for one day."""

    spot: dict[str, list[Bar]]  # underlying -> today's spot bars
    contracts: dict[str, ContractInfo]  # contract_key -> facts
    bars: dict[str, list[OptBar]]  # contract_key -> today's option bars
    # window_key(signal) -> contract keys listed around the money at that time, and the expiry used
    windows: dict[tuple[str, datetime], tuple[date | None, list[str], list[str]]] = field(default_factory=dict)
    trail_levels: dict[str, list[Decimal]] = field(default_factory=dict)  # underlying -> pivot levels for the day

    def bar_at(self, key: str, ts: datetime) -> OptBar | None:
        for b in self.bars.get(key, []):
            if b.ts == ts:
                return b
        return None

    def spot_at(self, und: str, ts: datetime) -> Bar | None:
        for b in self.spot.get(und, []):
            if b.ts == ts:
                return b
        return None


@dataclass
class Fill:
    contract_key: str
    side: str  # BUY | SELL
    price: Decimal
    mid: Decimal
    ts: datetime

    def as_dict(self) -> dict:
        return {
            "contract_key": self.contract_key,
            "side": self.side,
            "price": str(self.price),
            "mid": str(self.mid),
            "ts": self.ts.isoformat(),
        }


@dataclass
class Position:
    signal: SignalIn
    setup: OptionSetup
    decision: RiskDecision
    quantity: int
    entries: list[Fill]
    exits: list[Fill] = field(default_factory=list)
    exit_reason: str | None = None
    last_close: dict[str, Decimal] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    spot_stop: Decimal | None = None
    stop_premium: Decimal | None = None
    trail: list[dict] = field(default_factory=list)

    @property
    def open(self) -> bool:
        return self.exit_reason is None


@dataclass
class TradeResult:
    signal: SignalIn
    outcome: str  # TRADE | REJECTED
    reasons: list[str]
    structure: str | None = None
    lots: int = 0
    planned_risk: Decimal | None = None
    gross: Decimal | None = None
    charges: Decimal | None = None
    net: Decimal | None = None
    r_multiple: Decimal | None = None
    overrun: Decimal = Decimal(0)
    exit_reason: str | None = None
    entry_ts: datetime | None = None
    exit_ts: datetime | None = None
    capital: Decimal | None = None
    expiry: date | None = None
    payload: dict = field(default_factory=dict)


# ---- fills -------------------------------------------------------------------------------------------------
def _buy(mid: Decimal, p: SimParams, tick: Decimal) -> Decimal:
    px = mid * (1 + p.spread_pct / 200) + p.slippage_ticks * tick
    return (px / tick).to_integral_value(rounding=ROUND_CEILING) * tick


def _sell(mid: Decimal, p: SimParams, tick: Decimal) -> Decimal:
    px = mid * (1 - p.spread_pct / 200) - p.slippage_ticks * tick
    return max((px / tick).to_integral_value(rounding=ROUND_FLOOR) * tick, tick)


def synthetic_quote(info: ContractInfo, bar: OptBar, p: SimParams) -> OptionQuote:
    half = bar.open * p.spread_pct / 200
    return OptionQuote(info, bar.open - half, bar.open + half, bar.open, bar.oi, bar.volume, bar.ts)


def _chain(
    m: DayMarket, und: str, ts: datetime, keys: list[str], spot: Decimal, expiry: date, p: SimParams
) -> ChainSnapshot:
    quotes = []
    for k in keys:
        b = m.bar_at(k, ts)
        if b is not None and b.volume >= p.min_bar_volume:
            quotes.append(synthetic_quote(m.contracts[k], b, p))
    return ChainSnapshot(und, expiry, spot, ts, tuple(quotes), "HISTORICAL")


# ---- the day -----------------------------------------------------------------------------------------------
def _timeline(day: date) -> list[datetime]:
    t = datetime.combine(day, time(9, 15), tzinfo=IST)
    end = datetime.combine(day, time(15, 30), tzinfo=IST)
    out = []
    while t < end:
        out.append(t.astimezone(IST))
        t += FIVE
    return out


def _sq_dt(day: date, p: SimParams) -> datetime:
    return datetime.combine(day, p.square_off, tzinfo=IST)


def simulate_day(
    day: date,
    signals: list[SignalIn],
    market: DayMarket,
    risk: DayRisk,
    limits: RiskLimits,
    p: SimParams,
    health: Health | None = None,
) -> tuple[list[TradeResult], DayRisk]:
    health = health or Health(True, True, True, True)
    pending = sorted(signals, key=lambda s: (s.entry_ts, s.underlying, s.strategy_ids))
    positions: list[Position] = []
    results: list[TradeResult] = []
    sq = _sq_dt(day, p)
    for t in _timeline(day):
        # 1. manage open positions on this bar
        for pos in positions:
            if pos.open:
                _manage(pos, market, t, sq, p)
                if not pos.open:
                    risk, res = _close(pos, risk, day, p)
                    results.append(res)
        risk = replace(risk, unrealized_pnl=sum((_mtm(x, p) for x in positions if x.open), Decimal(0)))
        trail_positions = [x for x in positions if x.open]
        # 2. signals whose candle closed at t enter at this bar's open
        for sig in [s for s in pending if s.entry_ts == t]:
            if t >= sq:
                results.append(TradeResult(sig, "REJECTED", ["AFTER_SQUARE_OFF"]))
                continue
            pos, rej = _try_open(sig, market, risk, limits, p, health, t)
            if pos is None:
                results.append(rej)
                continue
            risk = record_open(risk, pos.decision)
            positions.append(pos)
            _manage(pos, market, t, sq, p)  # the entry bar can already hit the stop or target
            if not pos.open:
                risk, res = _close(pos, risk, day, p)
                results.append(res)
            else:
                trail_positions.append(pos)
        # 3. after the bar: trail stops on the spot close (used from the next bar)
        if p.trailing:
            for pos in trail_positions:
                if pos.open:
                    _trail(pos, market, t, p)
    for pos in positions:  # no bar left: close at the last price seen
        if pos.open:
            ts = max(b.ts for k in pos.last_close for b in market.bars.get(k, [])) if pos.last_close else sq
            pos.exits = [
                _exit_fill(f.contract_key, f.side, pos.last_close.get(f.contract_key, f.mid), ts, p, market)
                for f in pos.entries
            ]
            pos.exit_reason = "DATA_END"
            pos.flags.append("NO_BARS_UNTIL_SQUARE_OFF")
            risk, res = _close(pos, risk, day, p)
            results.append(res)
    risk = replace(risk, unrealized_pnl=Decimal(0))
    return results, risk


def _try_open(
    sig: SignalIn, m: DayMarket, risk: DayRisk, limits: RiskLimits, p: SimParams, health: Health, t: datetime
) -> tuple[Position | None, TradeResult | None]:
    p = params_for(p, sig)
    spot_bar = m.spot_at(sig.underlying, t)
    if spot_bar is None:
        return None, TradeResult(sig, "REJECTED", [NO_SPOT_BAR])
    expiry, ce_keys, pe_keys = m.windows.get(window_key(sig, p), (None, [], []))
    if expiry is None:
        return None, TradeResult(sig, "REJECTED", [NO_EXPIRY])
    if not ce_keys and not pe_keys:
        return None, TradeResult(sig, "REJECTED", [LOT_SIZE_UNKNOWN], expiry=expiry)
    reasons: list[str] = []
    tried: list[dict] = []
    for mode in p.option_modes:
        if mode == "BUY_OPTIONS":
            keys = ce_keys if sig.direction == "LONG" else pe_keys
            chain = _chain(m, sig.underlying, t, keys, spot_bar.open, expiry, p)
            st = build_long_option(chain, sig.direction, sig.stop, sig.target, p.setup, t)
        else:
            keys = pe_keys if sig.direction == "LONG" else ce_keys
            chain = _chain(m, sig.underlying, t, keys, spot_bar.open, expiry, p)
            st = build_credit_spread(chain, sig.direction, p.setup, t)
        if not chain.quotes:
            st.reasons = [NO_OPTION_DATA]
        dec = evaluate(st, risk, limits, health, risk.start_capital)
        tried.append({"structure": st.structure, "decision": dec.as_dict(), "setup_reasons": st.reasons})
        if dec.allowed:
            fills = [
                Fill(
                    leg.quote.contract.contract_key,
                    leg.side,
                    _buy(leg.quote.mid, p, leg.quote.contract.tick_size)
                    if leg.side == "BUY"
                    else _sell(leg.quote.mid, p, leg.quote.contract.tick_size),
                    leg.quote.mid,
                    t,
                )
                for leg in st.legs
            ]
            if st.mode == "BUY_OPTIONS":
                st.entry_premium = fills[0].price  # the simulated fill, consistent with the fill model
            pos = Position(sig, st, dec, dec.quantity, fills, spot_stop=sig.stop, stop_premium=st.stop_premium)
            pos.flags.append(f"TRIED:{len(tried)}")
            pos.last_close = {f.contract_key: f.mid for f in fills}
            return pos, None
        reasons += list(dec.reasons)
    return None, TradeResult(sig, "REJECTED", list(dict.fromkeys(reasons)), expiry=expiry, payload={"tried": tried})


def _exit_fill(key: str, entry_side: str, mid: Decimal, ts: datetime, p: SimParams, m: DayMarket) -> Fill:
    tick = m.contracts[key].tick_size
    if entry_side == "BUY":
        return Fill(key, "SELL", _sell(mid, p, tick), mid, ts)
    return Fill(key, "BUY", _buy(mid, p, tick), mid, ts)


def _manage(pos: Position, m: DayMarket, t: datetime, sq: datetime, p: SimParams) -> None:
    bars = {f.contract_key: m.bar_at(f.contract_key, t) for f in pos.entries}
    for k, b in bars.items():
        if b is not None:
            pos.last_close[k] = b.close
    if t >= sq:
        pos.exits = [
            _exit_fill(
                f.contract_key,
                f.side,
                bars[f.contract_key].open if bars[f.contract_key] else pos.last_close[f.contract_key],
                t,
                p,
                m,
            )
            for f in pos.entries
        ]
        if any(bars[f.contract_key] is None for f in pos.entries):
            pos.flags.append("SQUARE_OFF_ON_LAST_PRICE")
        pos.exit_reason = "SQUARE_OFF"
        return
    if pos.setup.mode != "BUY_OPTIONS":
        return  # spreads: no stop or target, closed at square-off
    f = pos.entries[0]
    b = bars[f.contract_key]
    if b is None:
        return
    target = pos.setup.target_premium if p.use_target_exit else None
    tick = m.contracts[f.contract_key].tick_size
    if p.trigger_model != "OPTION_PREMIUM":
        hit = _spot_stop_hit(pos, m, t, p)
        if hit is not None:
            pos.exits = [Fill(f.contract_key, "SELL", _sell(hit(b), p, tick), hit(b), t)]
            pos.exit_reason = "STOP"
        elif target is not None and b.high >= target:
            pos.exits = [Fill(f.contract_key, "SELL", _sell(target, p, tick), target, t)]
            pos.exit_reason = "TARGET"
        return
    stop = pos.stop_premium
    if b.ts > f.ts and b.open <= stop:
        level, reason = b.open, "STOP"  # gapped through the stop: filled at the open
    elif b.low <= stop:
        level, reason = stop, "STOP"
    elif target is not None and b.high >= target:
        level, reason = target, "TARGET"
    else:
        return
    pos.exits = [Fill(f.contract_key, "SELL", _sell(level, p, tick), level, t)]
    pos.exit_reason = reason


def _spot_stop_hit(pos: Position, m: DayMarket, t: datetime, p: SimParams):
    """Under an index trigger: None, or a function giving the option exit mid from this bar's option bar."""
    if pos.spot_stop is None:
        return None
    long = pos.signal.direction == "LONG"
    stop = pos.spot_stop
    if p.trigger_model == "UNDERLYING_CLOSE":
        prev = m.spot_at(pos.signal.underlying, t - FIVE)
        if t <= pos.entries[0].ts or prev is None or prev.ts < pos.entries[0].ts:
            return None  # only candles that closed while the position was open
        beyond = prev.close <= stop if long else prev.close >= stop
        return (lambda b: b.open) if beyond else None
    bar = m.spot_at(pos.signal.underlying, t)
    if bar is None:
        return None
    if t > pos.entries[0].ts and (bar.open <= stop if long else bar.open >= stop):
        return lambda b: b.open  # the index opened through the stop
    if bar.low <= stop if long else bar.high >= stop:
        return lambda b: b.low  # touched inside the bar: worst option price of the bar
    return None


def _trail(pos: Position, m: DayMarket, t: datetime, p: SimParams) -> None:
    if pos.setup.mode != "BUY_OPTIONS" or pos.spot_stop is None:
        return
    bar = m.spot_at(pos.signal.underlying, t)
    levels = m.trail_levels.get(pos.signal.underlying)
    iv = pos.setup.pricing.get("iv")
    if bar is None or not levels or iv is None:
        return
    new = trail_stop(pos.signal.direction, pos.signal.entry, pos.spot_stop, bar.close, levels)
    if new == pos.spot_stop:
        return
    leg = pos.setup.legs[0].quote.contract
    mid = pos.last_close.get(leg.contract_key, pos.entries[0].mid)
    prem = option_stop(leg.strike, leg.option_type == "CE", leg.expiry, iv, pos.setup.pricing.get("rate", 0.065),
                       new, t + FIVE, mid * p.spread_pct / 200, leg.tick_size)
    pos.spot_stop = new
    if pos.stop_premium is None or prem > pos.stop_premium:
        pos.stop_premium = prem
    pos.trail.append({"ts": (t + FIVE).isoformat(), "spot_stop": str(new), "stop_premium": str(pos.stop_premium)})


def _mtm(pos: Position, p: SimParams) -> Decimal:
    total = Decimal(0)
    for f in pos.entries:
        mid = pos.last_close.get(f.contract_key, f.mid)
        if f.side == "BUY":
            total += (mid * (1 - p.spread_pct / 200) - f.price) * pos.quantity
        else:
            total += (f.price - mid * (1 + p.spread_pct / 200)) * pos.quantity
    return total


def _close(pos: Position, risk: DayRisk, day: date, p: SimParams) -> tuple[DayRisk, TradeResult]:
    q = pos.quantity
    gross = Decimal(0)
    buy_value = sell_value = Decimal(0)
    spread_cost = slip_cost = Decimal(0)
    for f in pos.entries + pos.exits:
        value = f.price * q
        if f.side == "BUY":
            gross -= value
            buy_value += value
        else:
            gross += value
            sell_value += value
        spread_cost += f.mid * p.spread_pct / 200 * q
        slip_cost += abs(f.price - f.mid) * q - f.mid * p.spread_pct / 200 * q
    ch = order_charges(buy_value, sell_value, len(pos.entries) + len(pos.exits), p.setup.brokerage_per_order, day)
    net = gross - ch.total
    planned = pos.decision.risk_inr
    risk, overrun = record_close(
        risk,
        planned_loss=planned,
        realized_pnl=gross,
        charges=ch.total,
        released_risk=planned,
        released_capital=pos.decision.capital_inr,
    )
    r = (net / planned).quantize(Decimal("0.001")) if planned else None
    res = TradeResult(
        pos.signal,
        "TRADE",
        [],
        structure=pos.setup.structure,
        lots=pos.decision.lots,
        planned_risk=planned,
        gross=gross.quantize(Decimal("0.01")),
        charges=ch.total,
        net=net.quantize(Decimal("0.01")),
        r_multiple=r,
        overrun=overrun.quantize(Decimal("0.01")),
        exit_reason=pos.exit_reason,
        entry_ts=pos.entries[0].ts,
        exit_ts=pos.exits[0].ts,
        capital=pos.decision.capital_inr,
        expiry=pos.setup.expiry,
        payload={
            "trigger_model": p.trigger_model,
            "entries": [f.as_dict() for f in pos.entries],
            "exits": [f.as_dict() for f in pos.exits],
            "charges": ch.as_dict(),
            "costs": {
                "spread": str(spread_cost.quantize(Decimal("0.01"))),
                "slippage": str(max(slip_cost, Decimal(0)).quantize(Decimal("0.01"))),
            },
            "stop_premium": str(pos.setup.stop_premium) if pos.setup.stop_premium else None,
            "final_stop_premium": str(pos.stop_premium) if pos.stop_premium else None,
            "trail": pos.trail,
            "target_premium": str(pos.setup.target_premium) if pos.setup.target_premium else None,
            "pricing": pos.setup.pricing,
            "decision": pos.decision.as_dict(),
            "flags": pos.flags,
        },
    )
    return risk, res


# ---- spot-only study (spec §12.4) --------------------------------------------------------------------------
def simulate_spot_day(
    day: date, signals: list[SignalIn], spot: dict[str, list[Bar]], max_trades: int, p: SimParams,
    levels: dict[str, list[Decimal]] | None = None,
) -> list[TradeResult]:
    """Entry at the next bar's open, exit on the spot stop (stop first; trailed behind pivots when
    `p.trailing`), the target (when `p.use_target_exit`) or square-off. Results are in index points and R; no
    option, charge or rupee figure is produced."""
    sq = _sq_dt(day, p)
    out: list[TradeResult] = []
    opened = 0
    for sig in sorted(signals, key=lambda s: (s.entry_ts, s.underlying, s.strategy_ids)):
        bars = [b for b in spot.get(sig.underlying, []) if b.ts >= sig.entry_ts]
        if opened >= max_trades:
            out.append(TradeResult(sig, "REJECTED", ["TRADE_LIMIT_REACHED"]))
            continue
        if not bars or bars[0].ts != sig.entry_ts or sig.entry_ts >= sq:
            out.append(TradeResult(sig, "REJECTED", [NO_SPOT_BAR if not bars else "AFTER_SQUARE_OFF"]))
            continue
        opened += 1
        long = sig.direction == "LONG"
        entry = bars[0].open
        risk = abs(entry - sig.stop)
        stop = sig.stop
        trail: list[dict] = []
        day_levels = (levels or {}).get(sig.underlying) or []
        exit_px, reason, exit_ts = None, None, None
        for b in bars:
            if b.ts >= sq:
                exit_px, reason, exit_ts = b.open, "SQUARE_OFF", b.ts
                break
            hit_stop = (b.low <= stop) if long else (b.high >= stop)
            gap = (b.open <= stop) if long else (b.open >= stop)
            hit_tgt = p.use_target_exit and sig.target is not None and (
                (b.high >= sig.target) if long else (b.low <= sig.target))
            if hit_stop:
                exit_px, reason, exit_ts = (b.open if gap and b.ts > bars[0].ts else stop), "STOP", b.ts
                break
            if hit_tgt:
                exit_px, reason, exit_ts = sig.target, "TARGET", b.ts
                break
            if p.trailing and day_levels:
                new = trail_stop(sig.direction, sig.entry, stop, b.close, day_levels)
                if new != stop:
                    stop = new
                    trail.append({"ts": (b.ts + FIVE).isoformat(), "spot_stop": str(stop)})
        if exit_px is None:
            exit_px, reason, exit_ts = bars[-1].close, "DATA_END", bars[-1].ts
        points = (exit_px - entry) if long else (entry - exit_px)
        out.append(
            TradeResult(
                sig,
                "TRADE",
                [],
                structure="SPOT",
                gross=points,
                net=points,
                r_multiple=(points / risk).quantize(Decimal("0.001")) if risk else None,
                exit_reason=reason,
                entry_ts=sig.entry_ts,
                exit_ts=exit_ts,
                payload={"label": SPOT_STUDY_LABEL, "entry": str(entry), "exit": str(exit_px), "units": "index points",
                         "trail": trail},
            )
        )
    return out

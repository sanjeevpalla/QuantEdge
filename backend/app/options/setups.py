"""Turn a confirmed spot signal into option trade setups (spec §3.2, §10.1, §11.2).

Pure functions over a `ChainSnapshot`: no network, no database. The risk engine (app.risk.engine) decides the
lot count; a setup only states the per-lot numbers and why it is or is not tradable.

Structures (spec §3.2 direction mapping):

- BUY_OPTIONS: bullish -> long CE, bearish -> long PE. Risk is stop-based.
- DEFINED_RISK_SELLING: bullish -> bull put credit spread, bearish -> bear call credit spread. Risk is the
  width-based maximum loss (user decision, spec §22 item 9); no stop-based model for spreads.
"""

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from app.core.clock import IST
from app.options.chain import ChainSnapshot, OptionQuote
from app.options.charges import order_charges
from app.options.pricing import bs_price, expiry_datetime, implied_vol, years_between

# reason codes
QUOTE_UNAVAILABLE = "QUOTE_UNAVAILABLE"
NO_BID_ASK = "NO_BID_ASK"
QUOTE_STALE = "QUOTE_STALE"
SPREAD_TOO_WIDE = "SPREAD_TOO_WIDE"
LOW_OPEN_INTEREST = "LOW_OPEN_INTEREST"
LOW_VOLUME = "LOW_VOLUME"
PREMIUM_OUT_OF_RANGE = "PREMIUM_OUT_OF_RANGE"
CONTRACT_NOT_LISTED = "CONTRACT_NOT_LISTED"
NO_OPTION_STOP = "NO_OPTION_STOP"
STOP_INSIDE_SPREAD = "STOP_INSIDE_SPREAD"
NO_OPTION_REWARD = "NO_OPTION_REWARD"  # the premium at the spot target is not above the entry
NO_NET_CREDIT = "NO_NET_CREDIT"
SIGNAL_STALE = "SIGNAL_STALE"
SIGNAL_INCOMPLETE = "SIGNAL_INCOMPLETE"


@dataclass(frozen=True)
class SetupParams:
    strike_selection: str = "ATM"  # ATM | ITM1 | OTM1
    spread_short_strike: str = "ATM"  # ATM | OTM1
    spread_width_strikes: int = 1
    max_bid_ask_spread_pct: Decimal = Decimal("3")
    min_open_interest: int = 50_000
    min_volume: int = 50_000
    min_premium: Decimal = Decimal("10")
    max_premium: Decimal = Decimal("1000")
    max_quote_age_seconds: int = 5
    entry_slippage_ticks: int = 1
    min_stop_to_spread_multiple: Decimal = Decimal("2")
    gap_buffer_pct_of_stop: Decimal = Decimal("20")
    risk_free_rate_pct: Decimal = Decimal("6.5")
    brokerage_per_order: Decimal = Decimal("20")
    square_off: time = time(15, 20)
    reprice_at_square_off: bool = True  # time value left at square-off (conservative) or at the signal time


@dataclass(frozen=True)
class Leg:
    side: str  # BUY | SELL
    quote: OptionQuote
    fill: Decimal  # expected fill per unit (ask side for a buy, bid side for a sell, plus slippage)

    def as_dict(self) -> dict:
        return {"side": self.side, "fill": str(self.fill)} | self.quote.as_dict()


@dataclass
class OptionSetup:
    structure: str  # LONG_CALL | LONG_PUT | BULL_PUT_SPREAD | BEAR_CALL_SPREAD
    mode: str  # BUY_OPTIONS | DEFINED_RISK_SELLING
    trading_date: date
    underlying: str
    expiry: date | None
    spot: Decimal | None
    legs: list[Leg] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    lot_size: int = 0
    entry_premium: Decimal | None = None  # long: entry fill; spread: net credit
    stop_premium: Decimal | None = None  # long only: modelled exit at the spot stop
    target_premium: Decimal | None = None  # long only, information
    risk_per_unit: Decimal | None = None  # long: stop distance + buffer; spread: width - credit
    buffer_per_unit: Decimal | None = None
    max_profit_per_unit: Decimal | None = None
    breakeven: Decimal | None = None
    margin_per_lot: Decimal | None = None
    pricing: dict = field(default_factory=dict)
    liquidity: dict = field(default_factory=dict)
    # Per-lot premium values for charges, filled by the builders: (buy value, sell value, orders) per lot.
    _charge_basis: tuple[Decimal, Decimal, int] | None = None
    lots_brokerage_per_order: Decimal = Decimal("20")

    @property
    def valid(self) -> bool:
        return not self.reasons

    @property
    def is_spread(self) -> bool:
        return self.mode == "DEFINED_RISK_SELLING"

    def charges_for(self, lots: int):
        buy, sell, orders = self._charge_basis
        return order_charges(buy * lots, sell * lots, orders, self.lots_brokerage_per_order, self.trading_date)

    def risk_for(self, lots: int) -> Decimal:
        """Counted risk in ₹ for `lots` lots, charges included (spec §11.2)."""
        return self.risk_per_unit * self.lot_size * lots + self.charges_for(lots).total

    def capital_for(self, lots: int) -> Decimal:
        """Long: premium outlay + charges. Spread: margin estimate + charges (never counted as risk)."""
        if self.is_spread:
            return self.margin_per_lot * lots + self.charges_for(lots).total
        return self.entry_premium * self.lot_size * lots + self.charges_for(lots).total

    def premium_at_risk_for(self, lots: int) -> Decimal | None:
        """Long options: the full premium, shown for information (spec §11.2)."""
        return None if self.is_spread else self.entry_premium * self.lot_size * lots

    def as_dict(self) -> dict:
        def s(x):
            return None if x is None else str(x)

        out = {"structure": self.structure, "mode": self.mode, "trading_date": self.trading_date.isoformat(),
               "underlying": self.underlying, "expiry": self.expiry.isoformat() if self.expiry else None,
               "spot": s(self.spot), "valid": self.valid, "reasons": list(self.reasons), "lot_size": self.lot_size,
               "entry_premium": s(self.entry_premium), "stop_premium": s(self.stop_premium),
               "target_premium": s(self.target_premium), "risk_per_unit": s(self.risk_per_unit),
               "buffer_per_unit": s(self.buffer_per_unit), "max_profit_per_unit": s(self.max_profit_per_unit),
               "breakeven": s(self.breakeven), "margin_per_lot": s(self.margin_per_lot),
               "legs": [leg.as_dict() for leg in self.legs], "pricing": self.pricing, "liquidity": self.liquidity}
        if self.valid and self._charge_basis:
            out["per_lot"] = {"risk": s(self.risk_for(1)), "capital": s(self.capital_for(1)),
                              "charges": self.charges_for(1).as_dict(),
                              "premium_at_risk": s(self.premium_at_risk_for(1))}
        return out


# ---- helpers ------------------------------------------------------------------------------------------------
def tick_up(x: Decimal, tick: Decimal) -> Decimal:
    return (x / tick).to_integral_value(rounding=ROUND_CEILING) * tick


def tick_down(x: Decimal, tick: Decimal) -> Decimal:
    return (x / tick).to_integral_value(rounding=ROUND_FLOOR) * tick


def liquidity_reasons(q: OptionQuote | None, p: SetupParams, now: datetime, buying: bool) -> list[str]:
    """Spec §10.1 step 4 and step 7: every leg must have a fresh two-sided quote, a tight spread and depth."""
    if q is None:
        return [CONTRACT_NOT_LISTED]
    if q.mid is None:
        return [NO_BID_ASK]
    out = []
    if (now - q.quote_ts).total_seconds() > p.max_quote_age_seconds:
        out.append(QUOTE_STALE)
    if q.spread / q.mid * 100 > p.max_bid_ask_spread_pct:
        out.append(SPREAD_TOO_WIDE)
    if (q.oi or 0) < p.min_open_interest:
        out.append(LOW_OPEN_INTEREST)
    if (q.volume or 0) < p.min_volume:
        out.append(LOW_VOLUME)
    price = q.ask if buying else q.bid
    if buying and not (p.min_premium <= price <= p.max_premium):
        out.append(PREMIUM_OUT_OF_RANGE)
    return out


def _liq_info(q: OptionQuote | None) -> dict:
    if q is None or q.mid is None:
        return {}
    return {"spread": str(q.spread), "spread_pct": f"{q.spread / q.mid * 100:.2f}", "oi": q.oi, "volume": q.volume,
            "quote_age_basis": q.quote_ts.isoformat()}


def _strike_for(chain: ChainSnapshot, policy: str, option_type: str) -> Decimal | None:
    atm = chain.atm_strike()
    if atm is None or policy == "ATM":
        return atm
    itm_step = -1 if option_type == "CE" else 1  # ITM call = lower strike, ITM put = higher strike
    return chain.offset_strike(atm, itm_step if policy == "ITM1" else -itm_step)


def _square_off_dt(d: date, p: SetupParams) -> datetime:
    return datetime.combine(d, p.square_off, tzinfo=IST)


# ---- long option -------------------------------------------------------------------------------------------
def build_long_option(chain: ChainSnapshot, direction: str, spot_stop: Decimal, spot_target: Decimal | None,
                      p: SetupParams, now: datetime) -> OptionSetup:
    option_type = "CE" if direction == "LONG" else "PE"
    d = now.astimezone(IST).date()
    st = OptionSetup("LONG_CALL" if option_type == "CE" else "LONG_PUT", "BUY_OPTIONS", d, chain.underlying,
                     chain.expiry, chain.spot, lots_brokerage_per_order=p.brokerage_per_order)
    strike = _strike_for(chain, p.strike_selection, option_type)
    q = chain.quote(strike, option_type) if strike is not None else None
    st.reasons = liquidity_reasons(q, p, now, buying=True)
    st.liquidity = _liq_info(q)
    if q is None or q.mid is None:
        return st
    c = q.contract
    st.lot_size = c.lot_size
    entry = tick_up(q.ask + p.entry_slippage_ticks * c.tick_size, c.tick_size)
    st.legs = [Leg("BUY", q, entry)]
    st.entry_premium = entry
    call = option_type == "CE"
    rate = float(p.risk_free_rate_pct) / 100
    exp_dt = expiry_datetime(c.expiry)
    t_now = years_between(now, exp_dt)
    t_exit = min(years_between(_square_off_dt(d, p), exp_dt), t_now) if p.reprice_at_square_off else t_now
    iv = implied_vol(float(q.bid), float(chain.spot), float(c.strike), t_now, rate, call)
    st.pricing = {"model": "BLACK_SCHOLES_REPRICE", "iv_source": "BID", "iv": None if iv is None else round(iv, 4),
                  "t_now_years": round(t_now, 6), "t_exit_years": round(t_exit, 6), "rate": rate,
                  "spot_stop": str(spot_stop), "spot_target": None if spot_target is None else str(spot_target),
                  "exit_side": "BID (model price less half the current spread)"}
    if iv is None:
        st.reasons.append(NO_OPTION_STOP)
        return st
    half_spread = q.spread / 2

    def exit_at(spot_level: Decimal, t: float) -> Decimal:
        theo = Decimal(str(bs_price(float(spot_level), float(c.strike), t, iv, rate, call)))
        return max(tick_down(theo - half_spread, c.tick_size), c.tick_size)

    # Stop: time value left at square-off (lower premium, wider risk). Target: time value now (higher premium,
    # harder to reach). Both sides are the conservative choice.
    stop = exit_at(spot_stop, t_exit)
    st.stop_premium = stop
    if spot_target is not None:
        st.target_premium = exit_at(spot_target, t_now)
        if st.target_premium <= entry:
            st.reasons.append(NO_OPTION_REWARD)
    distance = entry - stop
    if distance <= 0:
        st.reasons.append(NO_OPTION_STOP)
        return st
    if distance < q.spread * p.min_stop_to_spread_multiple:
        st.reasons.append(STOP_INSIDE_SPREAD)
    buffer = distance * p.gap_buffer_pct_of_stop / 100
    st.buffer_per_unit = buffer.quantize(Decimal("0.0001"))
    st.risk_per_unit = distance + buffer
    st.max_profit_per_unit = None  # unlimited in theory; the target premium is informational
    st.breakeven = c.strike + entry if call else c.strike - entry
    st._charge_basis = (entry * c.lot_size, stop * c.lot_size, 2)  # risk case: bought at entry, sold at the stop
    return st


# ---- credit spread -----------------------------------------------------------------------------------------
def build_credit_spread(chain: ChainSnapshot, direction: str, p: SetupParams, now: datetime) -> OptionSetup:
    bullish = direction == "LONG"
    option_type = "PE" if bullish else "CE"
    d = now.astimezone(IST).date()
    st = OptionSetup("BULL_PUT_SPREAD" if bullish else "BEAR_CALL_SPREAD", "DEFINED_RISK_SELLING", d,
                     chain.underlying, chain.expiry, chain.spot, lots_brokerage_per_order=p.brokerage_per_order)
    atm = chain.atm_strike()
    if atm is None:
        st.reasons = [QUOTE_UNAVAILABLE]
        return st
    # OTM for a put is below the spot; for a call, above.
    otm_step = -1 if bullish else 1
    short_k = atm if p.spread_short_strike == "ATM" else chain.offset_strike(atm, otm_step)
    long_k = chain.offset_strike(short_k, otm_step * p.spread_width_strikes) if short_k is not None else None
    sq = chain.quote(short_k, option_type) if short_k is not None else None
    lq = chain.quote(long_k, option_type) if long_k is not None else None
    st.reasons = sorted(set(liquidity_reasons(sq, p, now, buying=False) + liquidity_reasons(lq, p, now, buying=True)))
    st.liquidity = {"short": _liq_info(sq), "long": _liq_info(lq)}
    if sq is None or lq is None or sq.mid is None or lq.mid is None:
        return st
    tick = sq.contract.tick_size
    short_fill = max(tick_down(sq.bid - p.entry_slippage_ticks * tick, tick), tick)
    long_fill = tick_up(lq.ask + p.entry_slippage_ticks * tick, tick)
    st.legs = [Leg("SELL", sq, short_fill), Leg("BUY", lq, long_fill)]
    st.lot_size = sq.contract.lot_size
    credit = short_fill - long_fill
    width = abs(short_k - long_k)
    st.pricing = {"model": "WIDTH_BASED", "width": str(width), "short_strike": str(short_k),
                  "long_strike": str(long_k)}
    if credit <= 0:
        st.reasons.append(NO_NET_CREDIT)
        return st
    st.entry_premium = credit
    st.risk_per_unit = width - credit
    st.max_profit_per_unit = credit
    st.breakeven = short_k - credit if bullish else short_k + credit
    # Margin estimate: the full width per unit. The broker's SPAN margin with hedge benefit is usually close to
    # the maximum loss; using the width keeps the capital check on the conservative side.
    st.margin_per_lot = width * st.lot_size
    lot = st.lot_size
    # Charges at the maximum loss: open (sell short, buy long) and close (buy the short back at the long's
    # value plus the width, sell the long near zero): four orders.
    st._charge_basis = ((long_fill + width) * lot, short_fill * lot, 4)
    return st


def signal_age_ok(candle_close: datetime, now: datetime, max_age_seconds: int) -> bool:
    return 0 <= (now - candle_close).total_seconds() <= max_age_seconds


def max_lots_by(cap: Decimal, setup: OptionSetup, max_lots: int) -> int:
    """Largest lot count whose counted risk fits `cap` (0 if none)."""
    if setup.risk_per_unit is None or setup.lot_size == 0:
        return 0
    approx = int(math.floor(cap / (setup.risk_per_unit * setup.lot_size))) if setup.risk_per_unit > 0 else max_lots
    n = min(max(approx, 0), max_lots)
    while n > 0 and setup.risk_for(n) > cap:
        n -= 1
    return n

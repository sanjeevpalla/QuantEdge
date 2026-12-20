"""Black-Scholes repricing used to turn a spot stop into an option stop (spec §10.1 step 6, §11.2).

The spec forbids assuming the premium moves by delta x spot move. Instead the option is fully repriced at the
spot stop level, with:

- volatility implied from the live *bid* (the lower of the two quotes gives the lower implied volatility, so
  the repriced stop premium is lower and the counted risk larger), and
- time to expiry measured to the day's square-off time, not to now (less time value left also lowers the
  repriced premium: the conservative side for a long option held until the stop is hit).

The result is still an estimate: the 20% slippage/gap buffer (§11.2) is added on top, and stop overruns are
recorded when positions close (Phase 6).
"""

import math
from datetime import datetime, time

from app.core.clock import IST

MINUTES_PER_YEAR = 365 * 24 * 60
EXPIRY_TIME = time(15, 30)


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(spot: float, strike: float, t_years: float, vol: float, rate: float, call: bool) -> float:
    """European Black-Scholes price (index options are European, cash-settled)."""
    intrinsic = max(spot - strike, 0.0) if call else max(strike - spot, 0.0)
    if t_years <= 0 or vol <= 0:
        return intrinsic
    sd = vol * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * t_years) / sd
    d2 = d1 - sd
    disc = math.exp(-rate * t_years)
    if call:
        return spot * _ncdf(d1) - strike * disc * _ncdf(d2)
    return strike * disc * _ncdf(-d2) - spot * _ncdf(-d1)


def implied_vol(price: float, spot: float, strike: float, t_years: float, rate: float, call: bool) -> float | None:
    """Bisection on volatility between 0.1% and 500%. None when the price is outside the model's range
    (for example below intrinsic value), which makes the setup unpriceable."""
    lo, hi = 0.001, 5.0
    if t_years <= 0 or not (bs_price(spot, strike, t_years, lo, rate, call) <= price
                            <= bs_price(spot, strike, t_years, hi, rate, call)):
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if bs_price(spot, strike, t_years, mid, rate, call) < price:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-6:
            break
    return (lo + hi) / 2


def years_between(start: datetime, end: datetime) -> float:
    return max((end - start).total_seconds() / 60, 0.0) / MINUTES_PER_YEAR


def expiry_datetime(expiry_date) -> datetime:
    return datetime.combine(expiry_date, EXPIRY_TIME, tzinfo=IST)

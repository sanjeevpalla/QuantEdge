"""Historical contract discovery (spec §12.3): which expiry and strikes were listed on a past date."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.backtest.reference import lot_size
from app.broker.fyers.symbols import contract_key, option_symbol
from app.options.chain import ContractInfo

TICK = Decimal("0.05")  # NSE index options tick; recorded in every run's assumptions


@dataclass(frozen=True)
class ExpiryCalendar:
    underlying: str
    expiries: tuple[date, ...]  # option expiries, sorted
    monthly: frozenset[date]

    def nearest(self, day: date, min_days: int = 0) -> date | None:
        """NEAREST_VALID_LISTED as of `day`: the first expiry at least `min_days` away. Using the calendar of
        expiries that existed (not today's) avoids survivorship bias."""
        for e in self.expiries:
            if (e - day).days >= min_days:
                return e
        return None


def strikes_from_symbols(
    underlying: str, expiry: date, monthly: bool, symbols: list[str]
) -> dict[tuple[Decimal, str], str]:
    """(strike, CE|PE) -> provider symbol, for the symbols of one expiry. Symbols whose prefix does not match
    the expiry (another series) are ignored."""
    prefix = option_symbol(underlying, expiry, 0, "CE", monthly)[: -len("0CE")]
    pat = re.compile(re.escape(prefix) + r"(\d+(?:\.\d+)?)(CE|PE)$")
    out = {}
    for s in symbols:
        m = pat.match(s)
        if m:
            out[(Decimal(m.group(1)), m.group(2))] = s
    return out


def contract_info(underlying: str, expiry: date, strike: Decimal, option_type: str, symbol: str) -> ContractInfo | None:
    lot = lot_size(underlying, expiry)
    if lot is None:
        return None
    return ContractInfo(
        contract_key("NSE", underlying, "OPT", expiry, strike, option_type),
        symbol,
        underlying,
        expiry,
        strike,
        option_type,
        lot,
        TICK,
    )


def window(strikes: list[Decimal], spot: Decimal, each_side: int) -> list[Decimal]:
    """The listed strikes nearest `spot`: ATM (tie to the lower strike) and `each_side` on either side."""
    s = sorted(strikes)
    if not s:
        return []
    atm = min(s, key=lambda k: (abs(k - spot), k))
    i = s.index(atm)
    return s[max(0, i - each_side) : i + each_side + 1]

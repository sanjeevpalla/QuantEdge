"""Option-chain snapshot: live quotes mapped to stable contract keys (spec §7.2, §10.1 steps 1-2)."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from app.core.clock import IST


@dataclass(frozen=True)
class ContractInfo:
    """Instrument-master facts for one listed option (from `instruments` + current `instrument_versions`)."""

    contract_key: str
    provider_symbol: str
    underlying: str
    expiry: date
    strike: Decimal
    option_type: str  # CE | PE
    lot_size: int
    tick_size: Decimal


@dataclass(frozen=True)
class OptionQuote:
    contract: ContractInfo
    bid: Decimal | None
    ask: Decimal | None
    ltp: Decimal | None
    oi: int | None
    volume: int | None
    quote_ts: datetime  # when the quote was taken (UTC)

    @property
    def mid(self) -> Decimal | None:
        if self.bid and self.ask and self.bid > 0 and self.ask > 0:
            return (self.bid + self.ask) / 2
        return None

    @property
    def spread(self) -> Decimal | None:
        return self.ask - self.bid if self.mid is not None else None

    def as_dict(self) -> dict:
        c = self.contract
        return {"contract_key": c.contract_key, "symbol": c.provider_symbol, "strike": str(c.strike),
                "option_type": c.option_type, "expiry": c.expiry.isoformat(), "lot_size": c.lot_size,
                "tick_size": str(c.tick_size), "bid": _s(self.bid), "ask": _s(self.ask), "ltp": _s(self.ltp),
                "oi": self.oi, "volume": self.volume, "quote_ts": self.quote_ts.isoformat()}


def _s(x) -> str | None:
    return None if x is None else str(x)


@dataclass(frozen=True)
class ChainSnapshot:
    underlying: str
    expiry: date
    spot: Decimal
    fetched_at: datetime
    quotes: tuple[OptionQuote, ...]
    source: str
    unmapped_symbols: tuple[str, ...] = field(default=())  # quoted by the provider but absent from the master

    def strikes(self) -> list[Decimal]:
        return sorted({q.contract.strike for q in self.quotes})

    def quote(self, strike: Decimal, option_type: str) -> OptionQuote | None:
        for q in self.quotes:
            if q.contract.strike == strike and q.contract.option_type == option_type:
                return q
        return None

    def atm_strike(self) -> Decimal | None:
        """Listed strike nearest the spot; a tie goes to the lower strike."""
        strikes = self.strikes()
        return min(strikes, key=lambda k: (abs(k - self.spot), k)) if strikes else None

    def offset_strike(self, base: Decimal, steps: int) -> Decimal | None:
        """The listed strike `steps` places above (positive) or below (negative) `base`."""
        strikes = self.strikes()
        if base not in strikes:
            return None
        i = strikes.index(base) + steps
        return strikes[i] if 0 <= i < len(strikes) else None


def select_expiry(listed: list[date], today: date, min_days_to_expiry: int = 0) -> date | None:
    """NEAREST_VALID_LISTED: the first listed expiry at least `min_days_to_expiry` days away."""
    ok = sorted(e for e in listed if (e - today).days >= min_days_to_expiry)
    return ok[0] if ok else None


def _dec(v) -> Decimal | None:
    if v is None or v == "" or v == 0:
        return None
    return Decimal(str(v))


def parse_fyers_chain(payload: dict, contracts: dict[str, ContractInfo], underlying: str, expiry: date,
                      fetched_at: datetime) -> ChainSnapshot:
    """Parse a FYERS `/options-chain-v3` response. Rows are kept only when the instrument master knows the
    symbol and its expiry matches; a zero bid or ask is recorded as missing, never as a price."""
    if payload.get("s") != "ok":
        raise ValueError(f"option chain error: {payload.get('message') or payload.get('code')}")
    rows = payload.get("data", {}).get("optionsChain", [])
    spot = None
    quotes: list[OptionQuote] = []
    unmapped: list[str] = []
    for r in rows:
        if r.get("strike_price", -1) == -1 or not r.get("option_type"):
            spot = _dec(r.get("ltp"))
            continue
        info = contracts.get(r.get("symbol", ""))
        if info is None or info.expiry != expiry:
            unmapped.append(r.get("symbol", ""))
            continue
        quotes.append(OptionQuote(info, _dec(r.get("bid")), _dec(r.get("ask")), _dec(r.get("ltp")),
                                  r.get("oi"), r.get("volume"), fetched_at))
    if spot is None:
        raise ValueError("option chain has no underlying row")
    return ChainSnapshot(underlying, expiry, spot, fetched_at, tuple(quotes), "FYERS", tuple(unmapped))


def trading_date_of(ts: datetime) -> date:
    return ts.astimezone(IST).date()

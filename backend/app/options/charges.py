"""Round-trip charges for NSE index options (spec §3.1, §11.2: risk includes estimated costs).

Statutory rates change over time, so they are dated: a trade uses the schedule in force on its trading date.
Rates verified against https://fyers.in/charges-list (page generated 2026-12-15). Brokerage is a setting
(FYERS Standard ₹20 per executed order; Prime is lower), so the default stays conservative.

Rates before 2026-04-01 are recorded only for STT (0.10% on sell premium). Older exchange charges differed
(NSE revised them on 2024-10-01); a backtest before that date uses the oldest schedule here and reports that
its costs are approximate (`ChargeSchedule.approximate`).
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CRORE = Decimal("10000000")


@dataclass(frozen=True)
class ChargeSchedule:
    effective_from: date
    stt_sell_pct: Decimal  # % of sell-side premium
    exchange_txn_pct: Decimal  # % of premium, both sides (NSE)
    clearing_pct: Decimal  # % of premium, both sides
    sebi_per_crore: Decimal  # ₹ per crore of premium turnover
    ipft_per_crore: Decimal  # ₹ per crore of premium turnover (NSE investor protection fund)
    stamp_buy_pct: Decimal  # % of buy-side premium
    gst_pct: Decimal  # on brokerage + exchange + clearing + SEBI + IPFT
    source: str


SCHEDULES: tuple[ChargeSchedule, ...] = (
    ChargeSchedule(date(2024, 10, 1), Decimal("0.10"), Decimal("0.03553"), Decimal("0.009"), Decimal("10"),
                   Decimal("0.01"), Decimal("0.003"), Decimal("18"), "STT 0.10% before Budget 2026 change"),
    ChargeSchedule(date(2026, 4, 1), Decimal("0.15"), Decimal("0.0355299"), Decimal("0.009"), Decimal("10"),
                   Decimal("0.01"), Decimal("0.003"), Decimal("18"), "fyers.in/charges-list, 2026-12-15"),
)


def schedule_for(d: date) -> tuple[ChargeSchedule, bool]:
    """The schedule in force on `d`, and whether it is approximate (d is older than every recorded schedule)."""
    eligible = [s for s in SCHEDULES if s.effective_from <= d]
    if eligible:
        return eligible[-1], False
    return SCHEDULES[0], True


def _r2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Charges:
    brokerage: Decimal
    stt: Decimal
    exchange: Decimal
    clearing: Decimal
    sebi: Decimal
    ipft: Decimal
    stamp: Decimal
    gst: Decimal
    approximate: bool

    @property
    def total(self) -> Decimal:
        return _r2(self.brokerage + self.stt + self.exchange + self.clearing + self.sebi + self.ipft + self.stamp
                   + self.gst)

    def as_dict(self) -> dict:
        return {k: str(_r2(getattr(self, k))) for k in
                ("brokerage", "stt", "exchange", "clearing", "sebi", "ipft", "stamp", "gst")} | {
            "total": str(self.total), "approximate": self.approximate}


def order_charges(buy_value: Decimal, sell_value: Decimal, orders: int, brokerage_per_order: Decimal,
                  d: date) -> Charges:
    """Charges for `orders` executed orders with total buy and sell premium values (₹, premium x quantity)."""
    s, approx = schedule_for(d)
    turnover = buy_value + sell_value
    brokerage = brokerage_per_order * orders
    exchange = turnover * s.exchange_txn_pct / 100
    clearing = turnover * s.clearing_pct / 100
    sebi = turnover * s.sebi_per_crore / CRORE
    ipft = turnover * s.ipft_per_crore / CRORE
    gst = (brokerage + exchange + clearing + sebi + ipft) * s.gst_pct / 100
    return Charges(brokerage=brokerage, stt=sell_value * s.stt_sell_pct / 100, exchange=exchange, clearing=clearing,
                   sebi=sebi, ipft=ipft, stamp=buy_value * s.stamp_buy_pct / 100, gst=gst, approximate=approx)

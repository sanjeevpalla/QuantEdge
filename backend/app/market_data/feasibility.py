"""Phase 0 data-feasibility check (spec §19 Phase 0 items 1-3).

Pulls recent spot candles and a small sample of expired option contracts from FYERS, stores them with
coverage rows, and writes a report to data/reports. On FYERS Standard keep the option sample small: it allows
only 10 expired-contract intraday requests a day. Prime allows far more, rate-limited per minute.
"""

import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.broker.fyers.history import FyersHistoryClient
from app.broker.fyers.symbols import INDEX_SYMBOLS, contract_key, option_symbol
from app.broker.interfaces import InstrumentSpec
from app.core.clock import now_utc
from app.core.config import Settings
from app.market_data.ingest import IngestReport, ingest_range
from app.market_data.instruments import get_or_create

STRIKE_STEP = {"NIFTY": Decimal(50), "BANKNIFTY": Decimal(100)}
SPOT_SYMBOL = {v: k for k, v in INDEX_SYMBOLS.items()}


@dataclass
class OptionSample:
    underlying: str
    expiry: date
    monthly: bool
    strikes_each_side: int = 1


@dataclass
class FeasibilityReport:
    generated_at: str
    spot: list[dict] = field(default_factory=list)
    options: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _summary(r: IngestReport, **extra) -> dict:
    counts: dict[str, int] = {}
    for st in r.statuses.values():
        counts[st] = counts.get(st, 0) + 1
    return {"symbol": r.symbol, "timeframe": r.timeframe, "days_requested": len(r.requested_days),
            "days_already_stored": len(r.skipped_days), "requests": r.requests_made, "status_counts": counts,
            "error": r.error, **extra}


def round_to_strike(price: Decimal, step: Decimal) -> Decimal:
    return (price / step).quantize(Decimal(1)) * step


def run(db: Session, settings: Settings, client: FyersHistoryClient, spot_days: int,
        samples: list[OptionSample], max_option_requests: int) -> FeasibilityReport:
    report = FeasibilityReport(generated_at=now_utc().isoformat())
    today = now_utc().date()

    for underlying, symbol in SPOT_SYMBOL.items():
        spec = InstrumentSpec(contract_key("NSE", underlying, "INDEX"), "NSE", underlying, "INDEX", symbol, None,
                              0, Decimal("0.05"))
        inst = get_or_create(db, spec)
        r = ingest_range(db, client.get_history, "FYERS", inst.id, symbol, "5m", today - timedelta(days=spot_days),
                         today - timedelta(days=1), settings.raw_archive_dir)
        report.spot.append(_summary(r))
        db.commit()

    used = 0
    for sample in samples:
        spot = client.get_history(SPOT_SYMBOL[sample.underlying], "1d", sample.expiry - timedelta(days=7),
                                  sample.expiry)
        if spot.status != "ok":
            report.notes.append(f"{sample.underlying} {sample.expiry}: no spot daily close ({spot.error})")
            continue
        atm = round_to_strike(spot.candles[-1].close, STRIKE_STEP[sample.underlying])
        strikes = [atm + STRIKE_STEP[sample.underlying] * k
                   for k in range(-sample.strikes_each_side, sample.strikes_each_side + 1)]
        for strike in strikes:
            for opt in ("CE", "PE"):
                if used >= max_option_requests:
                    report.notes.append(f"stopped at {max_option_requests} expired-contract requests")
                    return report
                sym = option_symbol(sample.underlying, sample.expiry, strike, opt, sample.monthly)
                spec = InstrumentSpec(contract_key("NSE", sample.underlying, "OPT", sample.expiry, strike, opt),
                                      "NSE", sample.underlying, "OPT", sym, None, 0, Decimal("0.05"),
                                      sample.expiry, strike, opt)
                inst = get_or_create(db, spec)
                r = ingest_range(db, client.get_contract_history, "FYERS", inst.id, sym, "5m",
                                 sample.expiry - timedelta(days=6), sample.expiry, settings.raw_archive_dir)
                used += r.requests_made
                report.options.append(_summary(r, expiry=sample.expiry.isoformat(), atm=str(atm)))
                db.commit()
    return report


def write_report(report: FeasibilityReport, settings: Settings) -> tuple[str, str]:
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = report.generated_at[:19].replace(":", "").replace("-", "")
    jpath = settings.reports_dir / f"feasibility_{stamp}.json"
    jpath.write_text(json.dumps(asdict(report), indent=2, default=str))
    lines = [f"# Data feasibility report ({report.generated_at})", "", "## Spot (FYERS history, 5m)", "",
             "| Symbol | Days | Already stored | Status counts | Error |", "|---|---|---|---|---|"]
    lines += [f"| {s['symbol']} | {s['days_requested']} | {s['days_already_stored']} | {s['status_counts']} | "
              f"{s['error'] or ''} |" for s in report.spot]
    lines += ["", "## Expired options (FYERS fno_historical_data, 5m)", "",
              "| Symbol | Expiry | Days | Status counts | Error |", "|---|---|---|---|---|"]
    lines += [f"| {o['symbol']} | {o['expiry']} | {o['days_requested']} | {o['status_counts']} | "
              f"{o['error'] or ''} |" for o in report.options]
    if report.notes:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in report.notes]
    lines += ["", "Weekdays that are exchange holidays show as EMPTY. COMPLETE = all 75 five-minute candles."]
    mpath = settings.reports_dir / f"feasibility_{stamp}.md"
    mpath.write_text("\n".join(lines) + "\n")
    return str(jpath), str(mpath)

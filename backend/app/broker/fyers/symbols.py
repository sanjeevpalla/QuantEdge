"""FYERS symbol master: download, archive, parse (spec §7.3).

The public CSVs have no header row. Column layout, checked against the live NSE_FO.csv on 2026-12-20:
0 fytoken, 1 description, 2 exchange instrument type, 3 lot size, 4 tick size, 5 ISIN,
6 trading session, 7 last update date, 8 expiry (epoch, 15:30 IST), 9 symbol ticker (e.g. NSE:NIFTY26D2220000CE),
10 exchange code, 11 segment code, 12 scrip code, 13 underlying symbol, 14 underlying scrip code,
15 strike (-1.0 when not an option), 16 option type (CE | PE | XX), 17 underlying fytoken, 18-20 unused here.
"""

import csv
import gzip
import hashlib
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx

from app.broker.interfaces import InstrumentSpec
from app.core.clock import epoch_to_ist_date

PROVIDER = "FYERS"
SEGMENT_URLS = {
    "NSE_FO": "https://public.fyers.in/sym_details/NSE_FO.csv",
    "NSE_CM": "https://public.fyers.in/sym_details/NSE_CM.csv",
}
# FINNIFTY and MIDCPNIFTY are stored for research data (2026-12-22); index-signal strategies use NIFTY/BANKNIFTY,
# premium-breakout strategies may use all four (2026-12-23).
DATA_UNDERLYINGS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY")  # index history is stored for all of these
UNDERLYINGS = set(DATA_UNDERLYINGS)
INDEX_SYMBOLS = {"NSE:NIFTY50-INDEX": "NIFTY", "NSE:NIFTYBANK-INDEX": "BANKNIFTY", "NSE:FINNIFTY-INDEX": "FINNIFTY",
                 "NSE:MIDCPNIFTY-INDEX": "MIDCPNIFTY"}
EXPECTED_COLUMNS = 21


class SymbolMasterFormatError(ValueError):
    pass


@dataclass(frozen=True)
class ArchivedMaster:
    segment: str
    source_url: str
    archive_path: Path
    sha256: str
    content: bytes


def contract_key(exchange: str, underlying: str, instrument_type: str, expiry: date | None = None,
                 strike: Decimal | None = None, option_type: str | None = None) -> str:
    """Provider-independent identity, e.g. NSE:NIFTY:OPT:2026-12-22:20000:CE."""
    parts = [exchange, underlying, instrument_type]
    if expiry:
        parts.append(expiry.isoformat())
    if strike is not None:
        parts.append(format(strike.normalize(), "f"))
    if option_type:
        parts.append(option_type)
    return ":".join(parts)


def download_and_archive(segment: str, symbols_dir: Path, snapshot_date: date,
                         client: httpx.Client | None = None) -> ArchivedMaster:
    url = SEGMENT_URLS[segment]
    own = client is None
    client = client or httpx.Client(timeout=60)
    try:
        resp = client.get(url)
        resp.raise_for_status()
        content = resp.content
    finally:
        if own:
            client.close()
    digest = hashlib.sha256(content).hexdigest()
    target = symbols_dir / PROVIDER.lower() / snapshot_date.isoformat() / f"{segment}.csv.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(gzip.compress(content))
    return ArchivedMaster(segment, url, target, digest, content)


def parse_master(content: bytes) -> tuple[list[InstrumentSpec], int]:
    """Return NIFTY/BANKNIFTY index, futures and option specs, and the total row count."""
    text = content.decode("utf-8-sig")
    specs: list[InstrumentSpec] = []
    total = 0
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        total += 1
        if len(row) != EXPECTED_COLUMNS:
            raise SymbolMasterFormatError(f"row {total}: expected {EXPECTED_COLUMNS} columns, got {len(row)}")
        spec = _parse_row(row)
        if spec:
            specs.append(spec)
    return specs, total


def _parse_row(row: list[str]) -> InstrumentSpec | None:
    ticker = row[9]
    exchange = ticker.split(":", 1)[0]
    lot = int(row[3] or 0)
    tick = Decimal(row[4] or "0")
    token = row[0] or None

    if ticker in INDEX_SYMBOLS:
        und = INDEX_SYMBOLS[ticker]
        return InstrumentSpec(contract_key(exchange, und, "INDEX"), exchange, und, "INDEX", ticker, token,
                              lot, tick)

    underlying = row[13]
    if underlying not in UNDERLYINGS or not row[8]:
        return None
    expiry = epoch_to_ist_date(int(row[8]))
    opt = row[16]
    if opt in ("CE", "PE"):
        strike = Decimal(row[15])
        return InstrumentSpec(contract_key(exchange, underlying, "OPT", expiry, strike, opt), exchange,
                              underlying, "OPT", ticker, token, lot, tick, expiry, strike, opt)
    if ticker.endswith("FUT"):
        return InstrumentSpec(contract_key(exchange, underlying, "FUT", expiry), exchange, underlying, "FUT",
                              ticker, token, lot, tick, expiry)
    return None


_WEEKLY_MONTH_CODE = {1: "1", 2: "2", 3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8", 9: "9",
                      10: "O", 11: "N", 12: "D"}
_MONTH_ABBR = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def option_symbol(underlying: str, expiry: date, strike: Decimal | int, option_type: str, monthly: bool,
                  exchange: str = "NSE") -> str:
    """Build a FYERS option ticker, including for expired contracts.

    Monthly: NSE:NIFTY25MAR23000CE (as in the FYERS expired-data docs).
    Weekly:  NSE:NIFTY26D2220000CE (YY, month code 1-9/O/N/D, DD), as in the live symbol master.
    """
    if option_type not in ("CE", "PE"):
        raise ValueError("option_type must be CE or PE")
    strike_txt = format(Decimal(strike).normalize(), "f")
    yy = f"{expiry.year % 100:02d}"
    if monthly:
        middle = f"{yy}{_MONTH_ABBR[expiry.month - 1]}"
    else:
        middle = f"{yy}{_WEEKLY_MONTH_CODE[expiry.month]}{expiry.day:02d}"
    return f"{exchange}:{underlying}{middle}{strike_txt}{option_type}"

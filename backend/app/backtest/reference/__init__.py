"""Dated reference data the backtest needs and providers do not supply (lot sizes)."""

from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

LOT_SIZES_FILE = Path(__file__).with_name("lot_sizes.yaml")


@lru_cache
def _lot_table() -> tuple[dict[str, list[tuple[date, int]]], dict[tuple[str, date], int | None]]:
    raw = yaml.safe_load(LOT_SIZES_FILE.read_text(encoding="utf-8"))
    out: dict[str, list[tuple[date, int]]] = {}
    exceptions: dict[tuple[str, date], int | None] = {}
    for und, rows in raw.items():
        entries = sorted((r["from_expiry"], int(r["lot_size"])) for r in rows)
        if any(not r.get("source") for r in rows):
            raise ValueError(f"lot size entry for {und} has no source")
        for r in rows:
            for e in r.get("exceptions", []):
                if not e.get("source"):
                    raise ValueError(f"lot size exception {und} {e.get('expiry')} has no source")
                exceptions[(und, e["expiry"])] = None if e["lot_size"] is None else int(e["lot_size"])
        out[und] = entries
    return out, exceptions


def lot_size(underlying: str, expiry: date) -> int | None:
    """Lot size of a contract expiring on `expiry`, or None when no entry covers it or the sources leave it
    unclear (an exception with no lot)."""
    table, exceptions = _lot_table()
    if (underlying, expiry) in exceptions:
        return exceptions[(underlying, expiry)]
    entries = [lot for start, lot in table.get(underlying, []) if start <= expiry]
    return entries[-1] if entries else None


def lot_table_hash() -> str:
    import hashlib

    return hashlib.sha256(LOT_SIZES_FILE.read_bytes()).hexdigest()[:16]

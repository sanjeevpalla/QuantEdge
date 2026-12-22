from datetime import date
from decimal import Decimal

import pytest

from app.broker.fyers.symbols import SymbolMasterFormatError, contract_key, option_symbol, parse_master

# Rows copied from the live FYERS NSE_FO.csv / NSE_CM.csv (2026-12-18 update).
FO = b"""101126122958872,BANKNIFTY 29 Dec 26 FUT,11,30,0.2,,0915-1545|1815-1915:,2026-12-18,1798538400,NSE:BANKNIFTY26DECFUT,10,11,58872,BANKNIFTY,26009,-1.0,XX,101000000026009,None,0,0.0
101126122235028,NIFTY 22 Dec 26 20000 CE,14,65,0.05,,0915-1545|1815-1915:,2026-12-18,1797933600,NSE:NIFTY26D2220000CE,10,11,35028,NIFTY,26000,20000.0,CE,101000000026000,None,0,0.0
101126122935001,BANKNIFTY 29 Dec 26 69400 PE,14,30,0.05,,0915-1545|1815-1915:,2026-12-18,1798538400,NSE:BANKNIFTY26DEC69400PE,10,11,35001,BANKNIFTY,26009,69400.0,PE,101000000026009,None,0,0.0
101126122299999,FINNIFTY 22 Dec 26 20000 CE,14,60,0.05,,0915-1545|1815-1915:,2026-12-18,1797933600,NSE:FINNIFTY26D2220000CE,10,11,99999,FINNIFTY,26037,20000.0,CE,101000000026037,None,0,0.0
"""
CM = b"""101000000026000,NIFTY50-INDEX,10,0,0.05,,0915-1540|1815-1915:,2026-12-18,,NSE:NIFTY50-INDEX,10,10,26000,NIFTY,26000,-1.0,XX,101000000026000,None,0,0.0
101000000026009,NIFTYBANK-INDEX,10,0,0.05,,0915-1540|1815-1915:,2026-12-18,,NSE:NIFTYBANK-INDEX,10,10,26009,BANKNIFTY,26009,-1.0,XX,101000000026009,None,0,0.0
"""


def test_parse_fo_keeps_the_supported_indices():
    specs, total = parse_master(FO)
    assert total == 4
    keys = {s.contract_key for s in specs}
    assert keys == {
        "NSE:BANKNIFTY:FUT:2026-12-29",
        "NSE:NIFTY:OPT:2026-12-22:20000:CE",
        "NSE:BANKNIFTY:OPT:2026-12-29:69400:PE",
        "NSE:FINNIFTY:OPT:2026-12-22:20000:CE",  # research data since 2026-12-22
    }
    nifty = next(s for s in specs if s.option_type == "CE" and s.underlying == "NIFTY")
    assert nifty.lot_size == 65
    assert nifty.tick_size == Decimal("0.05")
    assert nifty.expiry == date(2026, 12, 22)  # epoch is 15:30 IST on expiry day
    assert nifty.provider_symbol == "NSE:NIFTY26D2220000CE"


def test_parse_cm_indices():
    specs, _ = parse_master(CM)
    assert {(s.underlying, s.instrument_type, s.contract_key) for s in specs} == {
        ("NIFTY", "INDEX", "NSE:NIFTY:INDEX"),
        ("BANKNIFTY", "INDEX", "NSE:BANKNIFTY:INDEX"),
    }


def test_unexpected_column_count_is_rejected():
    with pytest.raises(SymbolMasterFormatError):
        parse_master(b"1,2,3\n")


def test_contract_key_strike_formatting():
    assert contract_key("NSE", "NIFTY", "OPT", date(2026, 12, 22), Decimal("20000.0"), "CE") == \
        "NSE:NIFTY:OPT:2026-12-22:20000:CE"
    assert contract_key("NSE", "NIFTY", "OPT", date(2026, 12, 22), Decimal("19987.5"), "PE").endswith(":19987.5:PE")


@pytest.mark.parametrize(("args", "expected"), [
    (("NIFTY", date(2026, 12, 22), 20000, "CE", False), "NSE:NIFTY26D2220000CE"),   # live master, weekly
    (("BANKNIFTY", date(2026, 12, 29), 69400, "PE", True), "NSE:BANKNIFTY26DEC69400PE"),  # live master, monthly
    (("NIFTY", date(2025, 3, 27), 23000, "CE", True), "NSE:NIFTY25MAR23000CE"),      # FYERS docs example
    (("NIFTY", date(2026, 1, 6), 25000, "PE", False), "NSE:NIFTY2610625000PE"),
    (("NIFTY", date(2026, 10, 6), 25000, "PE", False), "NSE:NIFTY26O0625000PE"),
])
def test_option_symbol(args, expected):
    assert option_symbol(*args) == expected

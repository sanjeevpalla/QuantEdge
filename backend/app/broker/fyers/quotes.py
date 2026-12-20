"""FYERS live option-chain quotes (market data only; V1 never calls order endpoints)."""

from datetime import date, datetime
from pathlib import Path

from fyers_apiv3 import fyersModel

from app.core.clock import IST
from app.options.pricing import EXPIRY_TIME


def expiry_timestamp(expiry: date) -> int:
    """FYERS identifies an expiry by the epoch seconds of 15:30 IST on the expiry date."""
    return int(datetime.combine(expiry, EXPIRY_TIME, tzinfo=IST).timestamp())


class FyersQuoteClient:
    provider = "FYERS"

    def __init__(self, client_id: str, access_token: str, log_dir: Path):
        log_dir.mkdir(parents=True, exist_ok=True)
        self._fyers = fyersModel.FyersModel(client_id=client_id, token=access_token, is_async=False,
                                            log_path=str(log_dir))

    def option_chain(self, index_symbol: str, expiry: date, strike_count: int) -> dict:
        return self._fyers.optionchain(data={"symbol": index_symbol, "strikecount": strike_count,
                                             "timestamp": str(expiry_timestamp(expiry))})

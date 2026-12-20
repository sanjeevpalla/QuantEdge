"""Market-time helpers. Market logic always uses Asia/Kolkata; storage is UTC."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)


def now_utc() -> datetime:
    return datetime.now(UTC)


def epoch_to_utc(ts: int | float) -> datetime:
    return datetime.fromtimestamp(ts, tz=UTC)


def epoch_to_ist_date(ts: int | float) -> date:
    return datetime.fromtimestamp(ts, tz=IST).date()


def ist_trading_date(dt: datetime) -> date:
    return dt.astimezone(IST).date()


def in_regular_session(dt: datetime) -> bool:
    """True for a bar starting inside 09:15-15:30 IST. Derivatives now print bars after 15:30; those are kept
    in storage but never count toward a complete session."""
    return SESSION_OPEN <= dt.astimezone(IST).time() < SESSION_CLOSE


def expected_session_candles(timeframe_minutes: int) -> int:
    """Number of candles in a full 09:15-15:30 NSE session (75 for 5-minute candles)."""
    minutes = (SESSION_CLOSE.hour * 60 + SESSION_CLOSE.minute) - (SESSION_OPEN.hour * 60 + SESSION_OPEN.minute)
    return minutes // timeframe_minutes

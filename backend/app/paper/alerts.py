"""Alerts (spec §14.1): plain-text messages, one row per dedupe key, delivered to Telegram when configured.

Messages are built only for setups that passed the risk engine and for paper-position events; a rejected
candidate never produces an alert. Delivery status is stored on every row (SENT, FAILED, SKIPPED).
"""

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.clock import IST, now_utc
from app.core.config import get_settings
from app.db.models import Alert
from app.settings.service import get_active

PAPER_IDEA_LABEL = "PAPER TRADE IDEA — NOT EXECUTED"
PAPER_LABEL = "PAPER — NO REAL ORDER"
MAX_ATTEMPTS = 5

# kinds
SETUP_APPROVED = "SETUP_APPROVED"
PAPER_ENTRY = "PAPER_ENTRY"
PAPER_EXIT = "PAPER_EXIT"
PAPER_TRAIL = "PAPER_TRAIL"
DATA_DISCONNECT = "DATA_DISCONNECT"
DATA_RECONNECTED = "DATA_RECONNECTED"
PAPER_PAUSED = "PAPER_PAUSED"
TEST = "TEST"

Sender = Callable[[str], None]


def ist(ts: datetime) -> str:
    return ts.astimezone(IST).strftime("%H:%M")


def inr(x: Decimal | str | None) -> str:
    if x is None:
        return "—"
    return f"₹{Decimal(x):,.2f}"


def setup_message(sig, setup, decision, chain_fetched_at: datetime | None, flags: list[str]) -> str:
    """Spec §14.1 payload for a confirmed, risk-approved setup."""
    target = sig.targets[0] if sig.targets else None
    legs = "\n".join(f"  {leg.side} {leg.quote.contract.provider_symbol} ({leg.quote.contract.strike:g} "
                     f"{leg.quote.contract.option_type}) @ {leg.fill}" for leg in setup.legs)
    q = decision.quantity
    max_profit = setup.max_profit_per_unit * q if setup.max_profit_per_unit is not None else None
    loss_label = "Max loss" if setup.is_spread else "Loss at initial stop"
    versions = ", ".join(f"{k}@{v}" for k, v in sorted(sig.rule_versions.items()))
    lines = [
        PAPER_IDEA_LABEL,
        f"{sig.underlying} {sig.direction} — {' + '.join(sig.strategy_ids)} ({versions})",
        f"Signal candle {ist(sig.candle_ts)} IST · spot entry {sig.entry} · stop {sig.stop}"
        + (f" · target {target['price']} ({target['name']})" if target else ""),
        f"{setup.structure.replace('_', ' ').title()} · expiry {setup.expiry}",
        legs,
        f"{'Credit' if setup.is_spread else 'Premium'} {setup.entry_premium} · {decision.lots} lot(s) = {q} units",
        f"{loss_label} {inr(decision.risk_inr)} · max profit {inr(max_profit) if max_profit is not None else 'open'}"
        f" · breakeven {setup.breakeven}",
        f"Est. charges {inr(decision.charges_inr)}"
        + ("" if setup.is_spread else " · 2R is a reference; the stop trails behind pivots, exit on stop or "
           "square-off"),
    ]
    if setup.stop_premium is not None:
        lines.append(f"Option stop {setup.stop_premium}" + (f" · option premium at 2R {setup.target_premium}"
                                                            if setup.target_premium else ""))
    if flags:
        lines.append("Context: " + ", ".join(flags))
    if chain_fetched_at:
        lines.append(f"Quotes at {chain_fetched_at.astimezone(IST):%H:%M:%S} IST")
    return "\n".join(lines)


def entry_message(pos) -> str:
    legs = ", ".join(f"{leg['side']} {leg['symbol']} @ {leg['entry']}" for leg in pos.legs)
    return (f"{PAPER_LABEL}\nPaper entry {pos.underlying} {pos.structure.replace('_', ' ').lower()} "
            f"{pos.lots} lot(s): {legs}\nPlanned risk {inr(pos.planned_risk)}")


def exit_message(pos) -> str:
    legs = ", ".join(f"{leg['symbol']} {leg['entry']} → {leg.get('exit', '—')}" for leg in pos.legs)
    over = f" · stop overrun {inr(pos.overrun)}" if pos.overrun and pos.overrun > 0 else ""
    flags = f" · {', '.join(pos.flags)}" if pos.flags else ""
    return (f"{PAPER_LABEL}\nPaper exit ({pos.exit_reason.replace('_', ' ').lower()}) {pos.underlying} "
            f"{pos.structure.replace('_', ' ').lower()}: {legs}\n"
            f"Net {inr(pos.net_pnl)} (gross {inr(pos.gross_pnl)}, charges {inr(pos.charges)}){over}{flags}")


def queue(db: Session, dedupe_key: str, kind: str, trading_date: date, message: str,
          payload: dict | None = None) -> bool:
    """Store an alert once per dedupe key. Returns True when it is new."""
    res = db.execute(insert(Alert).values(dedupe_key=dedupe_key, kind=kind, trading_date=trading_date,
                                          channel="TELEGRAM", message=message, status="PENDING", attempts=0,
                                          payload=payload or {})
                     .on_conflict_do_nothing(index_elements=["dedupe_key"]))
    return bool(res.rowcount)


def telegram_configured() -> bool:
    s = get_settings()
    return bool(s.telegram_bot_token.get_secret_value() and s.telegram_chat_id)


def telegram_sender() -> Sender:
    s = get_settings()
    url = f"https://api.telegram.org/bot{s.telegram_bot_token.get_secret_value()}/sendMessage"

    def send(text: str) -> None:
        r = httpx.post(url, json={"chat_id": s.telegram_chat_id, "text": text,
                                  "disable_web_page_preview": True}, timeout=10)
        if r.status_code != 200 or not r.json().get("ok"):
            # The response never contains the token; keep only Telegram's description.
            raise RuntimeError(f"telegram {r.status_code}: {r.json().get('description', '')[:200]}")

    return send


def deliver_pending(db: Session, sender: Sender | None = None, limit: int = 20) -> dict:
    """Send pending alerts in creation order. Telegram off or not configured: mark them SKIPPED."""
    _, config = get_active(db)
    enabled = config.alerts.telegram_enabled and (sender is not None or telegram_configured())
    rows = db.scalars(select(Alert).where(Alert.status.in_(("PENDING", "FAILED")), Alert.attempts < MAX_ATTEMPTS)
                      .order_by(Alert.created_at).limit(limit)).all()
    out = {"sent": 0, "failed": 0, "skipped": 0}
    send = sender or (telegram_sender() if enabled else None)
    for a in rows:
        if not enabled:
            a.status, a.error = "SKIPPED", "Telegram disabled or not configured"
            out["skipped"] += 1
            continue
        a.attempts += 1
        try:
            send(a.message)
            a.status, a.sent_at, a.error = "SENT", now_utc(), None
            out["sent"] += 1
        except Exception as exc:  # noqa: BLE001 - stored on the row and retried up to MAX_ATTEMPTS
            a.status, a.error = "FAILED", str(exc)[:500]
            out["failed"] += 1
    db.flush()
    return out

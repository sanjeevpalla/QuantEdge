"""Backtest metrics (spec §12.2). Pure: computed from the trade results of a run."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from app.backtest.sim import TradeResult
from app.core.clock import IST

D0 = Decimal(0)


def _s(x) -> str | None:
    return None if x is None else str(Decimal(x).quantize(Decimal("0.01")))


def _summary(trades: list[TradeResult]) -> dict:
    pnl = [t.net for t in trades if t.net is not None]
    wins = [x for x in pnl if x > 0]
    losses = [x for x in pnl if x <= 0]
    rs = [t.r_multiple for t in trades if t.r_multiple is not None]
    gross_win, gross_loss = sum(wins, D0), -sum(losses, D0)
    return {
        "trades": len(trades),
        "net_pnl": _s(sum(pnl, D0)),
        "win_rate_pct": _s(Decimal(len(wins)) / len(pnl) * 100) if pnl else None,
        "avg_win": _s(gross_win / len(wins)) if wins else None,
        "avg_loss": _s(-gross_loss / len(losses)) if losses else None,
        "expectancy": _s(sum(pnl, D0) / len(pnl)) if pnl else None,
        "avg_r": str((sum(rs, D0) / len(rs)).quantize(Decimal("0.001"))) if rs else None,
        "profit_factor": str((gross_win / gross_loss).quantize(Decimal("0.01"))) if gross_loss > 0 else None,
    }


def _drawdown(daily: list[tuple[date, Decimal]]) -> dict:
    peak, equity, max_dd, dd_start, longest, cur_start = D0, D0, D0, None, 0, None
    peak_day = None
    for d, x in daily:
        equity += x
        if equity >= peak:
            peak, peak_day = equity, d
            if cur_start is not None:
                cur_start = None
        else:
            if cur_start is None:
                cur_start = peak_day or d
            longest = max(longest, (d - cur_start).days)
            if peak - equity > max_dd:
                max_dd, dd_start = peak - equity, cur_start
    return {
        "max_drawdown": _s(max_dd),
        "max_drawdown_from": dd_start.isoformat() if dd_start else None,
        "longest_drawdown_days": longest,
    }


def _max_consecutive_losses(trades: list[TradeResult]) -> int:
    best = cur = 0
    for t in trades:
        if t.net is not None and t.net <= 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def compute(
    results: list[TradeResult], days: list[date], spot_only: bool, splits: dict[str, tuple[date, date]] | None = None
) -> dict:
    trades = sorted([r for r in results if r.outcome == "TRADE"], key=lambda t: (t.entry_ts, t.signal.key))
    rejected = [r for r in results if r.outcome == "REJECTED"]
    daily_map: dict[date, Decimal] = defaultdict(lambda: D0)
    for t in trades:
        daily_map[t.entry_ts.astimezone(IST).date()] += t.net
    daily = [(d, daily_map.get(d, D0)) for d in days]
    out: dict = {
        "units": "index points" if spot_only else "INR",
        "overall": _summary(trades),
        "signals_confirmed": len(results),
        "rejected": len(rejected),
    }
    if not spot_only:
        out["gross_pnl"] = _s(sum((t.gross for t in trades), D0))
        out["costs"] = {
            "charges": _s(sum((t.charges for t in trades), D0)),
            "brokerage": _s(sum((Decimal(t.payload["charges"]["brokerage"]) for t in trades), D0)),
            "taxes_and_fees": _s(
                sum(
                    (
                        Decimal(t.payload["charges"]["total"]) - Decimal(t.payload["charges"]["brokerage"])
                        for t in trades
                    ),
                    D0,
                )
            ),
            "spread": _s(sum((Decimal(t.payload["costs"]["spread"]) for t in trades), D0)),
            "slippage": _s(sum((Decimal(t.payload["costs"]["slippage"]) for t in trades), D0)),
        }
        overruns = [t for t in trades if t.overrun > 0]
        out["stop_overruns"] = {
            "count": len(overruns),
            "worst_inr": _s(max((t.overrun for t in overruns), default=D0)),
            "average_inr": _s(sum((t.overrun for t in overruns), D0) / len(overruns)) if overruns else None,
            "worst_r": str(max((t.overrun / t.planned_risk for t in overruns), default=D0).quantize(Decimal("0.001"))),
            "trades": [{"key": t.signal.key, "planned": _s(t.planned_risk), "realised": _s(-t.net)} for t in overruns],
        }
        out["capital"] = {
            "peak_capital_deployed": _s(max((t.capital for t in trades), default=D0)),
            "average_capital_deployed": _s(sum((t.capital for t in trades), D0) / len(trades)) if trades else None,
        }
    out["largest_loss"] = _s(min((t.net for t in trades), default=D0))
    out["max_consecutive_losses"] = _max_consecutive_losses(trades)
    out.update(_drawdown(daily))
    out["equity_curve"] = []
    running = D0
    for d, x in daily:
        running += x
        out["equity_curve"].append({"date": d.isoformat(), "pnl": _s(x), "cumulative": _s(running)})
    out["rejections_by_reason"] = dict(Counter(r for t in rejected for r in t.reasons).most_common())

    def group(key) -> dict:
        g: dict[str, list[TradeResult]] = defaultdict(list)
        for t in trades:
            g[key(t)].append(t)
        return {k: _summary(v) for k, v in sorted(g.items())}

    out["by"] = {
        "strategy": group(lambda t: "+".join(t.signal.strategy_ids)),
        "underlying": group(lambda t: t.signal.underlying),
        "direction": group(lambda t: t.signal.direction),
        "month": group(lambda t: t.entry_ts.astimezone(IST).strftime("%Y-%m")),
        "weekday": group(lambda t: t.entry_ts.astimezone(IST).strftime("%a")),
        "hour": group(lambda t: t.entry_ts.astimezone(IST).strftime("%H:00")),
        "exit_reason": group(lambda t: t.exit_reason or "?"),
    }
    if not spot_only:
        out["by"]["days_to_expiry"] = group(
            lambda t: str((t.expiry - t.entry_ts.astimezone(IST).date()).days) if t.expiry else "?"
        )
        out["by"]["structure"] = group(lambda t: t.structure or "?")
    if splits:
        out["splits"] = {
            name: _summary([t for t in trades if a <= t.entry_ts.astimezone(IST).date() <= b])
            | {"from": a.isoformat(), "to": b.isoformat()}
            for name, (a, b) in splits.items()
        }
    return out


def split_days(
    days: list[date], fractions: tuple[float, float, float] = (0.6, 0.2, 0.2)
) -> dict[str, tuple[date, date]]:
    """Chronological train / validation / test segments (spec §12.3)."""
    if not days:
        return {}
    n = len(days)
    a = max(1, round(n * fractions[0]))
    b = max(a + 1, round(n * (fractions[0] + fractions[1]))) if n > 2 else n
    out = {"train": (days[0], days[a - 1])}
    if a < n:
        out["validation"] = (days[a], days[min(b, n) - 1])
    if b < n:
        out["test"] = (days[b], days[-1])
    return out

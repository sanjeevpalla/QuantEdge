"""Operator commands. Run inside the container: docker compose run --rm backend-api python -m app.cli <cmd>"""

import argparse
import json
import sys
from datetime import date

from app.core.clock import IST, now_utc
from app.core.config import get_settings
from app.core.logging import configure_logging


def cmd_gen_key(_: argparse.Namespace) -> None:
    from app.core.crypto import generate_key

    print(generate_key())


def cmd_symbols(_: argparse.Namespace) -> None:
    from app.market_data.symbol_master import refresh

    for result in refresh(get_settings(), now_utc().astimezone(IST).date()):
        print(json.dumps(result))


def cmd_create_owner(args: argparse.Namespace) -> None:
    import getpass

    from app.auth.service import create_owner
    from app.db.session import session_scope

    password = getpass.getpass("Password (min 12 characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    with session_scope() as db:
        create_owner(db, args.username, password, replace=args.replace)
    if args.replace:
        from redis import Redis

        from app.auth.sessions import delete_all_sessions

        delete_all_sessions(Redis.from_url(get_settings().redis_url))
    print(f"Owner '{args.username}' created.")


def cmd_login_url(_: argparse.Namespace) -> None:
    from app.broker.fyers.auth import login_url, new_state

    print(login_url(get_settings(), new_state()))
    print("\nAfter login FYERS redirects to your redirect URI with ?auth_code=...; with the API running this is "
          "handled automatically. Otherwise run: python -m app.cli token --auth-code <code>", file=sys.stderr)


def cmd_token(args: argparse.Namespace) -> None:
    from app.broker.fyers.auth import exchange_auth_code, store_token
    from app.db.session import session_scope

    token = exchange_auth_code(get_settings(), args.auth_code)
    with session_scope() as db:
        row = store_token(db, token)
        print(f"FYERS token stored (encrypted); expires {row.expires_at.isoformat()}")


def cmd_feasibility(args: argparse.Namespace) -> None:
    from app.broker.fyers.auth import active_token
    from app.broker.fyers.history import FyersHistoryClient
    from app.db.session import session_scope
    from app.market_data.feasibility import OptionSample, run, write_report

    settings = get_settings()
    samples = []
    for item in args.expiry or []:
        und, exp, kind = item.split(":")
        samples.append(OptionSample(und.upper(), date.fromisoformat(exp), kind.lower() == "monthly",
                                    args.strikes_each_side))
    with session_scope() as db:
        token = active_token(db)
        if not token:
            sys.exit("No active FYERS token. Connect FYERS from the dashboard (Settings) or use `login-url`.")
        client = FyersHistoryClient(settings.fyers_client_id, token, settings.data_dir / "logs" / "fyers")
        report = run(db, settings, client, args.spot_days, samples, args.max_option_requests)
    jpath, mpath = write_report(report, settings)
    print(f"Report: {mpath}\nJSON:   {jpath}")


def cmd_backfill(args: argparse.Namespace) -> None:
    from datetime import timedelta

    from app.db.session import session_scope
    from app.market_data.backfill import backfill_spot, history_client

    settings = get_settings()
    end = now_utc().astimezone(IST).date() - timedelta(days=1)
    with session_scope() as db:
        client = history_client(db, settings)
        if client is None:
            sys.exit("No active FYERS token. Connect FYERS from the dashboard Settings page first.")
        start = date.fromisoformat(args.start) if args.start else end - timedelta(days=args.days)
        for r in backfill_spot(db, client, settings, start, end, args.underlying):
            print(json.dumps(r))


# history downloads accept the research-only indices too; trading commands stay NIFTY/BANKNIFTY
from app.broker.fyers.symbols import DATA_UNDERLYINGS  # noqa: E402


def cmd_futures_backfill(args: argparse.Namespace) -> None:
    from datetime import timedelta

    from app.backtest.data import backfill_futures
    from app.db.session import session_scope
    from app.market_data.backfill import history_client

    today = now_utc().astimezone(IST).date()
    end = date.fromisoformat(args.end) if args.end else today - timedelta(days=1)
    with session_scope() as db:
        client = history_client(db, get_settings())
        if client is None:
            sys.exit("No active FYERS token. Connect FYERS from the dashboard Settings page first.")
        for und in args.underlying:
            r = backfill_futures(db, client, und, date.fromisoformat(args.start), end, today,
                                 log=lambda m: print(m, flush=True))
            print(json.dumps(r), flush=True)


def cmd_options_backfill(args: argparse.Namespace) -> None:
    from datetime import timedelta

    from app.backtest.data import backfill_options
    from app.db.session import session_scope
    from app.market_data.backfill import history_client

    today = now_utc().astimezone(IST).date()
    end = date.fromisoformat(args.end) if args.end else today - timedelta(days=1)
    with session_scope() as db:
        client = history_client(db, get_settings())
        if client is None:
            sys.exit("No active FYERS token. Connect FYERS from the dashboard Settings page first.")
        for und in args.underlying:
            r = backfill_options(db, client, und, date.fromisoformat(args.start), end, today, args.expiries,
                                 args.strikes, log=lambda m: print(m, flush=True))
            print(json.dumps(r, default=str), flush=True)


def cmd_context(args: argparse.Namespace) -> None:
    from app.context.service import compute_context, store_context
    from app.db.session import session_scope

    day = date.fromisoformat(args.date) if args.date else now_utc().astimezone(IST).date()
    with session_scope() as db:
        for und in args.underlying:
            ctx = compute_context(db, und, day)
            store_context(db, ctx)
            print(json.dumps({"underlying": und, "date": day.isoformat(), "data_quality": ctx.get("data_quality"),
                              "cpr": ctx.get("cpr"), "virgin_cprs": len(ctx.get("virgin_cprs", []))}))


def cmd_signals(args: argparse.Namespace) -> None:
    """Replay stored days through the strategy engine (spec §19 Phase 3) and store the signals."""
    from datetime import timedelta

    from app.db.session import session_scope
    from app.strategies.service import replay_day

    end = date.fromisoformat(args.date) if args.date else now_utc().astimezone(IST).date()
    days = [end - timedelta(days=i) for i in range(args.days - 1, -1, -1)]
    totals: dict[str, int] = {}
    with session_scope() as db:
        for d in days:
            if d.weekday() >= 5:
                continue
            for und in args.underlying:
                signals, notes = replay_day(db, d, und, research=args.research, store=not args.no_store)
                for s in signals:
                    key = f"{'+'.join(s.strategy_ids)} {s.status}"
                    totals[key] = totals.get(key, 0) + 1
                    e = s.evaluation
                    print(json.dumps({"date": d.isoformat(), "underlying": und, "strategies": s.strategy_ids,
                                      "status": s.status, "research": s.research, "candle": e.candle_number,
                                      "direction": e.direction.value if e.direction else None,
                                      "entry": str(e.entry), "stop": str(e.stop),
                                      "target": str(e.targets[0].price) if e.targets else None,
                                      "reasons": list(s.reason_codes), "flags": list(s.flags)}))
                if notes and args.verbose:
                    print(json.dumps({"date": d.isoformat(), "underlying": und, "notes": notes}))
    print(json.dumps({"summary": dict(sorted(totals.items()))}))


def cmd_option_setup(args: argparse.Namespace) -> None:
    """Price hypothetical setups on the live chain (no signal, nothing stored): what does a spot stop of
    N% cost per lot right now, and would the risk engine allow it?"""
    from decimal import Decimal

    from app.db.session import session_scope
    from app.options.service import (
        current_health,
        fetch_chain,
        fyers_fetcher,
        limits_for,
        setup_params,
    )
    from app.options.setups import build_credit_spread, build_long_option
    from app.risk.engine import DayRisk, evaluate
    from app.settings.schema import DEFAULT_ACCOUNT
    from app.settings.service import get_active

    now = now_utc()
    with session_scope() as db:
        _, config = get_active(db)
        fetcher = fyers_fetcher(db)
        if fetcher is None:
            raise SystemExit("FYERS is not connected")
        p = setup_params(config)
        # A fresh default strategy account (spec v1.11): what the risk engine would say on an untouched day.
        day = DayRisk(now.astimezone(IST).date(), Decimal(DEFAULT_ACCOUNT.capital_inr))
        limits = limits_for(day, config)
        health = current_health(db, now)
        for und in args.underlying:
            chain = fetch_chain(db, und, now.astimezone(IST).date(), config, fetcher)
            for pct in args.stop_pct:
                for direction in ("LONG", "SHORT"):
                    sign = -1 if direction == "LONG" else 1
                    stop = chain.spot * (1 + sign * Decimal(str(pct)) / 100)
                    target = chain.spot * (1 - sign * Decimal(str(pct)) * 2 / 100)
                    for st in (build_long_option(chain, direction, stop, target, p, now),
                               build_credit_spread(chain, direction, p, now)):
                        dec = evaluate(st, day, limits, health, day.start_capital)
                        print(json.dumps({"underlying": und, "expiry": chain.expiry.isoformat(),
                                          "spot": str(chain.spot), "direction": direction, "spot_stop_pct": pct,
                                          "structure": st.structure, "setup_reasons": st.reasons,
                                          "entry": str(st.entry_premium), "stop": str(st.stop_premium),
                                          "lot_size": st.lot_size,
                                          "one_lot_risk": str(dec.one_lot_risk) if dec.one_lot_risk else None,
                                          "allowed": dec.allowed, "lots": dec.lots, "risk_reasons": dec.reasons,
                                          "iv": st.pricing.get("iv")}))


def cmd_backtest(args: argparse.Namespace) -> None:
    """Run a backtest in this process (spec §12) and store it like one started from the dashboard."""
    from app.backtest.runner import BacktestRequest, execute, mark
    from app.db.models import BacktestRun
    from app.db.session import session_scope
    from app.market_data.backfill import history_client

    params = {"start_date": args.start, "end_date": args.end, "underlyings": args.underlying, "mode": args.mode,
              "spread_pct": args.spread_pct, "trigger_model": args.trigger}
    if args.capital:
        params["capital_inr"] = args.capital
    if args.strategies:
        params["strategies"] = args.strategies
    if args.option_modes:
        params["option_modes"] = args.option_modes
    if args.strike:
        params["strike_selection"] = args.strike
    req = BacktestRequest.model_validate(params)
    with session_scope() as db:
        run = BacktestRun(created_by="cli", status="QUEUED", mode=req.mode, start_date=req.start_date,
                          end_date=req.end_date, params=req.model_dump(mode="json"), versions={}, coverage={},
                          metrics={}, assumptions=[])
        db.add(run)
        db.flush()
        mark(run, "RUNNING")
        run_id = run.id
        execute(db, run, history_client(db, get_settings()), log=lambda m: print(m, flush=True))
        mark(run, "DONE")
        m = run.metrics
        print(json.dumps({"run_id": str(run_id), "overall": m["overall"], "rejected": m["rejected"],
                          "rejections_by_reason": m["rejections_by_reason"], "coverage": run.coverage,
                          "max_drawdown": m.get("max_drawdown"), "costs": m.get("costs"),
                          "splits": m.get("splits")}, indent=1))


def main(argv: list[str] | None = None) -> None:
    configure_logging(get_settings().log_level)
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen-key", help="print a new TOKEN_ENCRYPTION_KEY").set_defaults(func=cmd_gen_key)
    sub.add_parser("symbols", help="download, archive and load the FYERS symbol master").set_defaults(
        func=cmd_symbols)
    o = sub.add_parser("create-owner", help="create the dashboard owner account")
    o.add_argument("--username", required=True)
    o.add_argument("--replace", action="store_true", help="replace the existing owner and end all sessions")
    o.set_defaults(func=cmd_create_owner)
    sub.add_parser("login-url", help="print the FYERS login URL").set_defaults(func=cmd_login_url)
    t = sub.add_parser("token", help="exchange an auth code for an access token")
    t.add_argument("--auth-code", required=True)
    t.set_defaults(func=cmd_token)
    b = sub.add_parser("backfill", help="backfill 5m spot history from FYERS (coverage-aware)")
    b.add_argument("--days", type=int, default=150, help="calendar days back from yesterday")
    b.add_argument("--start", help="first date (YYYY-MM-DD); overrides --days")
    ob = sub.add_parser("options-backfill", help="bulk download option candles for backtests (coverage-aware)")
    ob.add_argument("--underlying", nargs="+", default=["NIFTY"], choices=DATA_UNDERLYINGS)
    ob.add_argument("--start", required=True)
    ob.add_argument("--end", help="default: yesterday")
    ob.add_argument("--expiries", type=int, default=2, help="nearest listed expiries per day")
    ob.add_argument("--strikes", type=int, default=10, help="strikes beyond the day's low and high, each side")
    ob.set_defaults(func=cmd_options_backfill)
    fb = sub.add_parser("futures-backfill", help="bulk download index futures candles (coverage-aware)")
    fb.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"], choices=DATA_UNDERLYINGS)
    fb.add_argument("--start", required=True)
    fb.add_argument("--end", help="default: yesterday")
    fb.set_defaults(func=cmd_futures_backfill)
    b.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"], choices=DATA_UNDERLYINGS)
    b.set_defaults(func=cmd_backfill)
    c = sub.add_parser("context", help="build and store the market context for a date")
    c.add_argument("--date", help="YYYY-MM-DD (default: today IST)")
    c.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    c.set_defaults(func=cmd_context)
    g = sub.add_parser("signals", help="replay stored days through the strategy engine and store signals")
    g.add_argument("--date", help="last day to replay (YYYY-MM-DD, default today IST)")
    g.add_argument("--days", type=int, default=1, help="number of calendar days ending at --date")
    g.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"], choices=["NIFTY", "BANKNIFTY"])
    g.add_argument("--research", action="store_true", help="also run strategies that are not enabled (flagged)")
    g.add_argument("--no-store", action="store_true", help="print only; do not store signals")
    g.add_argument("--verbose", action="store_true", help="print data-quality notes per day")
    g.set_defaults(func=cmd_signals)
    q = sub.add_parser("option-setup", help="price hypothetical setups on the live option chain (not stored)")
    q.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"], choices=["NIFTY", "BANKNIFTY"])
    q.add_argument("--stop-pct", nargs="+", type=float, default=[0.1, 0.2, 0.3])
    q.set_defaults(func=cmd_option_setup)
    bt = sub.add_parser("backtest", help="run and store a backtest (spec §12)")
    bt.add_argument("--start", required=True)
    bt.add_argument("--end", required=True)
    bt.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"], choices=["NIFTY", "BANKNIFTY"])
    bt.add_argument("--mode", default="OPTIONS", choices=["OPTIONS", "UNDERLYING_SIGNAL_BACKTEST"])
    bt.add_argument("--capital", type=int)
    bt.add_argument("--strategies", nargs="+")
    bt.add_argument("--option-modes", nargs="+", choices=["BUY_OPTIONS", "DEFINED_RISK_SELLING"])
    bt.add_argument("--strike", choices=["ATM", "ITM1", "OTM1"])
    bt.add_argument("--spread-pct", type=float, default=1.0)
    bt.add_argument("--trigger", default="OPTION_PREMIUM",
                    choices=["OPTION_PREMIUM", "UNDERLYING_TOUCH", "UNDERLYING_CLOSE"], help="long-option stop trigger")
    bt.set_defaults(func=cmd_backtest)
    f = sub.add_parser("feasibility", help="Phase 0 history feasibility check")
    f.add_argument("--spot-days", type=int, default=30)
    f.add_argument("--expiry", action="append",
                   help="UNDERLYING:YYYY-MM-DD:weekly|monthly, e.g. NIFTY:2026-12-15:weekly (repeatable)")
    f.add_argument("--strikes-each-side", type=int, default=1)
    f.add_argument("--max-option-requests", type=int, default=6,
                   help="cap on expired-contract requests (Standard: 10/day; Prime: per-minute limits)")
    f.set_defaults(func=cmd_feasibility)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

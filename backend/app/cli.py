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
        for r in backfill_spot(db, client, settings, end - timedelta(days=args.days), end, args.underlying):
            print(json.dumps(r))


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
    b.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    b.set_defaults(func=cmd_backfill)
    c = sub.add_parser("context", help="build and store the market context for a date")
    c.add_argument("--date", help="YYYY-MM-DD (default: today IST)")
    c.add_argument("--underlying", nargs="+", default=["NIFTY", "BANKNIFTY"])
    c.set_defaults(func=cmd_context)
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

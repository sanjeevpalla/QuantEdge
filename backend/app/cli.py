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
    from sqlalchemy.dialects.postgresql import insert

    from app.broker.fyers import symbols
    from app.db.models import InstrumentMasterSnapshot
    from app.db.session import session_scope
    from app.market_data.instruments import upsert_instruments

    settings = get_settings()
    today = now_utc().astimezone(IST).date()
    for segment in symbols.SEGMENT_URLS:
        archived = symbols.download_and_archive(segment, settings.symbols_dir, today)
        specs, total = symbols.parse_master(archived.content)
        with session_scope() as db:
            stats = upsert_instruments(db, specs, symbols.PROVIDER, today)
            db.execute(insert(InstrumentMasterSnapshot).values(
                provider=symbols.PROVIDER, segment=segment, snapshot_date=today, source_url=archived.source_url,
                archive_path=str(archived.archive_path), sha256=archived.sha256, row_count=total,
                relevant_rows=len(specs)).on_conflict_do_nothing())
        print(json.dumps({"segment": segment, "rows": total, "nifty_banknifty_rows": len(specs),
                          "archive": str(archived.archive_path), **stats}))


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
            sys.exit("No active FYERS token. Log in first (GET /api/v1/broker/fyers/login or `login-url`).")
        client = FyersHistoryClient(settings.fyers_client_id, token, settings.data_dir / "logs" / "fyers")
        report = run(db, settings, client, args.spot_days, samples, args.max_option_requests)
    jpath, mpath = write_report(report, settings)
    print(f"Report: {mpath}\nJSON:   {jpath}")


def main(argv: list[str] | None = None) -> None:
    configure_logging(get_settings().log_level)
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen-key", help="print a new TOKEN_ENCRYPTION_KEY").set_defaults(func=cmd_gen_key)
    sub.add_parser("symbols", help="download, archive and load the FYERS symbol master").set_defaults(
        func=cmd_symbols)
    sub.add_parser("login-url", help="print the FYERS login URL").set_defaults(func=cmd_login_url)
    t = sub.add_parser("token", help="exchange an auth code for an access token")
    t.add_argument("--auth-code", required=True)
    t.set_defaults(func=cmd_token)
    f = sub.add_parser("feasibility", help="Phase 0 history feasibility check")
    f.add_argument("--spot-days", type=int, default=30)
    f.add_argument("--expiry", action="append",
                   help="UNDERLYING:YYYY-MM-DD:weekly|monthly, e.g. NIFTY:2026-12-15:weekly (repeatable)")
    f.add_argument("--strikes-each-side", type=int, default=1)
    f.add_argument("--max-option-requests", type=int, default=6,
                   help="cap on expired-contract requests (FYERS Standard allows 10/day)")
    f.set_defaults(func=cmd_feasibility)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()

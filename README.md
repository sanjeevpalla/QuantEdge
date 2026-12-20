# QuantEdge

Paper-only research and paper-trading platform for NIFTY and BANKNIFTY intraday options, on FYERS API v3 market data. V1 never places a real order.

- Spec: [docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md](docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md) (v1.3)
- Design: [docs/QuantEdge_HLD.md](docs/QuantEdge_HLD.md)
- Strategy rules: [docs/STRATEGY_RULEBOOK.md](docs/STRATEGY_RULEBOOK.md) (v0.16.0)

**Status: Phase 6 (live paper trading).** Live FYERS index feed with 5-minute candles, coverage-aware history backfill, daily market context, all 15 rulebook strategies (`docs/STRATEGY_RULEBOOK.md` v0.18) on final candles, and for every confirmed live signal: option contract selection from the live chain, long-option and credit-spread setups with charges, and a risk-engine decision (always 1 lot, which must fit in capital; 2 trades per day; no rupee loss cap since spec v1.8). Setups and decisions show on the Signals page; the risk state on the Control Center. Backtests replay the strategies over stored candles and simulate option trades on FYERS expired-contract history with the same setup, charge and risk code (Backtests page or CLI); a spot-only signal study is also available. During market hours, every risk-approved setup is opened as a **simulated** paper position on live option quotes and managed to its stop or square-off. The target is a fixed 2R reference, not an exit: after a 5-minute close beyond a daily pivot or CPR level the stop steps behind it and never loosens (spec v1.8 §10.5); positions, fills, P&L and alerts are on the Paper Positions page, with pause and emergency stop on the Control Center. Alerts go to Telegram when a bot is configured (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` in `.env`). No real order is ever sent.

## Requirements

Windows 10/11 with Docker Desktop (WSL2 backend). Python, Node and PostgreSQL run inside containers.

## First run

```powershell
copy .env.example .env      # then edit: database password, FYERS app ID and secret
docker compose run --rm backend-api python -m app.cli gen-key        # paste into TOKEN_ENCRYPTION_KEY
docker compose up -d --build
docker compose run --rm backend-api alembic upgrade head
docker compose run --rm backend-api python -m app.cli create-owner --username <you>   # prompts for a password
```

Dashboard: http://localhost:8080 (or the `DASHBOARD_PORT` set in `.env`). All ports bind to 127.0.0.1; PostgreSQL and Redis are not published to the host.

If port 8080 is taken, set `DASHBOARD_PORT`, `DASHBOARD_URL` and `FYERS_REDIRECT_URI` in `.env` to the same new port. If port 8000 is taken, set `API_PORT`.

## Services

| Service | Role |
|---|---|
| `frontend` | React dashboard served by nginx; proxies `/api` to the backend |
| `backend-api` | FastAPI on 127.0.0.1:8000 (or `API_PORT`) |
| `worker` | Celery worker (symbol-master refresh, backfills and backtests) |
| `scheduler` | Celery beat, weekdays IST: symbol master 08:30, backfill + context 09:00, history vs live check 15:45; heartbeat every minute. Run exactly one. |
| `marketfeed` | FYERS Data WebSocket, 09:00–15:40 IST on weekdays: index ticks to 5m candles, stale-feed and missing-candle alerts |
| `postgres` | PostgreSQL 16 + TimescaleDB |
| `redis` | Sessions, Celery broker, cache |

## FYERS

1. On your FYERS app, register the redirect URI shown on the dashboard's Settings page (`FYERS_REDIRECT_URI`).
2. Settings → **Connect FYERS**. Tokens expire daily at 06:30 IST, so connect once each trading day.

## Data commands

| Step | Command |
|---|---|
| Backfill 5m spot history (coverage-aware; also runs daily at 09:00 IST) | `docker compose run --rm backend-api python -m app.cli backfill --days 150` |
| Build the market context for a date | `docker compose run --rm backend-api python -m app.cli context --date 2026-12-21` |
| Archive and load the symbol master now (also runs daily at 08:30 IST) | `docker compose run --rm backend-api python -m app.cli symbols` |
| Data feasibility report (needs FYERS connected) | `docker compose run --rm backend-api python -m app.cli feasibility --expiry NIFTY:2026-12-15:weekly --expiry BANKNIFTY:2026-11-25:monthly` |

| Replay strategies over stored days (enabled strategies; `--research` runs all 15 and flags the signals) | `docker compose run --rm backend-api python -m app.cli signals --date 2026-12-18 --days 30 --research --no-store` |

| Price hypothetical setups on the live option chain (what a 0.1/0.2/0.3% spot stop costs per lot; not stored) | `docker compose run --rm backend-api python -m app.cli option-setup --stop-pct 0.1 0.2 0.3` |

| Backtest (options P&L; add `--mode UNDERLYING_SIGNAL_BACKTEST` for a spot signal study, `--capital` to override capital) | `docker compose run --rm backend-api python -m app.cli backtest --start 2026-07-23 --end 2026-12-18` |

Backtests download the option candles they need (paced under the FYERS rate limits, stored with coverage, never re-requested) and store every run with its versions, assumptions and data coverage (spec §12.5). Lot sizes come from `backend/app/backtest/reference/lot_sizes.yaml`; dates before its first entry are rejected, not guessed.

While the market is open, the scheduler re-runs the enabled strategies one minute after each 5-minute candle closes and stores new signals (mode `LIVE`); each new confirmed signal from an enabled strategy is then priced on the live option chain and checked by the risk engine (spec §10.4, §11.4). `--no-store` prints signals without saving them; a stored signal is never stored twice (spec §9.1).

The feasibility run stores 30 days of 5-minute spot candles, then ATM ±1 strike CE and PE for each `--expiry`. It stops at `--max-option-requests` (default 6), because FYERS Standard allows only 10 expired-contract intraday requests a day; on Prime, raise it freely. Reports go to `data/reports/`.

## Backups

```powershell
.\scripts\backup.ps1                                   # writes .\backups\quantedge_<timestamp>.dump
.\scripts\restore.ps1 -File .\backups\quantedge_<timestamp>.dump
```

Backups never include `.env`. Keep a copy of `.env` somewhere safe: `TOKEN_ENCRYPTION_KEY` is needed to read stored broker tokens.

## Data on disk

- `data/symbols/fyers/<date>/` — daily symbol-master archives (gzip)
- `data/raw/<provider>/<yyyy>/<mm>/<date>/` — raw provider responses, kept so candles can be rebuilt without re-downloading
- `data/reports/` — feasibility reports

## Development

```powershell
cd backend; uv sync; uv run pytest; uv run ruff check .                 # unit tests
docker compose --profile test run --rm --build backend-test             # all tests, incl. database
cd frontend; npm install; npm run dev                                   # dashboard on :5173, API proxied
```

## Safe operations

- Stop: `docker compose down` (keeps data). **Never** use `docker compose down -v` for normal shutdown: it deletes the database volume.
- Logs: `docker compose logs -f backend-api`

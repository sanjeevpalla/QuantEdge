# QuantEdge

Paper-only research and paper-trading platform for NIFTY and BANKNIFTY intraday options, on FYERS API v3 market data. V1 never places a real order.

- Spec: [docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md](docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md) (v1.3)
- Design: [docs/QuantEdge_HLD.md](docs/QuantEdge_HLD.md)
- Strategy rules: [docs/STRATEGY_RULEBOOK.md](docs/STRATEGY_RULEBOOK.md) (v0.16.0)

**Status: Phase 0 (data feasibility).** Database, symbol-master archive, FYERS login and coverage-aware history download are in place. Strategies, risk, backtesting, paper trading and the dashboard are not built yet.

## Requirements

Windows 10/11 with Docker Desktop (WSL2 backend). Python, Node and PostgreSQL run inside containers.

## First run

```powershell
copy .env.example .env          # then edit: database password, FYERS app ID and secret
docker compose run --rm backend-api python -m app.cli gen-key   # paste into TOKEN_ENCRYPTION_KEY
docker compose up -d --build
docker compose run --rm backend-api alembic upgrade head
```

Health: http://127.0.0.1:8000/api/v1/health/ready

All ports bind to 127.0.0.1. PostgreSQL and Redis are not published to the host.

## Phase 0 commands

| Step | Command |
|---|---|
| Archive and load the FYERS symbol master (no login needed) | `docker compose run --rm backend-api python -m app.cli symbols` |
| Log in to FYERS (daily; tokens expire 06:30 IST) | open http://127.0.0.1:8000/api/v1/broker/fyers/login |
| Check login | http://127.0.0.1:8000/api/v1/broker/fyers/status |
| Data feasibility report | `docker compose run --rm backend-api python -m app.cli feasibility --expiry NIFTY:2026-12-15:weekly --expiry BANKNIFTY:2026-11-25:monthly` |

The FYERS app must have this redirect URI registered: `http://127.0.0.1:8000/api/v1/broker/fyers/callback`.

The feasibility run stores 30 days of 5-minute spot candles, then ATM ±1 strike CE and PE for each `--expiry`. It stops at `--max-option-requests` (default 6): FYERS Standard allows only 10 expired-contract intraday requests a day. Reports go to `data/reports/`.

## Data on disk

- `data/symbols/fyers/<date>/` — daily symbol-master archives (gzip)
- `data/raw/<provider>/<yyyy>/<mm>/<date>/` — raw provider responses, kept so candles can be rebuilt without re-downloading
- `data/reports/` — feasibility reports

## Development

```powershell
cd backend
uv sync
uv run pytest
uv run ruff check .
```

## Safe operations

- Stop: `docker compose down` (keeps data). **Never** use `docker compose down -v` for normal shutdown: it deletes the database volume.
- Logs: `docker compose logs -f backend-api`

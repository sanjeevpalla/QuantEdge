# QuantEdge — notes for Claude

- The spec (`docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md`) is the implementation contract; the HLD and `docs/STRATEGY_RULEBOOK.md` refine it. Update the spec when a decision changes it.
- V1 is paper-only. Never add a code path that calls FYERS order or transaction endpoints.
- Never fabricate market data. Missing history is recorded in `data_coverage` / `system_events`, never filled in.
- Market logic uses Asia/Kolkata (`app/core/clock.py`); store timestamps in UTC with the trading date in its own column.
- Instruments are identified by `contract_key`, never by a provider token alone.
- Schema changes go through Alembic migrations in `backend/alembic/versions/`.
- The PDFs in `docs/` are copyrighted: never commit, publish or quote long passages from them.
- Tests: `cd backend && uv run pytest`; lint: `uv run ruff check .`.
- Do not use `docker compose down -v`.

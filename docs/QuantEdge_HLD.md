# QuantEdge – High-Level Design (HLD)

**Date:** 2026-12-20 · **Spec baseline:** `INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md` v1.3 · **Live version:** [QuantEdge – High-Level Design (HLD)](https://claude.ai/artifact/Y4Kc7NieuSovbTN8eudqCx)

## Overview

QuantEdge is a single-user, paper-only platform. It detects 15 price-action setups on 5-minute NIFTY 50 and BANKNIFTY spot candles. It maps each setup to an option trade, gates it through a strict risk engine, and simulates it. V1 runs locally on Windows under Docker Desktop and never sends a real order.

The repository holds no code yet. This HLD is derived from `docs/INTRADAY_NIFTY_BANKNIFTY_OPTIONS_TRADING_PLATFORM_SPEC.md` (v1.2) and the strategy book it cites. The section "Gaps, risks and recommendations" lists the gaps found while reviewing it.

**In scope for V1**

- Backtesting: event-driven replay of signals and actual-contract option prices.
- Live paper trading on FYERS API v3 market data, with simulated fills.
- Alerts to Telegram and a web dashboard.
- Risk limits at ₹1,00,000 capital: 2 trades a day, ₹500 a trade (0.5%), ₹1,000 a day (1%).
- Option buying (long CE/PE) and defined-risk selling (credit vertical spreads).

**Out of scope for V1**

- Real order placement, modification or cancellation. No such code path may exist.
- Naked option selling, stocks, futures and non-NSE instruments.
- ML- or LLM-generated signals, and multi-user or cloud deployment.

**Design principles**

1. One strategy engine for backtest and live paper. Only the data source and clock change.
2. No look-ahead: a signal fires only after its 5-minute candle is final.
3. The risk engine is the only component that can open a paper position.
4. Missing data is surfaced as a data-gap state, never synthesised.
5. Every rule, config change and decision is versioned and auditable.

## System context and architecture

All processing runs on the owner's Windows machine. FYERS supplies market data, Telegram receives alerts, and the browser reaches the dashboard only through localhost.

```mermaid
flowchart TB
  FY["FYERS API v3<br/>OAuth, history, quotes, WebSocket"]
  BR["Owner's browser<br/>dashboard UI"]
  TG["Telegram Bot API<br/>setup alerts"]

  subgraph HOST["Docker Compose on one Windows host · every port bound to 127.0.0.1"]
    subgraph ENG["engine · one asyncio process (recommended)"]
      direction TB
      P1["Broker adapter (data calls only)"] --> P2["Market-data ingestion"]
      P2 --> P3["5-minute candle builder"]
      P3 --> P4["Market context engine"]
      P4 --> P5["15 strategy modules"]
      P5 --> P6["Signal lifecycle manager"]
      P6 --> P7["Options selection and payoff"]
      P7 --> P8["Risk engine: the only gate"]
      P8 --> P9["Paper broker (simulated fills)"]
    end
    FE["frontend<br/>Nginx + React build, /api proxy"]
    API["backend-api<br/>FastAPI: REST /api/v1 + dashboard WS"]
    WK["worker<br/>Celery: backtests, backfill, Telegram"]
    SC["scheduler<br/>Celery beat: pre-market jobs, square-off"]
    RD[("Redis 7 Streams<br/>event bus, latest ticks, Celery broker")]
    PG[("PostgreSQL + TimescaleDB<br/>source of truth: state, signals, trades")]
  end

  FY --> P1
  BR --> FE --> API
  ENG -- events --> RD
  ENG -- state --> PG
  API & WK & SC --- RD
  API & WK & SC --- PG
  WK --> TG

  style P8 stroke-width:3px
```

The engine column is the live pipeline, one finalised candle at a time; only the risk engine can hand a trade to the paper broker. Backtests replay the same pipeline in the worker, with history in place of the WebSocket and a simulated clock.

## Components and responsibilities

V1 is a modular monolith: one Python codebase with strict package boundaries, deployed as a few processes. Each module talks to others through typed interfaces or Redis events, so it can be split out later.

| Module (package) | Responsibility | Key rule |
| --- | --- | --- |
| Broker adapter (`broker/fyers`) | OAuth session, symbol master, history, quotes, data WebSocket | Data calls only; order methods raise `NotImplementedError` and are unreachable |
| Rate limiter (`broker`) | Token bucket per FYERS API category, 429 handling, backoff with jitter | Stay below published limits with a safety margin |
| Market-data ingestion (`market_data`) | Subscribe, normalise ticks, dedupe and reorder, detect gaps and stale feeds | Keep the raw provider timestamp and the UTC timestamp |
| Candle builder (`market_data`) | Build canonical 5m OHLCV bars from ticks or history | Emit a bar only after its end time plus a grace period |
| Market context engine (`market_context`) | PDH/PDL, CPR, pivots, virgin CPR, gaps, swings, cross-index state | Uses only data available at the evaluation time |
| Strategy engine (`strategies`) | 15 pure strategy modules driven by versioned YAML rulebooks | No network or DB access; `NOT_READY` rules emit nothing in production |
| Signal lifecycle manager (`signals`) | Track candidate to closed, dedupe, record reason codes | Dedupe key: date + underlying + strategy + direction + trigger candle + rule version |
| Options engine (`options`) | Expiry and strike selection, liquidity filter, spreads, payoff, margin estimate | Expiry, lot and tick sizes come from the contract master, never hardcoded |
| Risk engine (`risk`) | Trade count, per-trade and daily loss caps, sizing, risk state machine | The only gate that can authorise a paper position |
| Paper broker (`paper_trading`) | Simulated orders, fills, positions, stops, targets, 15:20 square-off | Bid/ask-aware fills; never calls FYERS transaction endpoints |
| Backtesting engine (`backtesting`) | Event-driven historical replay, cost and fill model, metrics, reports | Actual expired-contract prices; spot-only runs labelled as signal studies |
| Alert service (`alerts`) | Telegram and in-app alerts with delivery status | Only risk-approved setups; deduplicated |
| API and dashboard (`api`, `frontend`) | REST `/api/v1`, dashboard WebSocket, 9 dashboard pages | Owner-only auth; persistent PAPER MODE banner |
| Scheduler and operations (`services`) | Pre-market prep, token and contract-master refresh, calendar, EOD reconciliation, health | Exactly one active scheduler instance |

## Data flow and key workflows

Each finalised 5-minute candle drives one pass through the pipeline. Every signal moves through a fixed lifecycle, and each transition is persisted with a reason code.

```mermaid
stateDiagram-v2
  direction LR
  [*] --> Candidate
  Candidate --> Confirmed
  Candidate --> InvalidatedOrExpired
  Confirmed --> OptionsMapped
  Confirmed --> InvalidatedOrExpired
  Confirmed --> Rejected: no valid contract / stale quote
  OptionsMapped --> RiskApproved
  OptionsMapped --> Rejected: over risk budget
  RiskApproved --> PaperOpen: alert sent
  PaperOpen --> Closed: stop, target, invalidation or 15:20 square-off
  InvalidatedOrExpired --> [*]
  Rejected --> [*]
  Closed --> [*]
```

A candidate that fails confirmation ends as invalidated or expired. A confirmed signal that finds no usable contract, or fails the risk gate, ends as rejected. Only risk-approved setups reach Telegram.

**Pre-market preparation (scheduler)**

1. Check the FYERS token; set `AUTH_REQUIRED` if it has expired.
2. Download and archive the symbol master; resolve eligible expiries for each underlying.
3. Backfill missing candles; compute PDH/PDL, CPR, pivots, virgin CPRs, gaps and swing levels.
4. Reset the daily risk state for the new session: trade count 0, start-of-day equity fixed.

**Live candle cycle (engine)**

1. Ticks arrive on the WebSocket; ingestion dedupes, orders and checks them for staleness.
2. After the bar's end time plus the grace period, the candle builder emits a final 5m bar.
3. The context engine updates current-day levels and the cross-index state.
4. Each `READY` strategy evaluates the bar; results go to `strategy_evaluations`.
5. A confirmed signal is deduplicated, mapped to a contract or spread, and sized.
6. The risk engine allows or rejects it. If allowed, the paper broker opens it and an alert is queued.
7. Open positions are marked to market on every quote, exit on stop or target, and square off at 15:20 IST.

**Backtest (worker)**

1. The owner submits a run: date range, strategies and versions, option mode, costs.
2. The worker replays historical candles and contract prices in time order through the same pipeline.
3. Fills use the conservative model: ask to buy, bid to sell, stop first when a bar touches both.
4. Metrics, trade list, data coverage and assumptions are saved to `backtest_runs`.

**Restart recovery**

1. The engine starts in `DATA_GUARD` and reloads open positions, risk state and dedupe keys from PostgreSQL.
2. It reconnects the feed and revalues positions; a stale quote marks the valuation stale.
3. New entries resume only after the feed is healthy and state has been reconciled.

## Data model and storage

PostgreSQL 16 with TimescaleDB is the system of record; Redis holds only transient state. Anything needed to recover after a restart lives in PostgreSQL: open positions, trade count, P&L, risk lock, dedupe keys and configs. Timestamps are stored in UTC, with the exchange trading date in its own column. Primary keys are UUIDs, and schema changes go through Alembic migrations.

| Domain | Tables | Notes |
| --- | --- | --- |
| Configuration | `app_settings`, `strategy_definitions`, `strategy_configs`, `audit_log` | Configs are versioned with approval metadata; the audit log is append-only |
| Broker | `broker_sessions`, `instruments` | Tokens encrypted at rest; instruments archived daily with validity dates and a stable internal contract ID |
| Market data | `market_ticks`, `candles`, `market_context` | Ticks and candles are hypertables; candles carry `source` and `is_final`, one row per provider |
| History bookkeeping | `data_coverage`, `data_reconciliations` | What was downloaded per provider, contract and day; which provider is canonical for each contract-day (spec §16.1) |
| Signals | `strategy_evaluations`, `signals`, `option_setups` | Every evaluation is kept, including `NO_SETUP` reason codes |
| Risk | `risk_events`, `daily_risk_state` | Every allow or reject decision is stored with the remaining budget |
| Paper trading | `paper_orders`, `paper_fills`, `paper_positions` | Simulated intents and fills, not broker orders |
| Backtesting | `backtest_runs`, `backtest_trades` | Each run stores data coverage, code and rule versions, and metrics |
| Alerts and ops | `alerts`, `system_events` | Delivery status and dedupe key; feed gaps, reconnects, errors |

Required indexes: `(instrument_id, timeframe, timestamp)`, trading date, strategy ID, signal status, expiry and strike, and every dedupe key (unique).

**Other stores**

- Redis 7: event streams, the latest tick and candle per symbol, Celery broker, distributed locks.
- `./data` host mount: archived instrument masters, compressed raw provider responses (`./data/raw`), licensed historical datasets and backtest reports.
- Backups: daily `pg_dump` written outside the container by `scripts/backup.ps1`, never including `.env`.

## External integrations and interfaces

The system makes only two kinds of outbound calls: FYERS for market data and Telegram for alerts. Nothing reaches it from outside, because every port binds to 127.0.0.1.

| Interface | Direction | Protocol | Used for | Failure handling |
| --- | --- | --- | --- | --- |
| FYERS auth | Out, plus a browser redirect to a localhost callback | OAuth auth code, REST | Daily access token | Token expiry sets `AUTH_REQUIRED` and `DATA_GUARD` |
| FYERS symbol master | Out | REST or file download | Expiries, strikes, lot and tick sizes | Refreshed and archived daily; a stale master blocks new trades |
| FYERS history | Out | REST, chunked by date range | Backfill, recovery, backtest candles | Rate-limited; gaps recorded as `system_events` |
| FYERS data WebSocket | Out (persistent) | WebSocket | Live index and option ticks | Reconnect, resubscribe, stale detection, `DATA_GUARD` |
| ICICI Breeze, Dhan (secondary, fallback) | Out or file import | Vendor-specific adapter | Expired-contract history if FYERS coverage is insufficient | Coverage reported with every backtest |
| Telegram Bot API | Out | HTTPS | Setup, entry, exit and risk-lock alerts | Retries; status persisted in `alerts` |
| REST API | Browser to backend | HTTP `/api/v1`, Pydantic DTOs | Dashboard data and control | Standard error envelope |
| Dashboard WebSocket | Backend to browser | WebSocket `/api/v1/ws/dashboard` | Pushed market, signal, risk and position events | Authenticated; event schemas validated |

**Internal contracts**

- `BrokerDataAdapter`: `authenticate`, `get_profile`, `get_symbol_master`, `get_history`, `get_quotes`, `stream_market_data`. There is no order method in the V1 runtime.
- `HistoricalOptionsDataAdapter`: `list_expired_contracts`, `get_contract_history`, `coverage` (spec §7.3.1).
- `Strategy.evaluate(candles, context, config) -> StrategyEvaluation`, with status `NO_SETUP`, `CANDIDATE`, `CONFIRMED` or `NOT_READY`.
- Redis stream events: tick, candle-final, context-updated, signal-changed, risk-decision, position-changed, alert-requested.

The 25 REST routes are grouped as health, market, strategies, signals, options, backtests, paper, risk, settings and integrations (spec section 15).

## Historical options data sources

Options backtests need intraday candles for expired contracts, and only three broker APIs serve them: FYERS, ICICI Direct Breeze and Upstox. V1 uses FYERS Prime as the primary source, Breeze as the secondary and cross-check, and Dhan's rolling data as a fallback. The survey below was done on 2026-12-20 from public docs and developer forums; the Phase 0 spike must confirm it on a live account.

| Provider | Expired option intraday data | Depth | Access | Role in V1 |
| --- | --- | --- | --- | --- |
| FYERS | Yes, per contract | Prime: 7+ years daily, intraday under Prime limits. Standard: daily back to 2024, 10 intraday requests/day | Prime subscription | Primary. Users report gaps on Prime, so measure coverage first |
| ICICI Direct Breeze | Yes, by strike and expiry; 1-minute, with OI | About 3 years (FAQ); SDK page claims 10 | Free with an ICICI Direct account | Secondary: fills FYERS gaps and cross-checks candles |
| Dhan | Partial: rolling series by moneyness, ATM±10 for index options | 5 years, 1-minute, with IV, OI, spot | Dhan account | Fallback for ATM strategies; fixed strikes rebuilt and labelled |
| Upstox | Yes, Expired Instruments API | Not clearly documented | Upstox Plus plan | Not used; reports of empty candles and missing expiries |
| Zerodha Kite | No (expired futures only) | — | — | Not usable |
| Angel One SmartAPI | No | — | — | Not usable |
| NSE F&O bhavcopy | Daily candles only | Many years | Free | Cross-check of daily OHLC |
| Paid vendors (TrueData, MoneyTicks, Expiry Data) | 1-minute datasets advertised | Varies | Paid | Unverified; ask if FYERS and Breeze both fall short |

Each source sits behind a `HistoricalOptionsDataAdapter` (list expired contracts, get contract history, report coverage). Every backtest trade records which provider supplied each leg, and providers are never mixed within one contract-day without a recorded reconciliation.

**How downloaded history is stored (spec §16.1)**

- **Coverage:** `data_coverage` has one row per provider, contract, timeframe and trading day, with status `COMPLETE`, `PARTIAL`, `EMPTY`, `NOT_AVAILABLE` or `FAILED`. Backfills request only missing, partial or retry-due days, so provider quota is never spent twice.
- **Reconciliation:** `data_reconciliations` names the canonical provider for each contract-day (default order FYERS, Breeze, Dhan) and the comparison result. Days whose providers disagree beyond tolerance are marked `CONFLICT` and left out of backtests.
- **Raw archive:** every provider response is stored gzipped under `./data/raw` before normalisation, so candles can be rebuilt without re-downloading.
- **Retention:** candles are compressed after 14 days and kept forever; optional ticks are dropped after 30 days; strategy evaluations are kept 365 days and system events 180 days.

## Tech stack and deployment

The backend is Python 3.12 with FastAPI, and the frontend is React with TypeScript. Everything runs as Docker Compose services on one Windows 10/11 machine with the WSL2 backend. The host needs only Docker Desktop.

| Layer | Choice |
| --- | --- |
| Backend | Python 3.12+, FastAPI, Pydantic v2, Uvicorn, Pandas, NumPy |
| Broker SDK | Official `fyers-apiv3`, wrapped by the adapter |
| Storage | PostgreSQL 16+ with TimescaleDB; Alembic migrations |
| Events, cache, jobs | Redis 7 (Streams), Celery with Redis broker |
| Frontend | React, TypeScript, Vite, Tailwind CSS, shadcn/ui, TanStack Query |
| Charts | TradingView Lightweight Charts |
| Testing | pytest, pytest-asyncio, httpx, Hypothesis; Vitest, Playwright |
| Observability | structlog; optional Prometheus and Grafana profile; optional Sentry |
| CI | GitHub Actions: lint, test, build, dependency checks |

**Compose services**

| Service | Role | Exposure |
| --- | --- | --- |
| `frontend` | Nginx serving the React build; proxies `/api` to the backend | `127.0.0.1` dashboard port |
| `backend-api` | FastAPI REST and dashboard WebSocket | `127.0.0.1`, reached via the `/api` proxy |
| `engine` (recommended addition) | Long-running asyncio process: FYERS WebSocket, candle builder, context, strategies, signals, risk, paper broker | Internal only |
| `worker` | Celery: backfills, backtests, reports, Telegram delivery | Internal only |
| `scheduler` | Celery beat, single instance: pre-market prep, master refresh, square-off, EOD reconciliation | Internal only |
| `postgres` | PostgreSQL + TimescaleDB on a named volume | Internal only |
| `redis` | Event bus, cache, Celery broker | Internal only |
| `prometheus`, `grafana` | Optional profile, off by default | `127.0.0.1` when enabled |

The spec lists no service for the live pipeline. A Celery task is a poor fit for a persistent WebSocket and an ordered candle stream, so this HLD recommends a dedicated `engine` service (finding 4).

Containers talk to each other by Compose DNS name (`postgres`, `redis`), never `localhost`. Recommended Docker allocation: 4 CPU cores and 8 GB RAM, with 16 GB system RAM. The host must not sleep during market hours (09:15–15:30 IST).

## Non-functional requirements

When the system is unsure, it stops taking new trades. It never guesses a price or a fill.

| Area | Requirement | How the design meets it |
| --- | --- | --- |
| Safety | No real orders in V1 | No order methods in the adapter; `live_orders_enabled: false`; PAPER MODE banner; CI check for transaction endpoints |
| Correctness | No look-ahead; same results in backtest and live | Finalised bars only; injected clock; one strategy engine; deterministic replay tests |
| Reproducibility | Same inputs give the same signals, risk decisions and trades | Data checksums, rule versions and code versions stored per run |
| Reliability | Survive restarts, reconnects and token expiry | State in PostgreSQL; `DATA_GUARD` until feed health and reconciliation pass; risk lock persists across restarts |
| Latency | Decide soon after each 5-minute close | Target: signal to alert within a few seconds of the grace period (to be confirmed) |
| Data quality | Detect gaps, stale quotes and bad symbols | Per-symbol validation; quote age ≤ 5 s for entries; gap events persisted |
| Security | Secrets never reach the browser, logs or Git | Backend-only secrets; tokens encrypted at rest; `.env` git-ignored; loopback ports only |
| Auth | Single owner | HTTP-only session cookie with CSRF protection, or a token flow; owner-only settings routes |
| Auditability | Every decision explainable | Reason codes on every evaluation and risk check; append-only `audit_log` |
| Time | Session logic in IST, storage in UTC | `Asia/Kolkata` and an exchange holiday calendar; NTP drift alert |
| Operability | One-command start, health visible | `docker compose up -d --build`; health page for containers, DB, Redis, FYERS auth, WebSocket and last tick |
| Testing | Unit, integration and replay coverage | pytest, Hypothesis, mocked FYERS adapter, Playwright end-to-end |

## Gaps, risks and recommendations

The biggest open items are data access and strategy rules, not the code. Two blockers need a decision before Phase 3 (strategy coding). Spec v1.2 adopts stop-based risk for long options.

| # | Finding | Impact | Recommendation | Severity |
| --- | --- | --- | --- | --- |
| 1 | Long-option risk is stop-based (spec v1.2, §11.2): ₹500 is the loss if the stop is hit, and the premium is capital deployed. Credit spreads stay sized by strike width (decided). | A gap or fast move can jump the stop, so a realised loss can exceed ₹500. Most one-lot credit spreads exceed ₹500 by width and will be rejected. | Done in v1.2: risk = (entry premium − stop premium) × quantity + costs + a gap buffer; separate capital check; stop overruns tracked and reported. Gap buffer approved at 20% of the stop distance. Expect few spread trades; log them as `SPREAD_MAX_LOSS_OVER_CAP` rejections. | High |
| 2 | FYERS entitlement for expired intraday option history is unverified (Standard vs Prime). | Options P&L backtests may be impossible. | FYERS Standard is not enough (10 intraday requests a day); plan for Prime. Run the Phase 0 spike on FYERS Prime and ICICI Breeze side by side. Until coverage is proven, offer only the spot signal study. **Resolved 2026-12-20:** the user has FYERS Prime; a probe of every monthly expiry from Jan 2022 to Nov 2026 returned data for all contracts (full sessions: NIFTY 96%, BANKNIFTY 89% of contract-days; whole missing days are rare). Backtests still skip or flag incomplete days. | Resolved |
| 3 | The book gives exact rules for only some of the 15 strategies. Morning Star, Virgin CPR, RCR/GCR, gap rejections, M/W and GCBO need formalising. | Strategies stay `NOT_READY` and emit no paper alerts. | Write `STRATEGY_RULEBOOK.md` from the PDF pages. Get approval for each named threshold. Ship strategies one at a time behind flags. **Resolved 2026-12-20:** rulebook v0.16.0 approves all 15. | Resolved |
| 4 | No process is assigned to the live pipeline (WebSocket to candles to strategies to risk to paper broker). | A Celery task cannot hold a persistent socket or guarantee bar ordering. | Add an `engine` service: one asyncio process that consumes the feed and drives the pipeline. | High |
| 5 | NIFTY and BANKNIFTY can both confirm on the same candle close. Two concurrent risk checks could both pass the 2-trade cap. | Risk limits breached; replays not deterministic. | Serialise risk decisions in a single writer, with a row lock on `daily_risk_state`. Process same-bar signals in a fixed order (underlying, then strategy ID). | High |
| 6 | The exit trigger model (option premium vs underlying level) is not chosen. | Backtest and paper results cannot be compared. | Pick one default per mode, store it on every trade, and report it. | High |
| 7 | The pivot formula, CPR width bands and swing definition are not chosen. | Context levels and several strategies are undefined. | Approve formulas on the settings page; lock them with unit tests. | Medium |
| 8 | Owner account creation and dashboard login are not specified. | Settings routes could ship unprotected. | Create the owner with a first-run CLI command; use an Argon2-hashed password and an HTTP-only session cookie. | Medium |
| 9 | The event bus choice (Redis pub/sub vs Streams) is left open. | Pub/sub drops events when a consumer restarts. | Use Redis Streams with consumer groups; PostgreSQL stays the source of truth. | Medium |
| 10 | One Windows host is a single point of failure: sleep, updates, network loss. | Missed sessions and stale positions. | Accept for paper V1. Document power settings and pause Windows Update during market hours. Health alerts go to Telegram. | Low |
| 11 | Spec inconsistency: the VPS mention was removed in v1.2, but the repo layout is still named `fyers-options-platform`, not QuantEdge. | Confusion during implementation. | Rename the repo layout in the next spec revision. | Low |

**Next steps (Phase 0 exit gate)**

- [ ] Verify FYERS API access, market-data permissions and expired-option history coverage.
- [ ] Archive a sample symbol master; confirm current expiries, lot sizes and tick sizes.
- [x] Approve the slippage/gap buffer for long-option stops: approved at 20% of the stop distance.
- [x] Produce `STRATEGY_RULEBOOK.md` with page references and open questions for all 15 strategies (v0.16.0, 2026-12-20: shared parameters and all 15 strategies approved as `READY`; each stays `enabled: false` until its code and fixtures pass).
- [ ] Scaffold the repo: Compose stack, FastAPI and React shells, CI, tests.

## Sources

- [FYERS: Get Expired F&O Data](https://fyers.in/api-docs/v3/api/market-data/expired-fo-data/get-expired-fo-data/)
- [FYERS: Plans & Limits](https://fyers.in/api-docs/v3/getting-started/plans-and-limits/)
- [FYERS community: Prime NIFTY gaps](https://fyers.in/community/t/expired-f-o-data-api-nifty-history-missing-before-expiry-date-changes-whole-days-missing-prime/25531)
- [ICICI Direct: Trading APIs FAQ](https://icicidirect.com/faqs/f-and-o/what-is-trading-apis)
- [Breeze Python SDK](https://github.com/Idirect-Tech/Breeze-Python-SDK)
- [Upstox: Get Expired Historical Candle Data](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data)
- [Upstox community: empty expired candles](https://community.upstox.com/t/expired-historical-candle-data-is-empty/9081)
- [Dhan: Expired Options Data](https://dhanhq.co/docs/v2/expired-options-data/)
- [Zerodha support: expired F&O data](https://support.zerodha.com/category/trading-and-markets/charts-and-orders/charts/articles/historical-data-for-expired-f-o-contract)
- [Angel One SmartAPI forum](https://smartapi.angelone.in/smartapi/forum/post/5312)
- [TrueData market data APIs](https://www.truedata.in/market-data-apis)

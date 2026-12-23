# NIFTY & BANKNIFTY Intraday Options Trading Platform
## Product, Architecture and Implementation Specification

**Document version:** 1.8  
**Status:** Implementation baseline for Claude  
**V1 deployment target:** Local Windows development machine using Docker Desktop  
**Primary broker/API:** FYERS API v3  
**Initial capital assumption:** INR 100,000  
**Execution mode in V1:** Backtest, live paper trading and alerts only. No live order placement.

### Change log

| Version | Change |
|---|---|
| 1.14 | Two switches per strategy (owner request 2026-12-24, §9.5): *Backtest* and *Paper trading*. Paper trading is `strategies.enabled` as before; backtest is on unless the strategy is listed in `strategies.backtest_disabled`. The Backtest page lists only strategies on for backtest (none ticked = all of them; a run naming one that is off is refused with 422); the Paper Trading page lists the strategies on for paper trading with their accounts. |
| 1.15 | Backtest page per strategy (owner request 2026-12-24, §12.7): it lists only the strategies on for backtest, each with its own saved backtest settings (`strategies.backtests`: period, index, mode, stop trigger, spread, slippage and an optional backtest account; none = its paper account) and its own runs. Links go both ways between a strategy on the Backtest page and the Strategies page. Every §12.2 metric is computed and shown on the results dashboard; added: wins and losses, gross profit and loss, best trade, longest winning streak, average holding time, average stop overrun in R, return and capital utilisation on the starting capital, days traded, and results by instrument. |
| 1.13 | Multi-leg engine (§10.7): multi-leg strategies are paper traded (`app.paper.legs`, inside the paper monitor) and backtested (`app.backtest.legs`) with the shared rules in `app.options.legs`: expiry and strike choice, momentum entries, per-leg and overall exits, time exits, and a margin model for sold legs. Each leg is a paper position of its own in the strategy account; a day is a `premium_cycles` row (no migration). New strategy setting `stop_cancels_waiting` (BTST 9:20: one stop a day cancels the other side). The 422 refusals of v1.12 are removed. |
| 1.12 | Multi-leg option strategy builder (§10.7, owner decisions 2026-12-23): the Derivatives → Options tab builds any strategy of 1-10 legs, each bought or sold, with its own lots, call or put, expiry, strike criteria, target, stop loss and simple momentum, plus overall stop loss, target and momentum; intraday, BTST or STBT. Every strategy carries its own settings, and selling legs, naked ones included, are allowed for these strategies. This version stores, versions and lists them (`kind: option_legs`, no migration); the engine that paper trades and backtests them comes next, so until then they cannot be switched on or backtested (422). |
| 1.11 | Owner decisions (2026-12-23): capital and risk limits leave Settings. Every strategy has its **own paper account** (§11.3): capital, trades per day and gap buffer, asked when it is switched on for paper trading and editable on Strategies; a backtest takes them for each strategy in the run. Each account keeps its own day rows, trade count and P&L carried forward; one strategy's losses never block another. Migration 0012 keys `daily_risk_state` by day and strategy and adds `paper_positions.account`. The premium-breakout policy no longer carries a trade limit. |
| 1.10 | Strategy-builder versions (§9.5, migration 0011): an edit is saved as a new version, and every version is a strategy of its own (`C002`, `C002v2`, ...) that can be enabled and backtested by itself. |
| 1.9 | Owner decisions (2026-12-23): holding period, daily trade limit and position size belong to each strategy (trade policy, §10.6); Settings only supply the defaults. New strategy-builder kind **option premium breakout** (§10.6), first instance the "BTST 9-20" strategy: contracts picked by premium at a fixed time, bought on a premium breakout, optionally held overnight. Backtest replay in §12.6, live paper trading in §13.2. Overnight paper positions are allowed for strategies whose policy says so (§5 square-off rule amended). Migration 0010 adds `premium_cycles` and lets a paper position belong to a cycle instead of an index signal. |
| 1.8 | Owner decision (2026-12-20): the rupee loss caps are removed. No maximum loss per trade (was 0.5%) and no daily loss lock (was 1.0%, `DAILY_RISK_LOCKED` retired). Every trade is exactly one lot; it must still fit in available capital. The maximum of two trades per day stays. The target is always 2R from entry and spot stop (rulebook policy `FIXED_R`, no more `INSUFFICIENT_ROOM` rejection). It is a reference only: long options have no fixed target exit. They exit on a stop that trails behind the daily pivots and CPR after a 5-minute close beyond them, or at square-off (§10.5). Credit spreads are unchanged and close at square-off. §3, §3.1, §5.1, §10.4, §10.5, §11, §12.5, §13.1, §14.4 and §22 items 9 and 11 updated. Migration 0008 makes the cap columns of `risk_events` nullable. |
| 1.7 | Live paper trading (Phase 6): §13.1 records the entry and exit model on live quotes, pause and emergency stop, square-off, restart recovery and what is stored; §14.4 records alert kinds, deduplication and Telegram delivery, and what is deferred (dashboard WebSocket, invalidation alerts). |
| 1.6 | Backtesting (Phase 5): §12.5 records how backtests find contracts (FYERS expiry calendar and per-expiry contract lists), where lot sizes come from (dated reference table from NSE circulars; unknown dates are rejected), the fill and trigger model for OHLC-only option data, and how runs are stored; §10.4 now prices the long-option target at the signal time and rejects a setup whose target premium is not above its entry (`NO_OPTION_REWARD`); §22 item 12 records the first backtest results. |
| 1.5 | Options and risk (Phase 4): §10.4 records how the option stop is modelled (Black-Scholes repricing at the spot stop, bid-implied volatility, time value left at square-off), the dated charge schedule, liquidity defaults, mode order and the spread margin estimate; §11.4 records what is stored (`option_setups`, `risk_events`, `daily_risk_state`) and the reason codes; §22 item 11 records the measured effect of the ₹500 cap at current lot sizes. |
| 1.4 | Strategy engine (Phase 3, §9): statuses `REJECTED` (a trigger that failed a shared check) and `SUPPRESSED` (engine conflict rule) added; signals are stored in `strategy_signals` with reason codes; merged same-direction setups share one dedupe key (§9.1); cross-index mode `CUSTOM` for strategies with their own rule (§9.2); strategy parameters live in versioned YAML rulebook files and feature flags in Settings (§9.3); the trading session stays 09:15–15:30 IST and post-15:30 index bars are reference-only (§9.4). |
| 1.3 | Historical data storage (§16.1): `data_coverage` records what was downloaded per provider, contract and trading day so backfills never re-request data already held; `data_reconciliations` records which provider is canonical for each contract-day and how sources were compared; candles keep one row per provider; TimescaleDB chunking, compression and retention policies; raw provider responses archived under `./data/raw`. Config block `data:` (§21) and tests (§18) added. |
| 1.2 | Long-option risk is now stop-based: the ₹500 per-trade cap is the loss at the stop, not the premium paid. The premium outlay is checked against capital as a separate limit. Added slippage/gap buffer (user-approved default: 20% of the stop distance), stop-overrun tracking and reporting (§3.1, §11.1, §11.2, §12.2, §13, §18). Credit-spread risk stays width-based (user decision, §22 item 9); spreads may not use a stop-based model. Removed the VPS reference from §22 (V1 is local-only). Added §7.3.1: survey of expired-option data providers and the V1 provider decision (FYERS Prime primary, ICICI Breeze secondary, Dhan rolling fallback) with a `HistoricalOptionsDataAdapter` interface. |
| 1.1 | Implementation baseline. |

---

## 1. Instructions to the implementation agent (Claude)

Build the application described in this document as a maintainable, testable trading research and paper-trading platform. Treat this document as the implementation contract.

1. Implement in small, working increments. Do not generate the entire application as one untested code dump.
2. Before implementing a strategy, create a rulebook entry with: source-derived rule, exact candle/level conditions, entry trigger, invalidation/stop, target, session restrictions, and unresolved interpretation questions.
3. Do not invent missing strategy rules. Any visual/discretionary term in the source book (for example, “big candle”, “near CPR”, “strong resistance”, “small consolidation”, “good room to move”) must be represented as a named, configurable parameter or left disabled pending user approval.
4. The same strategy implementation and configuration must be used by historical backtesting and live paper trading. Avoid separate duplicated implementations.
5. All timestamps must be timezone-aware and stored in UTC. Exchange session calculations must use `Asia/Kolkata` and an exchange calendar.
6. No look-ahead bias. A signal based on a 5-minute candle may only be emitted after that candle has closed and the data has been finalized.
7. Do not fabricate missing historical option prices. A spot-only backtest is a signal study, not an options P&L backtest.
8. Do not place, modify or cancel real orders in V1. Do not expose a live-execution button or enable a hidden execution path.
9. Keep FYERS credentials on the backend. Never put app secrets, access tokens, bot tokens or database credentials in frontend code, logs, Git, or API responses.
10. Add unit tests, integration tests, deterministic replay tests and a clear README as each module is implemented.
11. Use current official FYERS API documentation and SDK versions at implementation time. Do not assume endpoint payloads or symbol formats from old examples; isolate them in the broker adapter.
12. If an external API capability, data entitlement, symbol, expiry, or historical data range cannot be verified, surface a clear unsupported/data-gap state rather than silently substituting data.

## 2. Product overview

Build a web-based platform for research, backtesting and paper trading of NIFTY 50 and BANKNIFTY index options. Signals are detected from the **5-minute spot/index chart**, following the uploaded book. The options engine then selects an option contract or defined-risk option structure and simulates its premium behaviour.

### 2.1 Goals

- Implement all 15 price-action/pivot strategies described in the user's uploaded book.
- Monitor NIFTY 50 and BANKNIFTY together for context and confirmation.
- Detect signals from completed 5-minute underlying index candles, not option candles.
- Support directional option buying and option-selling strategies.
- Backtest signals and option trades using historical data with realistic costs and execution assumptions.
- Paper trade using live FYERS market data without submitting real orders.
- Send confirmed trade-setup alerts through Telegram and show them on a web dashboard.
- Enforce strict daily trade-count and monetary risk limits.
- Maintain a complete, auditable signal and paper-trade journal.

### 2.2 Explicit non-goals for V1

- No real order placement, modification, cancellation or automated exit through FYERS.
- No stock options, futures, commodities, currencies or non-NSE instruments.
- No ML-generated or LLM-generated trading signals.
- No automatic alteration of source-book rules by an AI model.
- No guarantee of profitability or trade execution at displayed prices.
- No multi-user SaaS/multi-tenant architecture; build for one account/user initially.

### 2.3 Supported instruments and expiry handling

- Underlyings: `NIFTY 50` and `BANKNIFTY` index.
- Options: CE and PE contracts listed on NSE.
- Resolve actual available expiries, strikes, lot sizes, tick sizes and trading symbols from the current FYERS/NSE instrument or symbol master. Do not hardcode lot size, strike interval or expiry weekday.
- The initial product preference is weekly expiry where the exchange lists it. The contract master is the source of truth: if a weekly contract is not listed for an underlying, select the next valid listed expiry according to configuration (normally the nearest monthly expiry).
- BANKNIFTY weekly contracts must not be assumed to exist. The system must discover eligible expiries dynamically and explain the selected expiry in each setup.
- Do not carry an intraday paper position beyond the configured square-off time. Default: square-off simulation at 15:20 IST, configurable; confirm against exchange session/holiday calendar. (v1.9) A strategy whose own trade policy is `OVERNIGHT` (§10.6) is the exception: its positions are held to its exit time on the next live session.

## 3. User requirements and fixed configuration

| Setting | V1 value |
|---|---:|
| Broker | FYERS |
| Broker API | FYERS API v3 |
| Starting capital | ₹1,00,000 |
| Underlyings | NIFTY 50, BANKNIFTY |
| Signal timeframe | 5-minute spot/index candles |
| Strategies | All 15 book strategies |
| Option direction | Buying and selling |
| Maximum opened trades per day | 2 |
| Position size | Always 1 lot (v1.8) |
| Maximum loss per trade / per day | None (removed in v1.8); one lot must fit in available capital |
| Reward : risk | 1 : 2 target reference; the stop trails behind pivots (v1.8, §10.5) |
| Backtesting | Required |
| Live paper trading | Required |
| Alerts | Telegram + web dashboard |
| Live execution | Disabled in V1 |

### 3.1 Risk calculation

*Revised in v1.8 (owner decision 2026-12-20). Up to v1.7, risk per trade was capped at 0.5% and daily loss at 1.0% of start-of-day capital (₹500 and ₹1,000 at ₹1,00,000), and size was the whole lots that fitted the cap. Both caps are gone.*

- Every paper trade is exactly **one lot** (`risk.lots_per_trade`, fixed at 1). There is no rupee limit on the loss at the stop, and no daily loss lock.
- `max_trades_per_day = 2` per strategy account (v1.11; before, across all strategies), across NIFTY and BANKNIFTY combined. Each opened position counts as one trade. A book strategy's account may lower it, never raise it; a strategy-builder strategy may set 1-10 (§11.3). No scale-ins or averaging down. A re-entry after a close counts as another trade.
- The capital the lot needs (premium plus round-trip costs for a long option; full width for a credit spread) must fit in start-of-day capital less the capital already in use, or the trade is rejected (`CAPITAL_EXCEEDED`). Start-of-day capital is initial capital plus all earlier days' net P&L.

Risk is still computed in INR for the whole position, with all legs, quantity, estimated charges, bid/ask spread and slippage. It is shown and stored with every setup and decision, but it no longer limits the trade.

**Risk versus capital.** For a long option, the risk is the planned loss if the *initial* stop is hit, not the premium paid. The premium paid is capital deployed. For defined-risk credit spreads, risk remains the structure's maximum loss (§3.2, §11.2).

**Stop overrun.** A stop is a plan, not a guarantee. A gap, fast move or illiquid quote can fill a stop beyond its level. The slippage/gap buffer stays in the risk figure, and every stop overrun (planned vs realised loss) is recorded and reported.

Daily P&L still includes realized P&L, unrealized P&L and estimated charges, and is shown on the dashboard; it no longer blocks trades.

### 3.2 Option-selling safety requirement

A naked short option can have very large or theoretically unlimited loss. Therefore V1 option-selling support must use **defined-risk structures** (for example, a credit vertical spread with a protective long wing) unless the user explicitly approves a different risk model after a separate review. (v1.12: the owner approved naked selling legs for multi-leg strategy-builder strategies, §10.7; the margin model is part of their engine.) The risk engine must calculate the spread's maximum possible loss from strike width, net credit, quantity and costs. Reject any structure whose maximum loss exceeds the remaining per-trade or daily risk budget. Never treat the stop-loss order as a guarantee that a naked short position cannot exceed the budget.

Option buying is supported as long CE/PE positions. Direction mapping:

| Underlying signal | Buying mode | Selling mode (defined risk) |
|---|---|---|
| Bullish | Buy CE | Bull put credit spread (short PE + lower-strike protective long PE) |
| Bearish | Buy PE | Bear call credit spread (short CE + higher-strike protective long CE) |

The selected structure, legs, expiry, strikes, quantities, maximum loss, max profit, breakeven and margin estimate must be visible in the trade setup.

## 4. Source strategy rules and chart preparation

### 4.1 Source-of-truth policy

The user's uploaded PDF, **Price Action Day Trading for Nifty & BankNifty.pdf**, is the source for the 15 strategy names, directional bias and chart-preparation concepts. The book states that the patterns use a 5-minute timeframe and spot charts. It cautions that no pattern is guaranteed, a stop-loss is mandatory, and paper trading is recommended. These statements must be visible in the product's strategy documentation and risk disclaimer.

The source book is copyrighted. Implement the user's requested rules internally; do not redistribute the PDF or reproduce long passages from it in the application.

### 4.2 Daily market preparation/context

Before the session, calculate and display the following for both indices:

- Previous Day High (PDH) and Previous Day Low (PDL).
- Previous-day turning points/support/resistance.
- Relevant prior supply and demand zones (book references 30-minute context for these zones).
- Important prior daily swing highs and lows.
- Unfilled gaps from prior sessions.
- Current-day high and low, updated intraday.
- Daily CPR and pivot levels (P, TC, BC, R1/R2/R3, S1/S2/S3 as defined by the chosen pivot formula).
- Weekly/monthly pivots if the strategy/rulebook uses them.
- Virgin CPR zones from previous sessions.
- NIFTY/BANKNIFTY relative context: whether the other index is at a major resistance/support/CPR barrier or confirms the direction.

The exact pivot formulas, CPR width classification and virgin-CPR eligibility must be unit-tested and documented. Do not infer missing definitions. Provide a settings page for approved formula/threshold selection.

### 4.3 Strategy catalogue

The book lists these 15 patterns (printed pages 38–39):

| ID | Strategy | Source-described direction | Main reference |
|---|---|---|---|
| S01 | OD — Open Drive | Bullish / bearish | First 5-minute candle, PDH/PDL |
| S02 | ODR — Open Drive Rejection | Bearish | First candle, PDH |
| S03 | PPT — Pivot Pressure Trade | Bullish / bearish | First candle, CPR |
| S04 | Evening Star | Bearish | PDH |
| S05 | Morning Star | Bullish | PDL |
| S06 | Virgin CPR Reversal | Bullish / bearish | Virgin CPR |
| S07 | RCR — Red Candle Retracement | Bearish | Day's first bearish candle |
| S08 | GCR — Green Candle Retracement | Bullish | Day's first bullish candle |
| S09 | Gap Up Rejection | Bearish | Gap-up opening |
| S10 | Gap Down Rejection | Bullish | Gap-down opening |
| S11 | M Pattern Reversal | Bearish | Current-day high |
| S12 | W Pattern Reversal | Bullish | Current-day low |
| S13 | CPRBO — CPR Breakout | Bullish / bearish | CPR |
| S14 | RCBO — Red Candle Breakout | Bullish | Day's first bearish candle |
| S15 | GCBO — Green Candle Breakout | Bearish | Day's first bullish candle |

### 4.4 Rulebook requirements for every strategy

Each strategy must have a versioned YAML/JSON configuration and a human-readable rule page with these fields:

- `strategy_id`, `name`, `version`, `enabled`, `source_page_range`.
- `direction`: bullish, bearish, or both.
- `required_market_context` and `required_levels`.
- Exact setup candle conditions and confirmation conditions.
- Entry trigger and earliest possible signal time.
- Invalidation condition and spot stop level.
- Target rule (source target, 2R, CPR, PDH/PDL or other specified level).
- NIFTY/BANKNIFTY cross-index filter.
- Session/time-of-day notes from the book.
- Configurable thresholds for any qualitative term.
- Rule provenance: `SOURCE_EXPLICIT`, `USER_APPROVED_PARAMETER`, or `NOT_FORMALIZED`.
- Unit tests and representative chart fixtures.

A strategy with unresolved required conditions must be marked `NOT_READY` and must not generate production paper alerts. It may be used in a research-only mode with a visible warning.

### 4.5 Explicitly known source details (do not extrapolate beyond these)

- **OD:** The first 5-minute candle is bullish and closes above PDH, or bearish and closes below PDL. It may open outside or inside the prior range. The source prefers a pin/bullish/bearish candle and says there must be room before the next major resistance/support. Targets include next pivot/support/resistance or 2R; stops are around PDH/PDL, entry candle or pivot, depending on direction.
- **ODR:** Gap-up bullish first candle faces resistance above; bearish trigger is a break of the first candle low. Source describes short entry after that break and stop above the relevant resistance/weekly pivot. Source notes it is applicable above PDH.
- **PPT:** First candle must be bullish/bearish, engulf one side of CPR and close on the other side. Check NIFTY and BANKNIFTY context. Source target is PDH/PDL or 2R.
- **Evening Star:** Gap-up opening; first candle bearish, or first candle doji followed by bearish candle. Short when a candle closes below PDH; that close-below-PDH candle is the entry candle. Source target: current-day CPR or 2R.
- **Morning Star:** Opposite context to Evening Star: gap-down opening and first candle bullish, or first candle doji followed by bullish candle. Full trigger/stop/target details must be extracted and approved from the relevant source pages before enabling.
- **Virgin CPR reversal:** A CPR not entered by the previous session's price is described as virgin CPR. Source says newer virgin CPRs (roughly last 5–6 days) are more effective than older levels and price should show bullish/bearish confirmation at the level; do not enter solely because price touches it. The exact bullish/bearish triggers must be formalized from the source pages.
- **RCR/GCR:** Based on the day's first bearish/first bullish candle respectively. Exact retracement definition and entry/stop conditions must be formalized from source pages before enabling.
- **Gap Up/Gap Down Rejection:** Bearish/bullish respectively. Exact gap definition, gap-fill trigger and stop conditions must be formalized from source pages before enabling.
- **M/W reversal:** Bearish/bullish respectively, based on current-day high/low. Exact swing/pattern confirmation and trigger must be formalized from source pages before enabling.
- **CPRBO:** Breakout either side of CPR. Source prefers a small consolidation inside CPR before breakout; average-to-slightly-wide CPR is described as more favourable than very narrow or very wide CPR; simultaneous NIFTY/BANKNIFTY CPRBO is a stronger context. Exact numeric width bands and consolidation definition need user approval.
- **RCBO:** Bullish breakout of the day's first bearish candle high. Source describes a big first red candle and breakout candle entry; stop below entry candle. Avoid when breakout is at CPR; cross-index resistance is a filter.
- **GCBO:** Bearish counterpart using the day's first bullish candle low; source describes a reversal and breakdown trigger, with stop above the relevant resistance/R1 in the illustrated setup. Exact conditions must be formalized from source pages before enabling.

**Important:** The above list is not permission to guess missing details. Claude must inspect the exact PDF pages for each strategy and create the complete rulebook. If exact interpretation still depends on chart reading, expose the threshold/choice in configuration and request user approval before marking the strategy `READY`.

## 5. Architecture overview

Use a **modular monolith** for V1. Keep clear domain boundaries and interfaces so services can be split later if required. Do not begin with microservices; they add deployment and operational complexity without helping this single-user V1.

```mermaid
flowchart TB
  FY[ FYERS API v3 ] --> AD[Broker Adapter]
  AD --> MD[Market Data Ingestion]
  MD --> BUS[Redis Streams / Event Bus]
  MD --> DB[(PostgreSQL + TimescaleDB)]
  BUS --> BAR[5m Candle Builder]
  BAR --> CTX[Market Context Engine]
  CTX --> STR[15 Strategy Modules]
  STR --> SIG[Signal Lifecycle Manager]
  SIG --> OPT[Options Selection & Payoff Engine]
  OPT --> RISK[Risk & Position Sizing Engine]
  RISK --> PT[Paper Trading Simulator]
  RISK --> ALT[Alert Service]
  PT --> DB
  SIG --> DB
  ALT --> TG[Telegram Bot]
  API[FastAPI Backend] <--> DB
  API <--> BUS
  WEB[React Dashboard] <--> API
  API --> AUTH[Authentication & Settings]
```

### 5.1 Core components

1. **FYERS adapter:** OAuth/session lifecycle, symbol master, historical candles, quotes, data WebSocket and (future-only interface) order/account endpoints. V1 must not call transaction/order endpoints.
2. **Market-data ingestion:** Subscribe to underlying indices and selected option contracts; normalize tick messages; persist raw/normalized data; detect feed gaps and stale prices.
3. **Candle builder:** Build 5-minute OHLCV candles from live updates or use FYERS historical 5-minute candles for historical/recovery data. Emit only finalized candles.
4. **Market context engine:** PDH/PDL, CPR, pivots, swing levels, gaps, virgin CPR, current-day range and cross-index context.
5. **Strategy engine:** Fifteen isolated strategy modules sharing a common interface.
6. **Signal lifecycle manager:** Candidate → confirmed → options-mapped → risk-approved → paper-open → closed/invalidated/expired. Deduplicate signals.
7. **Options engine:** Contract discovery, expiry/strike selection, option type, spread construction, liquidity checks, premium calculations, payoff and margin estimates.
8. **Risk engine:** Enforce the daily trade limit, one lot per trade, capital, health and setup checks before any paper trade is opened (no rupee loss caps since v1.8).
9. **Backtesting engine:** Event-driven historical replay, option contract simulation, costs, slippage, fills and performance metrics.
10. **Paper broker:** Simulate fills and exits using live option quotes without placing actual orders.
11. **Alerts:** Telegram and in-app alerts with deduplication and delivery status.
12. **Dashboard/API:** Controls, charts, strategy monitor, alerts, paper positions, backtests, journal and settings.
13. **Scheduler/operations:** Pre-market preparation, token/contract master refresh, session calendar, end-of-day reconciliation and health checks.

## 6. Recommended technology stack

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.12+ | Backend, strategy logic, data processing |
| API | FastAPI + Pydantic v2 | REST API, validation, OpenAPI |
| ASGI server | Uvicorn | API runtime |
| Broker SDK | Current official `fyers-apiv3` Python SDK, behind adapter | FYERS REST and WebSocket integration |
| Data processing | Pandas, NumPy | OHLCV, indicators and research |
| Validation/config | Pydantic Settings + YAML | Typed settings and strategy configs |
| Database | PostgreSQL 16+ | Users/settings/signals/trades/backtests/audit |
| Time-series | TimescaleDB extension | Candles and tick/quote history hypertables |
| Cache/event bus | Redis 7+ | Live state, pub/sub or Streams, locks, deduplication |
| Background jobs | Celery + Redis | Scheduled tasks, data backfills, reports, alerts |
| Frontend | React + TypeScript + Vite | Dashboard SPA |
| UI | Tailwind CSS + shadcn/ui | Consistent responsive interface |
| Charts | TradingView Lightweight Charts | Candlestick/levels/markers |
| Client data | TanStack Query | API caching and polling |
| Telegram | Telegram Bot HTTP API | Notifications |
| Testing | pytest, pytest-asyncio, httpx, Hypothesis | Unit/integration/property tests |
| Frontend tests | Vitest + Playwright | UI and end-to-end tests |
| Containers | Docker Desktop + Docker Compose v2 | Local Windows deployment for V1 |
| Observability | structlog; optional Prometheus/Grafana profile | Local logs and operational metrics |
| Error tracking | Sentry (optional) | Exception reporting |
| CI | GitHub Actions | Lint, test, build and dependency checks |

Pin dependency versions in lockfiles. Avoid adding a second task queue or multiple overlapping state-management libraries.

### 6.1 Suggested repository layout

```text
fyers-options-platform/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/                 # REST routes and websocket endpoints
│   │   ├── core/                # config, logging, security, clock
│   │   ├── broker/
│   │   │   ├── interfaces.py
│   │   │   └── fyers/           # auth, client, history, quotes, sockets, symbols
│   │   ├── market_data/         # ingestion, normalization, candle builder
│   │   ├── market_context/      # pivots, CPR, PDH/PDL, gaps, swing levels
│   │   ├── strategies/
│   │   │   ├── base.py
│   │   │   ├── rulebook/        # versioned YAML strategy configs
│   │   │   └── s01_od.py ... s15_gcbo.py
│   │   ├── signals/             # detection, lifecycle, deduplication
│   │   ├── options/             # chain, selection, spreads, payoff, liquidity
│   │   ├── risk/                # limits, sizing, exposure, lockout
│   │   ├── backtesting/         # replay, fills, costs, metrics, reports
│   │   ├── paper_trading/       # simulated broker, orders, positions
│   │   ├── alerts/              # Telegram, in-app notifications
│   │   ├── services/            # scheduler, calendar, health checks
│   │   ├── db/                  # models, repositories, migrations
│   │   └── schemas/             # API DTOs
│   ├── tests/
│   ├── alembic/
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── app/
│   │   ├── components/
│   │   ├── features/            # dashboard, strategies, backtests, paper, alerts
│   │   ├── hooks/
│   │   ├── lib/
│   │   └── types/
│   └── package.json
├── infra/
│   ├── docker/
│   ├── prometheus/              # optional local observability profile
│   └── grafana/                 # optional local observability profile
├── docs/
│   ├── STRATEGY_RULEBOOK.md
│   ├── API_CONTRACTS.md
│   ├── DATA_DICTIONARY.md
│   └── OPERATIONS_RUNBOOK.md
├── scripts/
├── docker-compose.yml
├── .env.example
├── README.md
└── CLAUDE.md
```

## 7. FYERS integration requirements

Use FYERS API v3 official documentation as the contract. FYERS API plans, endpoint behaviour, SDKs, permissions and rate limits can change; confirm these in the live docs during implementation.

### 7.1 Authentication and secrets

- Create/configure a FYERS API application with required market-data permissions.
- Implement the documented authorization-code/login flow using the current SDK.
- Store app ID, secret and access token only in backend environment/secrets storage.
- Access tokens may expire daily; detect expiry, stop trading analysis that depends on live data, and show `AUTH_REQUIRED` until re-authenticated.
- Never print tokens in logs or return them to the browser.
- Add an authenticated settings screen that shows connection status and token validity without revealing credentials.

### 7.2 Market data

- Use FYERS Data WebSocket for live index/option updates; do not poll REST quotes continuously for live ticks.
- Use REST history for historical candle retrieval and recovery/backfill.
- Subscribe to the exact FYERS symbol format from the current symbol master.
- Handle reconnects, resubscriptions, duplicate/out-of-order ticks, missing updates and stale feed detection.
- Validate every symbol response individually; one invalid symbol must not silently invalidate the entire watchlist.
- Store the raw provider timestamp and normalized UTC timestamp.

### 7.3 History and options data constraints

- The FYERS History API provides OHLCV candle arrays and supports intraday resolutions including 5-minute candles; requests have date-range limits and must be paginated/chunked as documented.
- Historical options P&L requires historical data for the actual expired option contracts. The current FYERS documentation distinguishes Standard and Prime entitlements; Standard currently documents limited expired F&O history and a low daily limit for expired intraday requests, while Prime advertises broader expired F&O access. Confirm the user's actual entitlement before promising backtest coverage.
- Before coding the backtest, run a data feasibility spike: fetch a sample of NIFTY and BANKNIFTY spot candles plus several expired CE/PE contracts across multiple dates and expiries. Record coverage, resolution, missing bars, OI availability and API restrictions.
- If required historical option candles are unavailable or insufficient, support an external licensed historical-options-data adapter. Do not synthesize old option premiums from spot movement and delta and label it actual P&L.
- Archive the symbol/instrument master daily. Persist exchange, symbol, token/id, expiry, strike, option type, lot size, tick size and effective date. Use a stable internal contract ID; never rely on a reusable provider token alone as a permanent contract identity.

### 7.3.1 Historical options data providers (survey as of 2026-12-20)

Survey of Indian broker APIs for intraday history of **expired** NIFTY/BANKNIFTY option contracts. Based on public documentation and developer-forum reports; every entry must be re-verified with a live account during the Phase 0 spike.

| Provider | Expired option intraday data | Depth | Access | Known issues |
|---|---|---|---|---|
| FYERS (primary broker) | Yes, per contract | Prime: 7+ years daily, intraday under Prime rate limits. Standard: daily back to 2024, intraday limited to 10 requests/day | Prime subscription | Prime users report missing NIFTY history before expiry-day changes and missing whole days |
| ICICI Direct Breeze | Yes, by symbol + strike + expiry; 1-minute (1-second claimed); includes OI | About 3 years per FAQ (SDK page claims 10) | Free with an ICICI Direct account | Reported as fairly consistent |
| Upstox | Yes, Expired Instruments API | Not clearly documented | Upstox Plus plan | Reports of empty candles, 400 errors and missing weekly NIFTY expiries |
| Dhan | Partial: rolling series by moneyness (index options up to ATM±10), not fixed contracts | 5 years, 1-minute, with IV, OI and spot | Dhan account | Fixed-strike series must be reconstructed; only valid while the strike stays inside the band |
| Zerodha Kite Connect | No (expired futures only, via continuous data) | — | — | — |
| Angel One SmartAPI | No | — | — | — |
| NSE F&O bhavcopy | Daily OHLC only | Many years | Free | Not usable for 5-minute backtests; use for cross-checks |
| Licensed vendors (e.g. TrueData, MoneyTicks, Expiry Data) | 1-minute datasets / APIs advertised | Varies | Paid | Coverage and licensing unverified; confirm directly |

**Provider decision for V1**

1. **Primary:** FYERS Prime expired F&O data, subject to the Phase 0 coverage spike. FYERS Standard is not sufficient (10 intraday requests/day).
2. **Secondary / cross-check:** ICICI Direct Breeze, implemented as a `HistoricalOptionsDataAdapter`. Used to fill FYERS gaps and to cross-validate candles on overlapping dates.
3. **Fallback:** Dhan rolling options data, only for ATM-near strategies, with fixed-strike reconstruction from the rolling series plus spot, labelled `RECONSTRUCTED_FROM_ROLLING` in every report.
4. Every backtest trade records which provider supplied each leg's candles. Data from different providers must not be mixed within one contract-day without a recorded reconciliation.

```python
class HistoricalOptionsDataAdapter(Protocol):
    provider: str
    async def list_expired_contracts(self, underlying: str, expiry: date) -> list[Instrument]: ...
    async def get_contract_history(self, contract: Instrument, timeframe: str,
                                   start: datetime, end: datetime) -> list[Candle]: ...
    async def coverage(self, underlying: str, start: date, end: date) -> CoverageReport: ...
```

Sources: [FYERS expired F&O data](https://fyers.in/api-docs/v3/api/market-data/expired-fo-data/get-expired-fo-data/), [FYERS plans and limits](https://fyers.in/api-docs/v3/getting-started/plans-and-limits/), [FYERS community: Prime gaps](https://fyers.in/community/t/expired-f-o-data-api-nifty-history-missing-before-expiry-date-changes-whole-days-missing-prime/25531), [ICICI Breeze FAQ](https://icicidirect.com/faqs/f-and-o/what-is-trading-apis), [Breeze SDK](https://github.com/Idirect-Tech/Breeze-Python-SDK), [Upstox expired candles](https://upstox.com/developer/api-documentation/get-expired-historical-candle-data), [Dhan expired options data](https://dhanhq.co/docs/v2/expired-options-data/), [Zerodha support](https://support.zerodha.com/category/trading-and-markets/charts-and-orders/charts/articles/historical-data-for-expired-f-o-contract), [Angel One SmartAPI forum](https://smartapi.angelone.in/smartapi/forum/post/5312).

### 7.4 API rate limits

Implement a central token-bucket/rate-limit service per FYERS API category and configured plan. Handle HTTP 429 and provider retry headers; use exponential backoff with jitter for retryable errors. Do not retry invalid requests indefinitely. Keep a safety margin below published limits. The account is on FYERS API Prime (profile page, 2026-12-21): 10 requests/second, 500/minute, 5,00,000/day; history requests are paced at 8/second and 400/minute.

### 7.5 V1 broker adapter interface

```python
class BrokerDataAdapter(Protocol):
    async def authenticate(self) -> BrokerSession: ...
    async def get_profile(self) -> BrokerProfile: ...
    async def get_symbol_master(self) -> list[Instrument]: ...
    async def get_history(self, request: HistoryRequest) -> list[Candle]: ...
    async def get_quotes(self, symbols: list[str]) -> list[Quote]: ...
    async def stream_market_data(self, symbols: list[str]) -> AsyncIterator[Tick]: ...
```

No `place_order`, `modify_order` or `cancel_order` implementation is permitted in the V1 runtime. If an interface stub is needed for future architecture, it must raise `NotImplementedError` and be unreachable from the API/UI.

## 8. Market data and candle processing

### 8.1 Canonical candle model

```json
{
  "instrument_id": "NSE:NIFTY50-INDEX",
  "timeframe": "5m",
  "timestamp": "2026-12-19T03:45:00Z",
  "open": 0.0,
  "high": 0.0,
  "low": 0.0,
  "close": 0.0,
  "volume": 0,
  "source": "FYERS",
  "is_final": true
}
```

Prices above are schema examples, not market values. Define candle timestamp semantics consistently (bar start time in UTC). Do not mix provider candle-start and candle-end timestamps.

### 8.2 Candle finalization

- Exchange session and 5-minute boundaries use Asia/Kolkata.
- A bar is eligible for strategy evaluation only after its end time and after a configurable finalization grace period.
- Historical and live bars must produce identical canonical OHLCV values when data coverage permits.
- If a bar is incomplete, missing or corrected, mark it and avoid generating a confirmed signal until reconciled.
- Persist feed health and missing-candle events.

### 8.3 Required market context calculations

Implement deterministic, unit-tested services for:

- PDH/PDL and previous close/open.
- Daily pivot points and CPR.
- R1/R2/R3 and S1/S2/S3.
- CPR width and classification, with user-approved thresholds.
- Virgin CPR detection and age.
- Current-day high/low.
- Gap size/direction and gap-fill state.
- Swing highs/lows and prior turning points (parameterized swing definition).
- Supply/demand zone references (initially manual annotation or approved deterministic rules; do not claim a discretionary zone detector is equivalent to the author's chart reading).
- Cross-index state: bullish/bearish/neutral and nearby major level conflicts.

## 9. Strategy engine contract

Every strategy is a pure/deterministic component over finalized candles and a market-context snapshot. It must not make network calls or query the database directly.

```python
class Strategy(Protocol):
    strategy_id: str
    version: str

    def evaluate(
        self,
        candles: Sequence[Candle],
        context: MarketContext,
        config: StrategyConfig,
    ) -> StrategyEvaluation: ...
```

`StrategyEvaluation` must include `status` (`NO_SETUP`, `CANDIDATE`, `CONFIRMED`, `REJECTED`, `NOT_READY`), direction, trigger level, spot entry reference, invalidation level, target candidates, explanation, source/config provenance, candle timestamp and reason codes.

`REJECTED` means the setup triggered but failed a shared check (session window, stop too wide, insufficient room, cross-index block, missing data); its reason codes say which. The engine adds a sixth status, `SUPPRESSED`, for a trigger removed by a conflict rule (rulebook §3): opposite-direction confirmed signals on the same candle (`CONFLICTING_SIGNALS`), or an Evening Star after a confirmed Gap Up Rejection (`DUPLICATE_SETUP`). Rejected and suppressed signals are stored with their reasons; only `CONFIRMED` signals may go on to options selection and risk checks.

Implementation: `scan(candles, context)` returns one evaluation per final candle, and each evaluation uses only candles up to its own (no look-ahead; a test enforces this). A gap in the session's candles stops evaluation at the gap (`DATA_INCOMPLETE`); missing other-index data rejects with `CROSS_INDEX_DATA_MISSING`. Nothing is filled in.

### 9.1 Signal deduplication

Use a deterministic dedupe key:

`trading_date + underlying + strategy_id + direction + trigger_candle_timestamp + rule_version`.

Concrete form: `2026-12-15|NIFTY|S01@0.2.0|LONG|2026-12-15T03:45:00+00:00`. Confirmed same-direction setups on the same candle merge into one signal whose key lists every strategy (`S01@0.2.0+S03@0.2.0`); the merged signal uses the widest of their stops. Research signals are never merged. `strategy_signals.dedupe_key` is unique, so a replay never stores a signal twice.

A strategy cannot emit multiple alerts for the same dedupe key. Re-entry after a closed trade must be an explicit new setup with a new trigger event and must still obey the two-trade daily cap.

### 9.2 Cross-index filter

Use both indices as context, consistent with the book's recommendation. Do not require both indices to emit identical signals in every case unless the individual strategy says so. Make cross-index conditions explicit per strategy: `CONFIRM`, `NEUTRAL_ALLOWED`, or `BLOCK_ON_OPPOSING_MAJOR_LEVEL`, or `CUSTOM` when the rulebook gives a strategy its own rule (S03 PPT: the other index must be beyond its CPR in the trade direction). Record the reason whenever a candidate is blocked.

### 9.3 Rulebook files and feature flags

Each strategy's approved parameters live in `backend/app/strategies/rulebook/<id>_<name>.yaml`, with the shared parameters in `shared.yaml`. These files mirror `docs/STRATEGY_RULEBOOK.md` and are validated strictly on load: unknown keys are refused, and a `READY` strategy cannot have a `NOT_FORMALIZED` provenance entry. Changing a parameter means bumping the strategy's `version`, which is part of every dedupe key. Context-level parameters (near-level tolerance, gap sizes, swing bars) come from the `context` Settings section, so the strategies and the context builder cannot disagree.

Feature flags are the `strategies.enabled` list in Settings: changes need confirmation, are versioned and are audited. Every strategy starts disabled. A disabled strategy can still be replayed in research mode (`signals --research`); its signals are flagged `research` and never reach risk or execution. During the session the scheduler re-runs the enabled strategies one minute after each 5-minute candle closes and stores new signals with mode `LIVE`; replays store mode `REPLAY`.

### 9.4 Trading session

Strategies evaluate only candles inside 09:15–15:30 IST. Since December 2026, index feeds print flat, zero-volume bars after 15:30 and options trade until 15:45 on non-expiry days. Those late bars are reference-only: they are excluded from coverage counts and from strategy evaluation, and no entry rule uses them (the last entry time is 15:00).

### 9.5 Strategy builder (user-built strategies, 2026-12-22)

The owner can build their own strategies in the dashboard (Strategies → New strategy, `/strategies/new`). These are the owner's own rules, so saving one is its approval (§4.4 governs the book's rules).

- **Storage:** table `custom_strategies` (Alembic 0009): id `C001`-`C999`, name (unique among live ones), description, direction, `version` (bumped on every save; the rule version is `1.0.<version>`, so it is part of every dedupe key), the definition (JSONB), `archived`. Deleting archives the row and removes it from `strategies.enabled`; its signals and backtests are kept. Every create, update and archive is written to `audit_log`.
- **Versions** (owner decisions 2026-12-23, Alembic 0011): every edit is saved as a new version, and **every version is a strategy of its own**, listed separately on Strategies with "Version N" under its name. Its id is the strategy id for version 1 (`C002`) and the id plus the version for later ones (`C002v2`, `C002v3`, at most 10 characters), so the ids that existed before 0011 keep meaning what they did. Each version can be enabled, backtested and paper traded by itself; several versions can run side by side. A new version starts switched off; the edited version is left as it was. Editing any version makes the next number. Save is enabled only once something has been edited, and a save that changes nothing makes no version. Deleting a version archives it and switches it off; deleting the last one deletes the strategy. Names are unique between strategies; versions of one strategy may share or change it. Versions are stored in `custom_strategy_versions` (`custom_strategies` keeps the latest version number and settings); those saved before 0011 were recovered from `audit_log`.
- **New strategy page** (owner requests 2026-12-23): two tabs. *Derivatives Strategy* has three sub-tabs: *Index* (index-chart signal strategies, this section), *Options* (option premium breakout, §10.6) and *Futures* (index futures: future scope, outside V1; a switched-off preview of the form that cannot be saved, needing futures contracts and history, live futures quotes, margin and charges, and a futures paper engine first). *Equity Strategy* is reserved for strategies that buy and sell NSE stocks (cash segment) in paper and backtests. That is future scope, outside V1: the tab only previews the form, switched off, and nothing can be saved. It will need stock contract lists, stored stock history, live stock quotes, NSE cash charges and an equity paper engine, specified before it is built.
- **Strategies page** (owner request 2026-12-24): the same tabs. *Equity* lists equity strategies (none yet). *Derivatives* has *Index* (the 15 book strategies and index-condition strategies built in the builder), *Options* (premium-breakout and multi-leg strategies) and *Futures* (none yet). Each tab has its own counts, filters and "New strategy" target.
- **Two switches per strategy** (v1.14): *Backtest* and *Paper trading*, independent. Only strategies on for backtest are listed on the Backtest page; only those on for paper trading trade and are listed on the Paper Trading page. Every strategy, new ones included, is on for backtest until switched off; paper trading starts off and asks for the paper account. Since v1.15 each strategy has its own backtest settings and runs on the Backtest page, linked both ways with its entry here (§12.7).
- **Definition** (`app/strategies/custom.py`, strict Pydantic): one direction (LONG or SHORT); 1-10 conditions that must all hold on a final 5-minute candle; a time window of trigger-candle closes inside 09:20-15:30 (default 09:20-15:00, never after `session.last_entry_time`); 1-5 signals a day; a stop rule; a cross-index mode (off by default, or one of §9.2's modes).
  - **Comparisons:** left operand, operator (above, below, at or above, at or below, crosses above, crosses below, within x% of), right operand.
    - Operands: a candle's open/high/low/close (this candle or up to 5 back, reaching into the previous sessions); a context level (PDH, PDL, previous close, CPR top/bottom/pivot, daily/weekly/monthly pivots, today's open, today's high/low before this candle, the first candle's OHLC once it has closed, the previous day's first-candle high/low); EMA, SMA or RSI (Wilder) of 5-minute closes, period 2-200, computed over the previous sessions and today; a metric (gap %, change % from the previous close, body % of range, range %, CPR width %, candle number); a number.
    - "Crosses" compares with the previous candle.
  - **Candle patterns:** green, red, doji, strong, marubozu, bullish/bearish pin bar, using the rulebook §2.7 definitions, on this candle or up to 5 back.
  - **Missing values:** a value that cannot be computed (no history, or the first candle not yet closed) makes its condition false. Nothing is filled in.
  - **Stops:** beyond the signal candle (default), beyond a level, or a percent or number of points from entry. The shared buffer (0.03%) and maximum distance (0.60%) apply, so a wider stop is rejected with `STOP_TOO_WIDE`.
  - **Exit:** the shared target and exit policy (§2.9 of the rulebook: 2R reference, pivot trailing stop, square-off).
  - **Option trade** (`options`, optional; added 2026-12-22): the strategy's own option plan, replacing Settings → options for its signals.
    - Fields: the order in which structures are tried (long option, credit spread, or either first), the long-option strike (ATM, ITM1, OTM1), the spread's short strike (ATM, OTM1) and width (1-10 strikes), and the minimum days to expiry (0 = nearest listed, including expiry day).
    - Without it, the Settings defaults apply.
    - Liquidity, bid-ask, open-interest and premium limits, one lot per trade, the trade limits and defined-risk-only selling still come from Settings and the risk engine.
    - **Live paper trading:** `with_strategy_options` applies the plan to a signal from a single custom strategy. A signal merged from several strategies on one candle keeps the Settings defaults. The risk event records `option_plan` (`SETTINGS` or `STRATEGY:C###`).
    - **Backtests:** each signal carries the plan (`SignalOptions`). It takes precedence over the run's option-mode and strike overrides for that strategy's signals, and the contracts prepared for a signal depend on its expiry rule and spread width.
- **Triggering:** a signal fires on the first candle in the window where every condition holds, and again only after the conditions have stopped holding (one trigger per run of qualifying candles), up to the daily limit. Candles outside the window never qualify. Triggers go through the same `Strategy.trigger` checks as S01-S15.
- **Integration:** `build_strategies(db=...)` adds the live custom strategies, so the live engine (`replay_day`), research replays and backtests run them exactly like S01-S15. They can be enabled for paper trading (`strategies.enabled` accepts `C###` ids), picked in backtests, and they appear in `GET /api/v1/strategies` (with `custom`: description, plain-language summary, stop, window, definition) and in signals, option setups, the risk engine and paper positions under their id.
- **API:**
  - `GET /api/v1/custom-strategies/catalog` returns the building blocks;
  - `GET`/`POST /api/v1/custom-strategies` list and create; `GET`/`PUT`/`DELETE /api/v1/custom-strategies/{id}` read, update and archive;
  - `POST /api/v1/custom-strategies/preview` runs a draft over one stored NIFTY or BANKNIFTY day without saving it.
- **Dashboard:**
  - The builder has templates (previous-day-high breakout, EMA 9/21 crossover, RSI oversold bounce, first-candle low breakdown), a condition editor, timing and risk sections, and a "Test on a day" panel.
  - The Strategies page shows a "My strategies" group (with a "Build a strategy" card), the plain-language rules on each card, and a right-hand panel with Edit, Delete, the enable switch, backtest results and signal counts.
- **Scope:** custom signal strategies run on NIFTY and BANKNIFTY, like the book strategies. FINNIFTY and MIDCPNIFTY remain chart and research data for them; premium-breakout strategies (§10.6) may also use FINNIFTY and MIDCPNIFTY (2026-12-23).

## 10. Options selection and payoff engine

### 10.1 Mapping spot signals to option contracts

The spot strategy generates direction and an underlying invalidation/target. The options engine then:

1. Resolves the next eligible listed expiry according to configuration and instrument master.
2. Reads the live option chain/quotes and contract metadata.
3. Selects ATM/ITM/OTM distance based on configurable policy (default: ATM; user can change after evaluation).
4. Filters out illiquid contracts using configurable minimum volume/OI, maximum bid-ask spread and maximum quote age.
5. Calculates lot count, premium outlay/credit, maximum loss, max profit, breakeven, margin estimate and costs.
6. Converts the underlying signal invalidation into an option risk/exit model using actual option price observations or a documented pricing/risk model. Do not assume option premium moves exactly by delta times spot movement.
7. Rejects the setup if a reliable option quote is unavailable, quote is stale, spread is too wide, market is halted, contract is invalid, or risk exceeds the budget.

### 10.2 Entry/exit simulation

- Backtests must use historical prices for the selected actual contract(s), not current contract metadata retroactively.
- Model fills using configurable bid/ask rules. For a buy, use ask-side entry and bid-side exit where quote data exists; otherwise apply conservative configurable slippage to OHLC data and label the approximation.
- Use actual lot size and tick size effective on the trade date.
- For spreads, calculate net debit/credit and payoff across all legs. Simulate each leg with realistic fill assumptions and reject partial-leg states in V1 paper trading unless a safe atomic spread simulation is implemented.
- Stop/target triggers must use option premium or the selected underlying-trigger policy consistently. Store which trigger model was used.
- If both stop and target are touched within one historical candle and intrabar ordering is unknown, use the conservative assumption (stop first) or higher-resolution data. Record the assumption in the report.
- Square off all paper positions by the configured intraday cutoff.

### 10.3 Option-selection configuration

Provide settings for: strategy mode (`BUY_OPTIONS`, `DEFINED_RISK_SELLING`, `BOTH`), expiry preference, strike selection (`ATM`, `1_ITM`, `1_OTM`, etc.), max spread percentage/absolute width, minimum volume/OI, maximum quote age, allowed option premium range, max lots, and square-off time. Defaults must be conservative and visible.

### 10.4 Implementation decisions (Phase 4)

- **Contract discovery.** The expiry is the nearest listed expiry in the instrument master at least `min_days_to_expiry` days away (default 0: the expiry day itself is eligible). Live quotes come from one FYERS option-chain call (`/options-chain-v3`, market data only) and are mapped to `contract_key` through the current `instrument_versions` row; a quoted symbol the master does not know is ignored and listed as unmapped. A zero bid or ask is recorded as missing, never as a price.
- **Strike.** ATM is the listed strike nearest the spot (a tie goes to the lower strike); ITM1/OTM1 are one listed strike away. Credit spreads sell the ATM (or OTM1) strike and buy the wing `spread_width_strikes` strikes further out of the money.
- **Liquidity (defaults, all in Settings → Option selection).** Two-sided quote no older than 5 s, bid-ask spread ≤ 3% of mid, open interest ≥ 50,000 and day volume ≥ 50,000 units, long premium between ₹10 and ₹1,000. Every leg of a spread must pass.
- **Fills.** Buy at the ask plus one tick, sell at the bid less one tick, rounded to the contract tick (entry up, stop down).
- **Option stop (§10.1 step 6).** The option is repriced with Black-Scholes at the strategy's spot stop. Volatility is implied from the live **bid** (the lower implied volatility gives a lower stop premium, so more counted risk). Time to expiry is taken at the day's square-off time, capped at now, so the time value the position can lose before the stop is hit is counted. Half the current bid-ask spread is subtracted (bid-side exit). The 20% gap buffer is added on top. A stop closer than 2 × the bid-ask spread is rejected (`STOP_INSIDE_SPREAD`). Delta × spot is never used. The setting `reprice_stop_at_square_off` can switch the time basis to "now".
- **Charges.** A dated schedule (`app/options/charges.py`), so each trade date uses the rates then in force: brokerage per executed order (setting, default ₹20; FYERS Prime is lower), STT 0.15% of sell-side premium from 2026-04-01 (0.10% before), NSE transaction charge 0.03553%, clearing 0.009%, SEBI ₹10/crore, IPFT ₹0.01/crore, stamp duty 0.003% of buy-side premium, GST 18% on brokerage and fees. Source: fyers.in/charges-list (2026-12-15). Dates older than the oldest schedule are flagged approximate.
- **Spreads.** Maximum loss = (width − net credit) × quantity + charges, with charges for four orders at the maximum-loss close. The margin estimate is the full width × quantity (conservative); the broker's SPAN margin is not queried in V1.
- **Mode order.** `options.modes` is tried in order (default: buy options, then credit spreads). Every structure is built, risk-checked and stored; the first one the risk engine allows is marked `selected`.
- **Option target (v1.6).** The target premium is the Black-Scholes price at the spot target with time to expiry taken *now* (the higher premium, so the harder target), less half the spread. A long option whose target premium is not above its entry has no reward and is rejected (`NO_OPTION_REWARD`); near expiry, pricing the target at square-off made the "target" a loss.
- **v1.8:** the target premium above is the 2R reference shown on the setup and alert; it is not an exit (§10.5). `NO_OPTION_REWARD` still applies.
- **Stale signals.** A signal whose candle closed more than `max_signal_age_seconds` (default 240) earlier is not priced (`SIGNAL_STALE`).

### 10.5 Fixed 2R target and pivot trailing stop (v1.8)

- **Target.** The spot target is always entry ± 2 × (entry − spot stop) (rulebook shared policy `FIXED_R`, r_multiple 2). Pivot and CPR levels no longer set the target, and a lack of room to the next level no longer rejects a signal (`INSUFFICIENT_ROOM` is retired; `NEAREST_OF` is kept in code for old rule versions only).
- **No fixed exit.** With `fixed_exit: false` (shared rulebook) a long option does not exit at the 2R premium. It exits only on its stop, at square-off, or by manual or emergency close.
- **Trailing levels.** The day's daily pivot P, R1–R3, S1–S3 and the CPR top and bottom, sorted and de-duplicated.
- **Rule (long).** After each 5-minute spot candle *closes* (trigger `CANDLE_CLOSE_BEYOND`), take the highest level that lies strictly between the entry and that close. If one exists, the spot stop moves to the level just below it. Example: close above R1 → stop to the CPR top or P (whichever lies just below R1); close above R2 → stop to R1. If the crossed level is the lowest level, the stop stays. Short signals mirror this (close below S1 → stop to the level just above S1).
- **Never loosens.** The spot stop only moves toward the trade; the option stop only rises.
- **Option stop.** On each move the option is repriced with Black-Scholes at the new spot stop, using the volatility implied at entry and time to expiry from now, less half the current bid-ask spread, rounded down to the tick. If that is below the current option stop, the stop is unchanged.
- **Scope.** Long options only. Credit spreads have no stop and close at square-off.
- **Live.** The paper monitor applies the rule to each new final candle after the position opened, stores every move in the position payload (`trail`), and queues a `PAPER_TRAIL` alert.
- **Backtest.** The rule is applied at each spot bar close; the new option stop applies from the next bar (half spread from the assumed spread on the bar's open). The spot-only study applies the same rule to the spot stop.

### 10.6 Trade policy and option premium breakout strategies (v1.9)

- **Trade policy.** Holding, daily trade limit and size are properties of a strategy, not global rules (owner decision 2026-12-23). `TradePolicy`: `holding` `INTRADAY` (closed at the policy's `square_off`, else Settings) or `OVERNIGHT` (held after the session, closed at `exit_next_day_at` on the next live session); `sizing` `FIXED_LOTS` (`lots`) or `RISK_BUDGET` (lots = rupee budget / (entry − stop) × lot size, rounded down, at most `lots`; fewer than one lot rejects with `RISK_BUDGET_TOO_SMALL`). The premium must fit the capital still free (`CAPITAL_EXCEEDED`). In this version the policy is carried by premium-breakout strategies; index-signal strategies keep one lot and the Settings 15:20 square-off. (v1.11) The daily trade limit and capital are the strategy account's (§11.3), not the policy's; a stored policy `max_trades_per_day` is ignored.
- **Option premium breakout** (`kind: premium_breakout`, strategy builder). Settings of its own, defaults from the owner's "BTST 9-20 Option Buying Strategy" v1.0: index NIFTY (or BANKNIFTY, FINNIFTY, MIDCPNIFTY; contracts, lot and tick sizes from the FYERS symbol master); sides CE and PE, independent; at `selection_time` (09:20, a 5-minute close) each side takes the contract of the chosen expiry whose last traded price is inside [`premium_min`, `premium_max`] (₹50–75, inclusive) and nearest `premium_target` (₹62.50); ties go to the higher volume, then OI, then the lower strike. Expiry: the nearest listed expiry, skipping one that expires that day (`skip_expiry_day`), at least `min_days_to_expiry` away. The contract and its price are frozen. Entry when the premium reaches `entry_multiplier` (1.5) × the frozen price; an untriggered entry expires at `entry_until` (`SESSION`) or stays live into the next session until the exit time (`UNTIL_EXIT`, overnight only). Stop `stop_multiplier` (0.5) × the entry fill, never moved, no target. After `max_stops_per_day` (1) stops, counted across both sides (`STRATEGY`) or per side (`PER_SIDE`), waiting sides expire (`DAY_STOP_LIMIT`). Policy: overnight, exit 09:25 next trading day, 1 lot, 2 trades a day. Re-entry after a stop is not modelled. These trades have their own allowance: they do not count against the Settings trade limit of the index strategies.
- **Selection completeness.** If the contracts available end on the out-of-the-money side at a price still above the target, a contract further out could be nearer the target: the side is not traded (`SELECTION_DATA_INCOMPLETE`), never guessed.

### 10.7 Multi-leg option strategies (v1.12; engine v1.13)

Owner decisions 2026-12-23: the strategy builder is generic. A strategy is any set of option legs, each bought or sold; **every strategy carries its own settings** rather than the fixed rules above, and a selling leg may be naked. The BTST 9:20 strategy (§10.6) must be expressible in it, and the engine must run any strategy the page can build. Paper-only still holds: nothing is sent to a broker.

- **Definition** (`kind: option_legs`, `app/strategies/option_legs.py`). Strategy: `underlying` (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY); `strategy_type` `INTRADAY`, `BTST` (buy today, sell tomorrow) or `STBT` (sell today, buy tomorrow); `entry_time` and `exit_time` in IST, whole minutes, 09:15-15:30, entry before 15:30. Intraday exits the same day after the entry; BTST and STBT exit at `exit_time` on the next trading day. 1-10 `legs`.
- **Leg.** `lots` 1-50; `position` BUY or SELL; `option_type` CE or PE; `expiry` WEEKLY, NEXT_WEEKLY, MONTHLY, NEXT_MONTHLY; `strike` criteria; optional `target`, `stop_loss` (`unit` POINTS or PCT of the leg's entry premium) and `momentum`. A buy leg's percentage stop is below 100%, as is a sell leg's percentage target (a premium cannot go below zero).
- **Strike criteria.** `STRIKE_TYPE`: ATM, ITM1-ITM10, OTM1-OTM10, counted in listed strikes from the ATM strike at the entry time. `PREMIUM_RANGE` (lower < upper): the contract whose premium is nearest the middle of the range. `PREMIUM_GTE`: the lowest premium at or above the value. `PREMIUM_LTE`: the highest at or below it. Ties go to the higher volume, then the higher open interest, then the strike nearer ATM. Premiums are the last traded prices at the entry time; a contract with no price then is not a candidate, and a leg with no candidate is not traded, never guessed.
- **Expiry.** Resolved from the expiries the symbol master lists for the index on the trading day: WEEKLY the nearest, NEXT_WEEKLY the one after it, MONTHLY the last expiry of the nearest expiry month, NEXT_MONTHLY that of the month after. Where an index lists only monthly contracts, WEEKLY and MONTHLY resolve to the same contract. **BTST and STBT on an expiry day** skip the contract that expires that day and use the next one, as the trade is held overnight.
- **Momentum.** Simple momentum (per leg): after the entry time, the leg waits for its premium to move by the set points or percent, up or down, from the entry-time price, and is entered then. Overall momentum: all legs are entered together when their combined premium moves by the set amount. A strategy uses one or the other, not both.
- **Overall exits.** `overall_stop_loss` and `overall_target`: `MAX_AMOUNT` (rupees of combined P&L across legs) or `PREMIUM_PCT` (percent of the total entry premium). Reaching either exits every open leg.
- **Strategy setting** `stop_cancels_waiting` (v1.13): after a leg's stop loss, legs still waiting to enter are cancelled for the day. With it, the BTST 9:20 strategy (§10.6) is two buy legs (CE and PE, premium range ₹50-75, simple momentum +50%, stop 50%, BTST, entry 09:20, exit 09:25).
- **Engine (v1.13).** Rules shared by paper and backtest: `app/options/legs.py`. A day is one cycle per strategy (a `premium_cycles` row with the definition's kind; `sides` holds `L1`..`Ln` and `OVERALL`).
  - *Selection* at the entry time, once (paper: a worker more than 2 minutes late records `SELECTION_MISSED`). If any leg has no contract, no leg trades (`LEG_NOT_SELECTED`), unless every leg has its own simple momentum: those legs trade independently.
  - *Entry.* Legs without momentum enter together at the entry time; legs with simple momentum enter on their own when their premium (paper: last traded price) moves by the set amount from the entry-time premium; overall momentum enters all legs together when the sum of their premiums moves by it. Entries are possible until the exit time (intraday) or 15:30 of the entry day (BTST/STBT); not triggered by then is `ENTRY_NOT_TRIGGERED`. A buy fills at the ask plus the entry slippage, a sell at the bid less it.
  - *Account.* Each leg is a paper position of its own in the strategy's account. Legs entering together count as one trade against the account's daily limit; a leg entering on its own momentum counts as one. A bought leg ties up its premium. A sold leg ties up margin: the strike width × quantity when a bought leg of the same type, expiry and at least its quantity further out of the money hedges it (each bought leg hedges one), otherwise 15% of the index value × quantity. This is an approximation of exchange margin (no margin data is fetched); the capital still free must cover it (`CAPITAL_EXCEEDED`). The risk booked is the distance to the leg's stop × quantity, or without a stop its premium (buy) or margin (sell).
  - *Exits.* A leg's target and stop are set from its entry fill and checked on its closing price: the bid for a bought leg, the ask for a sold one; the stop first. The overall stop loss and target act on the combined gross P&L of the entered legs (closed ones at their exits, open ones at the closing price) and close every open leg (`OVERALL_STOP`, `OVERALL_TARGET`); waiting legs are then cancelled. The time exit is at the exit time (BTST/STBT: of the next live session); with no fresh quote then, the last quote is used after `last_quote_close_after_minutes`, flagged `LAST_QUOTE_CLOSE`. Positions are managed only in a live session. Emergency stop and manual close act on these positions as on any other. The paper monitor leaves the rest to the legs engine.
  - *Backtest* (`app/backtest/legs.py`) on stored 5-minute option candles, with the fill model of §12 (no bid/ask history: the price is the mid; spread and slippage assumed). Strike types use the index close of the last candle before the entry time; premium criteria the close of each stored contract's latest candle at or before it. Legs without momentum fill at the open of the first candle at or after the entry time that each has (within 10 minutes; else `NO_QUOTE_AT_ENTRY`). Momentum and leg exits: a candle opening beyond the level fills at its open (gap), one trading through it at the level. A candle reaching both a leg's stop and its target, or a momentum entry candle reaching the stop, counts as stopped (`AMBIGUOUS_BAR`). Overall momentum and overall exits are checked on candle closes and filled at them (`OVERALL_ON_CLOSE`). The report lists cycles, legs entered and not, results by leg, exit reason and year, and whole-day P&L. Missing option history is recorded in `data_coverage`, never filled in.

## 11. Risk engine (mandatory gate)

The risk engine is the only component allowed to authorize a paper position. Strategy modules cannot bypass it.

### 11.1 Pre-trade checks

Reject a trade if any condition is true:

- Daily opened-trade count is already 2.
- *(v1.8: the daily loss cap and the ₹500 per-trade cap are removed; risk is computed and stored but does not reject.)*
- A long option has no valid option stop level, or its stop is too close to survive the current bid/ask spread.
- Contract is illiquid, stale or invalid.
- Spread maximum loss cannot be determined.
- One lot's premium outlay / margin exceeds available capital (start-of-day capital less capital in use).
- Feed, broker session, market status or instrument master is unhealthy.
- Strategy is disabled, not ready, or has unresolved required rule conditions.

### 11.2 Risk formula

For a single long option (stop-based risk):

`risk_per_unit = (entry_premium - option_stop_premium) + slippage_gap_buffer_per_unit`

`trade_risk = quantity * risk_per_unit + estimated_round_trip_costs`

- `entry_premium` is the expected fill (ask side for a buy, plus configured slippage).
- `option_stop_premium` is the option premium at which the position exits. It is derived from the strategy's spot invalidation using actual option price observations or a documented pricing/risk model (§10.1 step 6), rounded to the tick. Do not assume premium moves exactly by delta × spot movement.
- `slippage_gap_buffer_per_unit` is configurable (absolute ₹ and/or % of the stop distance) and must be visible in the setup. It must not be zero by default. **User-approved default: 20% of the stop distance** (`slippage_gap_buffer_per_unit = 0.20 × (entry_premium − option_stop_premium)`). Example: entry ₹100, stop ₹80 → stop distance ₹20, buffer ₹4, risk ₹24 per unit before costs. Changing it requires confirmation and is audited (§14.3).
- The intraday stop is mandatory for every long-option paper position. A position without an active stop must not be opened.
- `capital_deployed = quantity * entry_premium + estimated_round_trip_costs` is tracked separately and must not exceed available capital (§11.1). It is not counted as risk.
- The full premium remains the theoretical worst case and must still be shown in the setup as `premium_at_risk` for information.

For a defined-risk credit spread:

`max_loss = (spread_width - net_credit_received) * quantity + estimated_costs`, using valid contract multipliers/lot sizes and exchange tick rules. Spread risk is width-based in V1; a stop on a spread may exit early but never reduces its counted risk (user decision, §22 item 9).

For a debit spread, calculate max loss as net debit paid plus costs.

`quantity = 1 lot` (v1.8). The risk of that lot is computed as above and stored. If its `capital_deployed` exceeds available capital, reject (`CAPITAL_EXCEEDED`).

Daily loss calculation:

`daily_net_pnl = realized_gross_pnl + unrealized_mark_to_market_pnl - estimated_or_actual_charges`.

`daily_net_pnl` and open risk are reported; since v1.8 they do not block new trades. A stop overrun is recorded at its full realised loss.

### 11.3 Risk state machine

- `NORMAL`: new setups can be considered.
- `TRADE_LIMIT_REACHED`: two positions have been opened today.
- *(`DAILY_RISK_LOCKED` retired in v1.8.)*
- `DATA_GUARD`: market feed or contract data unhealthy.
- `MANUAL_PAUSE`: user paused paper trading.

Only the next trading session may automatically clear `TRADE_LIMIT_REACHED`. `DATA_GUARD` clears only after feed/data health is restored. `MANUAL_PAUSE` requires user action.

### 11.4 Implementation (Phase 4; caps removed in v1.8)

*v1.8:* `RiskLimits` is now the trade limit and `lots_per_trade` (1). The decision is one lot unless a check fails. The remaining reason codes are `TRADE_LIMIT_REACHED`, `MANUAL_PAUSE`, the data-guard codes, `STRATEGY_NOT_ENABLED`, `SETUP_INVALID` and `CAPITAL_EXCEEDED`. `risk_events.per_trade_cap` and `remaining_daily_risk` are null for new decisions. Stored settings that still carry `max_risk_per_trade_pct` or `max_daily_loss_pct` are read with those keys dropped. The text below describes the Phase 4 engine.

The engine (`app/risk/engine.py`) is pure: day state, limits, health and a setup in; a decision out. Caps are percentages of start-of-day capital, which is initial capital plus all earlier days' net P&L. The daily budget for a new trade is the daily limit, less today's net loss (profits never enlarge it), less open risk. `TRADE_LIMIT_REACHED` and `DAILY_RISK_LOCKED` are sticky for the day. Charges count toward the daily loss. A stop overrun is booked at its full realised loss and its size recorded.

Every decision is stored in `risk_events` with its reasons and the remaining budget; every setup in `option_setups` with legs, quotes, pricing inputs, per-lot risk, capital and charges; the day in `daily_risk_state`. Reason codes: `TRADE_LIMIT_REACHED`, `DAILY_RISK_LOCKED`, `MANUAL_PAUSE`, `FEED_UNHEALTHY`, `BROKER_SESSION_INVALID`, `INSTRUMENT_MASTER_STALE`, `MARKET_CLOSED`, `STRATEGY_NOT_ENABLED`, `SETUP_INVALID` (with the setup's own codes, such as `SPREAD_TOO_WIDE` or `STOP_INSIDE_SPREAD`), `RISK_OVER_TRADE_CAP`, `SPREAD_MAX_LOSS_OVER_CAP`, `RISK_OVER_DAILY_BUDGET`, `CAPITAL_EXCEEDED`, `BELOW_ONE_LOT`.

Phase 4 stops at the decision. No paper order is placed and nothing counts as an opened trade until the paper engine (Phase 6) opens a position.

### 11.5 Strategy accounts (v1.11, owner decisions 2026-12-23)

- **Own account each.** Capital and risk limits are no longer Settings. Every strategy, book or strategy-builder (each version is its own strategy, §9.5), has its own paper account: `capital_inr` (₹10,000-₹10 crore, default ₹1,00,000), `max_trades_per_day` (default 2; at most 2 for S01-S15, the spec ceiling; 1-10 for strategy-builder strategies) and `gap_buffer_pct_of_stop` (20-100%, default 20). They are stored in Settings → `strategies.accounts` (versioned and audited like any setting) and kept when the strategy is switched off.
- **When they are set.** Switching a strategy on for paper trading (Strategies) asks for its account; it can be edited later from the strategy's panel. A backtest takes an account for each strategy in the run, prefilled from its paper account. A strategy switched on without one gets the default.
- **Books.** `daily_risk_state` has one row per trading day and strategy (migration 0012). An account's start-of-day capital is its `capital_inr` plus the net P&L of its own earlier days; its trade count, open risk, capital in use and locks are its own. One strategy reaching its trade limit or losing money never blocks another. Every paper position names its account (`paper_positions.account`). A signal that several strategies gave on one candle trades in its primary strategy's account. Pause and emergency stop still act on all accounts. Rows and positions from before v1.11 belong to the former single account, `SHARED`, kept as history.
- **Backtests** replay each strategy in its own account in the same way (§12.6 for premium breakout); the report lists every account's capital, limits and end capital. Runs stored before v1.11 with one capital and trade limit apply them to every strategy of the run.
- **Settings** keep the fixed rules (one lot per trade, a stop required, no naked selling, unrealised P&L and charges counted). Stored Settings versions from before v1.11 still load: their capital and limits become the account of every strategy that was enabled.

## 12. Backtesting engine

Use an event-driven engine, not only vectorized signal calculations. The engine must replay finalized underlying 5-minute candles, strategy events, option contract prices and simulated fills in chronological order.

### 12.1 Backtest inputs

- Date range and exchange calendar.
- Underlying: NIFTY, BANKNIFTY or both.
- Strategy selection and rule versions.
- Option mode: long options, defined-risk selling, or both.
- Expiry/strike selection policy.
- Capital and risk limits.
- Brokerage, statutory charges, taxes and slippage model.
- Data source/coverage metadata.

### 12.2 Metrics

- Total trades and trades per strategy/underlying/direction.
- Gross and net P&L.
- Brokerage, taxes, spread and slippage cost breakdown.
- Win rate, average win/loss, expectancy, average R multiple.
- Profit factor.
- Maximum drawdown and drawdown duration.
- Largest loss and consecutive losses.
- Stop overruns: count, and planned vs realised loss per trade (worst and average overrun in ₹ and R).
- Capital utilization and margin peak.
- Rejection counts by reason (risk, liquidity, no data, cross-index conflict, etc.).
- Results by month, weekday, expiry proximity, time-of-day, strategy and instrument.

### 12.3 Bias and integrity controls

- No look-ahead: context levels must be computed only from data available at that timestamp.
- No survivorship bias in historical contract selection; use contract master as of historical date.
- Include expired contracts and correct lot sizes/tick sizes for each date.
- Do not use future option chain values to select a contract.
- Model realistic quote spread, slippage, costs and partial/missing bars.
- Keep raw data source and checksum/version for reproducibility.
- Report data coverage and assumptions alongside every result.
- Provide a train/validation/test date split for parameter evaluation; do not optimize and report performance on the same period without disclosure.

### 12.4 Spot-only research mode

If historical options data is unavailable, allow a separate `UNDERLYING_SIGNAL_BACKTEST` that evaluates entry/exit on the underlying spot only. Label all reports prominently: **“Spot signal study — not an options P&L backtest.”** Do not mix these results with options strategy returns.

### 12.5 Implementation (Phase 5)

- **Runs.** A backtest is a stored `backtest_runs` row (parameters, status QUEUED → RUNNING → DONE/FAILED, versions, coverage, metrics, assumptions) with one `backtest_trades` row per confirmed signal: `TRADE` with legs, fills, costs and P&L, or `REJECTED` with reasons. Started from the Backtests page or `POST /api/v1/backtests` (run by the Celery worker), or synchronously with the `backtest` CLI. Requests may override capital and the trade limit, never above the spec ceilings (v1.8: the retired risk-percentage keys are ignored); at most 800 days per run.
- **Versions.** Each run stores the code build, rulebook and per-rule versions, context version, settings version, a hash of the lot-size table, the charge schedules and the trigger model, so a result can be reproduced or explained.
- **Signals.** The live strategy engine replays stored final 5-minute index candles day by day, with the same market context and shared checks as live (no look-ahead). Days without index candles are listed as missing coverage.
- **Contracts.** The expiry is the nearest listed expiry as of the trade date from FYERS `expiry_dates` (refreshed each run, stored in `option_expiries`; monthly = a futures contract shares the expiry). Strikes come from the contract list FYERS reports for that expiry (`history_underlying_symbols`, stored in `expired_contract_lists`) or the current symbol master for unexpired contracts, so contracts that later disappeared are still there (no survivorship bias). ATM is chosen from the spot at the signal candle; only the strikes around it are downloaded.
- **Lot sizes.** A dated reference table (`app/backtest/reference/lot_sizes.yaml`) keyed by contract expiry, each entry citing its NSE circular. NIFTY: 75 (expiries from 2018-10-25; lot raised from 25 in August 2015, press report, circular not found), 50 from 2021-07-29 (NSE/FAOP/47854; the July 2021 weeklies kept 75), 25 from 2024-05-02 (NSE/FAOP/61415, confirmed through broker notices; the April 2024 monthly kept 50), 75 from 2025-01-02 (NSE/FAOP/64625; the 2025-01-30 monthly kept 25), 65 from 2026-01-06 (NSE/FAOP/70616). BANKNIFTY: 40 (expiries from 2018-10-11), 20 from 2018-11-01 (NSE/FAOP/39012; all contracts moved after the October 2018 expiry), 25 from 2020-07-30 (FAOP44039 per broker notices; the July 2020 weeklies kept 20), 15 from 2023-07-27 (NSE/FAOP/56233; the July 2023 weeklies kept 25), 30 from 2025-02-26 (NSE/FAOP/64625), 35 from 2025-07-31 (NSE/FAOP/67372), 30 from 2026-01-27 (NSE/FAOP/70616); the 2025-06-26 expiry is left unknown because the sources disagree. Single-expiry exceptions carry their own source. Contracts expiring before the first entry, or marked unknown, are rejected (`LOT_SIZE_UNKNOWN`), never guessed. (Extended 2026-12-21; NIFTY and BANKNIFTY back to 2018 added 2026-12-22.)
- **Option data.** 5-minute candles with OI from FYERS (`fno_historical_data` for expired contracts, `history` otherwise), stored per contract-day with `data_coverage`; each day used is recorded as `SINGLE_SOURCE` in `data_reconciliations` and the id is kept on each trade leg. Requests are paced under the FYERS limits (8/s, 400/min on Prime) and retried after a rate-limit reply (including "Too many requests" and per-minute or per-second limit replies); a day that still fails is recorded `FAILED` and retried on a later run. A daily-limit reply ("requests/day") stops the download at once (`ProviderLimitReached`): days already saved are kept, nothing further is requested, the index backfill logs a `PROVIDER_DAILY_LIMIT` system event and a rerun continues from where it stopped. (Added 2026-12-22 after a BANKNIFTY run kept sending ~25,000 requests that FYERS refused under a Standard-plan limit of 5,000/day.)
- **Bulk history (2026-12-22).** FYERS serves NIFTY index 5-minute candles from 2018-01-01 (earlier requests are refused) and option expiries from the 2018-10-25 monthly. `backfill --start` downloads the index; `options-backfill --underlying NIFTY --start 2018-10-01` downloads, for each trading day, the two nearest expiries (none more than 70 days out) and calls and puts from 10 strikes below the day's index low to 10 above its high, through the same coverage-aware ingest, so a rerun skips stored days. First NIFTY run: 30,204 contracts, 31,180 requests, no errors; contract-days COMPLETE 181,480, PARTIAL 20,806, NOT_AVAILABLE 18,698, EMPTY 1,401; two expiries had no contract list from FYERS. Stored: 278 contracts in 2018 (from October) and 2,700–4,300 a year from 2019 to 2026. BANKNIFTY (index from 2018-01-01; options completed by a second run after the first hit a Standard-plan daily limit): 31,081 contracts; contract-days COMPLETE 195,437, PARTIAL 40,530, NOT_AVAILABLE 24,786, EMPTY 2,710, none FAILED; 2,700–4,800 contracts a year from 2019 to 2024, then 1,600–2,200 from 2025 when BANKNIFTY had only monthly expiries.
- **Futures history (2026-12-22).** `futures-backfill --start 2018-10-01` downloads every monthly index future over its listed life (about 95 days before expiry, clipped to the requested range), using the futures symbol FYERS lists for each past expiry and the symbol master for current ones; coverage-aware and stopped by a daily-limit reply like the other downloads. First run: 101 contracts per index, 196 requests each, no errors, no expiry without a futures symbol. Contract-days NIFTY COMPLETE 6,041, PARTIAL 18, NOT_AVAILABLE 725 (days before a contract listed), EMPTY 7; BANKNIFTY COMPLETE 5,905, PARTIAL 129, NOT_AVAILABLE 740, EMPTY 7. Futures candles are stored for research; backtests do not use them yet.
- **FINNIFTY and MIDCPNIFTY history (2026-12-22).** Research and chart data only: no strategies, paper trading or backtests, so no dated lot-size table yet (current lots in today's FYERS symbol master: FINNIFTY 60, MIDCPNIFTY 120; historical lots must come from NSE circulars before any backtest uses them). Index 5-minute candles: FINNIFTY from 2018-01-01, MIDCPNIFTY from 2022-07-18 (the first day FYERS serves). Options (same `options-backfill` rules as NIFTY): FINNIFTY 13,889 contracts with candles from 2021-01-11 (1,100–3,700 a year), MIDCPNIFTY 9,073 from 2022-07-22 (1,500–4,000 a year from 2023). Futures: FINNIFTY 110 monthly contracts from 2021-01-11, MIDCPNIFTY 81 from 2022-01-24. All runs finished with no errors and no expiry missing its contract list or futures symbol. Contract-days (options and futures) FINNIFTY COMPLETE 54,504, PARTIAL 32,966, NOT_AVAILABLE 79,485, EMPTY 29,739; MIDCPNIFTY COMPLETE 52,014, PARTIAL 22,160, NOT_AVAILABLE 52,811, EMPTY 32,745. Current contracts arrive with the daily symbol-master load; the November–December 2026 days were filled by a top-up run after the master was reloaded with both indices.
- **Fills.** There is no historical bid/ask. The option bar's open is taken as the mid, with an assumed spread (default 1% of premium) and slippage ticks (default 1) per fill. Entry is at the open of the bar after the signal candle. Setups are built by the live code (`build_long_option`, `build_credit_spread`) on a synthetic quote and checked by the live risk engine; quote-age and day-volume filters are replaced by a per-bar volume minimum.
- **Exits.** Long options exit on the option premium (`OPTION_PREMIUM` trigger). Since v1.8 there is no target exit and the stop trails (§10.5). Before v1.8, the stop was checked before the target within a bar; a bar opening through the stop fills at its open (overrun counted in full); otherwise square-off at 15:20 IST. Credit spreads have no stop and close at square-off. Charges use the schedule in force on the trade date.
- **Stop trigger models (2026-12-21, research option).** A backtest may set `trigger_model`: `OPTION_PREMIUM` (default, as live), `UNDERLYING_TOUCH` (exit when the index trades through the spot stop, sold at the option bar's low, or its open on a gap) or `UNDERLYING_CLOSE` (exit when a 5-minute index candle closes beyond the spot stop, sold at the next option bar's open). Over 1 Jan 2025 – 19 Dec 2026 at ₹1,00,000, with all 15 strategies: option premium 287 trades, −₹99,923, profit factor 0.76; index touch 105 trades, −₹99,952, profit factor 0.39 (capital used up in 2025); index close 347 trades, −₹97,048, profit factor 0.80. None is profitable, so live paper trading keeps `OPTION_PREMIUM`.
- **Capital.** One lot per trade (v1.8); the lot must fit in start-of-day capital, which carries the previous days' net P&L, less capital in use.
- **Metrics.** As §12.2, plus a chronological 60/20/20 train/validation/test split of the trading days. Spot-only runs (§12.4) report index points and carry the required label.

### 12.6 Premium-breakout backtests (v1.9)

- **Replay** (`app/backtest/btst.py`), one cycle per strategy and trading day, on stored 5-minute option candles (no bid/ask history). The selection price is the close of each contract's latest candle at or before the selection time that day; contracts come from the FYERS contract list of the expiry and must have stored candles (the bulk download covers 10 strikes beyond each day's index range, so on most days the selection is complete; measured 2026-12-23: a ₹50–75 call and put existed at 09:20 on more than 90% of NIFTY days in every year 2019–2026).
- **Fills.** As §12.5 (bar price = mid, assumed spread and slippage). A candle opening at or above the trigger fills at its open; one trading up to it at the trigger. A later candle opening at or below the stop fills at its open (loss beyond the stop, `STOP_GAP`); one trading down to it at the stop. An entry candle that reached the trigger on its high and also the stop is counted as stopped (`AMBIGUOUS_BAR`). Overnight positions close at the open of the first candle at or after the exit time on the next day with index candles; with no candle then, at the last close seen (`EXIT_ON_LAST_PRICE`).
- **Report** (`metrics.premium_breakout`): why sides were not traded, results by side, year, days to expiry, overnight index gap (±0.25%) and exit reason, and counts of gap entries, next-session entries, stop gaps, ambiguous candles and losses beyond the stop. Results are attributed to the selection day. Premium strategies keep their own capital track from the run's capital.

### 12.7 Backtest page and results dashboard (v1.15)

- **Strategies.** The page lists only the strategies on for backtest (§9.5) and runnable; one switched off is not offered, and a link to it says so. Each has its own backtest settings, stored in `strategies.backtests` (`GET /api/v1/backtests/configs`, `PUT /api/v1/backtests/configs/{id}`; each save is a settings version): period, index and mode (index strategies only; option strategies pick their own index, expiry and strikes), stop trigger model, assumed spread and slippage, and an optional backtest account (none = the strategy's paper account). A run backtests that one strategy; `GET /api/v1/backtests?strategy=ID` lists the runs that included it. Runs from before v1.15 with several strategies stay listed under each of their strategies.
- **Links.** Each strategy on the Backtest page links to its Strategies page entry (`/strategies?sel=ID`, on the Options tab for option strategies); a strategy's Strategies page entry links to its Backtest page entry (`/backtests?strategy=ID`).
- **Dashboard.** A finished run shows every §12.2 metric: net and gross P&L, return and end capital; trades, wins, losses and rejections; win rate, average win and loss, expectancy, average R, profit factor, gross profit and loss, best trade and average holding time; maximum drawdown with its start and the longest drawdown in days, largest loss, losing and winning streaks; stop overruns (count, worst and average in ₹ and R, and the trades); capital deployed (premium paid or margin blocked), peak and average utilisation of the starting capital and days traded; the cost breakdown; the equity curve with a table view; the train/validation/test split (§12.3); results by strategy, index, direction, instrument, structure, month, weekday, time of day, days to expiry and exit reason; the premium-breakout and multi-leg reports (§12.6, §10.7); rejections by reason and signals not confirmed; accounts; the trades; assumptions, data coverage, versions and inputs.

## 13. Live paper-trading engine

- Consume live FYERS data WebSocket updates.
- Finalize 5-minute index candles, update context, evaluate ready strategies and pass confirmed signals through options selection and risk checks.
- Simulate entries/exits from live option quotes with bid/ask-aware pricing and configured slippage.
- Store all paper orders, fills, positions, P&L, charges and rejection reasons.
- Every long-option paper position carries an active option stop from entry. Simulate stop exits at the bid available when the stop is crossed, not at the stop level; record planned vs realised loss and flag overruns.
- Support manual pause/resume and a global emergency pause for paper trading.
- Never call FYERS transaction endpoints.
- Show a persistent UI banner: `PAPER MODE — NO REAL ORDERS ARE SENT`.

### 13.1 Implementation (Phase 6)

- **Entry.** When a live confirmed signal's first allowed setup is selected (§10.4), it is opened at once as a paper position, filled at the quotes it was priced on: buy legs at the ask plus `entry_slippage_ticks`, sell legs at the bid less them. The position, one `paper_orders` row and one `paper_fills` row per leg (with the bid, ask and quote time used) are stored, and the day's `daily_risk_state` books the trade, its counted risk and capital.
- **Monitor.** A worker task runs every 5 seconds in the session (and at any time while a position is open), one run at a time. It reads best bid/ask for every open leg from FYERS `/data/quotes` (market data only), stamped with the fetch time; a zero or missing bid/ask is missing.
- **Exits.** Long options: when the bid is at or below the option stop, the position is sold at that bid less `exit_slippage_ticks` (not at the stop level). Since v1.8 there is no target exit; the stop trails behind pivots (§10.5). Credit spreads have no stop or target. Every position is closed at the square-off time (default 15:20 IST) at bid (sell legs) / ask (buy legs). A quote older than `max_exit_quote_age_seconds` (default 15) never triggers an exit. If no fresh quote arrives within `last_quote_close_after_minutes` (default 10) of square-off, the position is closed on its last marked quote and flagged `LAST_QUOTE_CLOSE`.
- **P&L.** Charges for every simulated order use the dated schedule (§10.4). The realised loss counts in full against the day; a loss beyond the planned risk is a stop overrun, stored on the position and flagged. Open positions are marked at bid/ask each run (v1.8: there is no daily lock).
- **Controls.** `execution.paper_paused` is a global pause, kept across days and restarts: no new paper entry (the risk engine rejects with `MANUAL_PAUSE`); open positions are still managed. Emergency stop pauses and closes every open position now, on fresh quotes or else the last marked quote (flagged). A single position can be closed manually on a fresh quote. Each action is audited.
- **Restart recovery.** All state is in PostgreSQL; the monitor reads open positions and the day's risk row on every run. A position still open from an earlier trading day (the stack was down at square-off) is closed on its last marked quote, booked to its own day, flagged `LAST_QUOTE_CLOSE` and logged as a system event; with no quote at all it stays open and is reported.
- **Paper-only guard.** No module under `app/paper` calls a broker order or transaction endpoint; a test checks the source for order method names.

### 13.2 Premium-breakout strategies in paper trading (v1.9)

- **Cycle.** One `premium_cycles` row per enabled strategy and trading day holds the strategy's settings as they were, the frozen contracts, their selection prices and triggers, and each side's state (`WAITING`, `OPEN`, `DONE` with a reason). The paper monitor (every 5 seconds) runs the cycles before managing positions; all state is in PostgreSQL, so a restart carries on.
- **Live session.** Selection, entries and exits of these positions happen only while the market is in regular hours and the data feed is live (a holiday has no ticks); outside that, positions are held untouched.
- **Selection** from the FYERS option chain (40 strikes each side) of the strategy's expiry, using each contract's last traded price, as §10.6. If the worker reaches the selection time more than 2 minutes late, the day is recorded `SELECTION_MISSED`: a later price is never used as the selection price. Paper trading paused or off at that time records `PAPER_INACTIVE`. The selection is alerted.
- **Entry** when a frozen contract's last traded price (`/data/quotes`) reaches the trigger, filled at the ask plus `entry_slippage_ticks`; a quote with no ask does not fill. Polling every 5 seconds can miss a spike that reverses within the interval. The stop is the stop multiplier times that fill. The position belongs to the cycle (`paper_positions.cycle_id`; no signal, setup or risk event) and to the cycle's day; it adds to the open risk, capital in use and `opened_trades` of the strategy's own account (v1.11; before, it had an allowance separate from the shared account).
- **Exits.** Stop on the bid as §13.1. Intraday: at the policy's square-off. Overnight: not at 15:20 and not by restart recovery; closed at `exit_next_day_at` in the next live session (`TIME_EXIT`), at the bid. A gap below the stop fills at the bid then. Manual close and the emergency stop apply as for every position.

## 14. Alerts and dashboard

### 14.1 Telegram alert payload

Each confirmed, risk-approved setup should include:

- Underlying and spot direction.
- Strategy name and rule version.
- Signal candle time (IST).
- Spot entry reference, stop/invalidation and target(s).
- Option contract or all spread legs, expiry, strike, CE/PE.
- Indicative premium/credit, quantity/lots, max loss, max profit, breakeven and estimated costs.
- Risk used and daily risk remaining.
- Cross-index context and any warning.
- Data timestamp and quote freshness.
- Explicit label `PAPER TRADE IDEA — NOT EXECUTED`.

Send follow-up alerts for paper entry, exit, stop, target, invalidation, data disconnect and daily risk lock. Deduplicate notifications and persist delivery status. Do not send an alert for a candidate that has not passed risk checks.

### 14.2 Dashboard pages

1. **Trading Control Center:** market status, NIFTY/BANKNIFTY spot, feed health, selected option quotes, active mode, risk state, trade count, daily P&L and remaining risk. (2026-12-22) Removed at the user's request: market status lives in the Live Chart watchlist and context panel, the paper engine controls (pause/resume, emergency stop) and risk state on Paper Trading, readiness on System Health. The dashboard opens on the Live Chart. Navigation order: Live Chart, Strategies, Backtest, Paper Trading, Signals, System Health, Settings, Audit Log.
2. **Live Chart:** 5-minute candles, PDH/PDL, CPR/pivots, virgin CPR, current-day high/low, signal markers and option setup details. (2026-12-22) TradingView-style workspace on TradingView Lightweight Charts (attribution kept): light theme (white background, user request 2026-12-22); NIFTY, BANKNIFTY, FINNIFTY and MIDCPNIFTY (the last two are chart and research data only, no strategies); timeframes 1m, 3m, 5m, 15m, 30m, 1h, 4h (09:15-13:15 and 13:15-15:30, as on NSE charts) and 1D, with intraday bars aligned to the 09:15 IST open and nothing after 15:30; the forming candle updated tick by tick from the FYERS feed (Redis channel `ticks`, server-sent events at `GET /api/v1/market/stream`); each load (page open, index, timeframe or date change) opens on the latest trading day in the data (the whole session for 1m-15m; about 5 sessions for 30m, 10 for 1h, 40 for 4h and 120 days for 1D); older history loaded on scroll; OHLC and change legend under the crosshair; indicators EMA 9/21, SMA 50, Bollinger 20/2, RSI 14 and MACD 12/26/9 (separate panes); horizontal and trend-line drawings stored in the browser per symbol and timeframe; level overlays as before; right panel with a watchlist (`GET /api/v1/market/quotes`; a price is live only in market hours with a tick in the last two minutes; a tick older than the newest stored 5m candle is ignored, so a feed outage shows the stored close; closes and previous closes use only candles inside 09:15-15:30), the day's context and data quality. 5m-1D bars are built from stored 5m candles (daily bars aggregated in the database); 1m/3m use 1m candles stored through the coverage-aware ingest for past days, while today's are read from FYERS and not stored, without the minute in progress. Index candles carry no volume, so there is no volume pane. TradingView's full drawing toolbar (Advanced Charts) needs a TradingView licence and is not included.
3. **Strategy Monitor:** all 15 strategies, enabled/ready status, latest evaluation, reason codes and configuration version. (2026-12-22) Implemented as the **Strategies** page (`/strategies`, user request): a card per strategy with a schematic of the pattern (illustrative, not market data), a one-line idea, direction, family (opening & gap, first-candle retest/breakout, CPR & gap levels, day high/low patterns), allowed sessions and an enable switch (same confirmed, audited `PUT /api/v1/settings/strategies` as Settings); filters by direction, family, enabled and text. A panel on the right always describes one strategy (the last one clicked, remembered in the browser; else the first shown) and shows the plain-language setup, entry, stop, shared exit, time window, cross-index mode, required levels, notes, the YAML parameters with their approval date, the latest finished backtest's per-strategy results (trades, win rate, net, profit factor, average win/loss, expectancy, average R; trades merged with other strategies are counted separately) and signal counts for the last 90 days. `GET /api/v1/strategies` returns these fields. The rule text is a display summary in `frontend/src/lib/strategyGuide.ts`; the rulebook and YAML files remain the contract.
4. **Signals & Alerts:** candidate/confirmed/rejected signals, Telegram status, filters and searchable history.
5. **Paper Trading** (named Paper Positions before 2026-12-22)**:** paper engine controls and risk state, open/closed positions, legs, fills, premium, stop/target, P&L, costs and exit reason.
6. **Backtest:** run configuration, progress, results, equity curve, drawdown, trade list, strategy comparison and downloadable CSV.
7. **Trade Journal:** every setup, decision, rejection, fill and state transition.
8. **Settings:** capital, risk, max trades, option selection, strategy parameters, data provider, Telegram connection and session controls.
9. **System Health:** FYERS auth/feed, Redis, DB, worker status, last tick/candle, missing data and error logs.

### 14.3 Dashboard safety

- Display mode prominently: `BACKTEST`, `LIVE PAPER`, `PAUSED`. (2026-12-22: the "PAPER MODE — NO REAL ORDERS ARE SENT" header banner was removed at the user's request; the sidebar paper-only note was removed too; the paper engine mode is shown on the Paper Trading page.)
- No real-order action in V1.
- Require confirmation for changing risk limits or strategy rules.
- Audit every configuration change with old/new value and timestamp.

### 14.4 Implementation (Phase 6)

- Alerts are stored in `alerts` once per dedupe key with their delivery status (`PENDING`, `SENT`, `FAILED` with up to 5 attempts, `SKIPPED` when Telegram is off or not configured) and shown on the Paper Positions page.
- Kinds: `SETUP_APPROVED` (the §14.1 payload, labelled `PAPER TRADE IDEA — NOT EXECUTED`), `PAPER_ENTRY`, `PAPER_EXIT` (stop, target, square-off, manual, emergency or recovery), `PAPER_TRAIL` (stop moved, v1.8; replaces `DAILY_RISK_LOCK`), `DATA_DISCONNECT` / `DATA_RECONNECTED` (feed state transitions in market hours) and `PAPER_PAUSED`. A rejected candidate never produces an alert.
- Telegram: plain-text `sendMessage` through the bot in `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` (`.env`, never stored in the database); delivery runs every 10 seconds. A test message can be sent from Settings.
- Deferred: the dashboard WebSocket (§15) is replaced by polling (5-15 s); invalidation alerts do not apply because entries are taken immediately on the signal; backtest CSV download is not built yet.

## 15. REST API outline

Use versioned `/api/v1` routes. Return Pydantic-validated responses and standard error envelopes.

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/v1/health` | Application and dependency health |
| GET | `/api/v1/market/overview` | NIFTY/BANKNIFTY prices and feed status |
| GET | `/api/v1/market/candles` | OHLCV candle history |
| GET | `/api/v1/market/context` | PDH/PDL, CPR, pivots, gaps, levels |
| GET | `/api/v1/strategies` | Strategy list/status |
| GET | `/api/v1/strategies/{id}` | Strategy details/config |
| PUT | `/api/v1/strategies/{id}/config` | Update approved parameters |
| GET | `/api/v1/signals` | Search/filter signal history |
| GET | `/api/v1/signals/{id}` | Signal detail and lifecycle |
| GET | `/api/v1/options/chain` | Option chain/eligible contracts |
| POST | `/api/v1/backtests` | Create backtest job |
| GET | `/api/v1/backtests` | List backtests |
| GET | `/api/v1/backtests/{id}` | Backtest summary |
| GET | `/api/v1/backtests/{id}/trades` | Backtest trade list |
| POST | `/api/v1/paper/start` | Start paper engine |
| POST | `/api/v1/paper/pause` | Pause paper engine |
| POST | `/api/v1/paper/resume` | Resume paper engine |
| GET | `/api/v1/paper/positions` | Open/closed paper positions |
| GET | `/api/v1/paper/journal` | Paper trade journal |
| GET | `/api/v1/risk/status` | Risk limits and lock state |
| PUT | `/api/v1/settings/risk` | Update risk configuration |
| GET | `/api/v1/integrations/fyers/status` | FYERS connection state |
| POST | `/api/v1/integrations/fyers/connect` | Start FYERS auth flow |
| GET | `/api/v1/integrations/telegram/status` | Telegram connection status |
| POST | `/api/v1/integrations/telegram/test` | Send test notification |

Use WebSocket `/api/v1/ws/dashboard` for pushed market, signal, risk and paper-position events. Authenticate the WebSocket and validate event schemas.

## 16. Database design (minimum entities)

Use UUID primary keys unless a natural provider identifier is required. Store all timestamps in UTC; store exchange trading date separately.

| Table | Key fields / purpose |
|---|---|
| `app_settings` | User configuration, capital, risk, session and option settings |
| `broker_sessions` | Encrypted token metadata, expiry, status; never store secrets in plaintext |
| `instruments` | Provider symbol, exchange, instrument type, strike, expiry, lot/tick size, validity dates |
| `market_ticks` | Optional raw/normalized tick archive, hypertable |
| `candles` | Instrument, timeframe, timestamp, OHLCV, source (provider), finality; hypertable; one row per provider (§16.1) |
| `market_context` | Trading date, underlying, PDH/PDL, CPR/pivots, gaps, context JSON/version |
| `strategy_definitions` | Strategy ID/name/version/enabled/status/source metadata |
| `strategy_configs` | Versioned JSON/YAML config and approval metadata |
| `strategy_evaluations` | Candle, strategy, status, reason codes, evaluation payload |
| `signals` | Direction, underlying, levels, lifecycle state, dedupe key |
| `option_setups` | Contract/legs, expiry, strike, premium, max loss/profit, margin estimate |
| `risk_events` | Risk checks, allowed/rejected decision, remaining budget and reason |
| `backtest_runs` | Config, data coverage, code/rule versions, metrics, status |
| `backtest_trades` | Historical simulated trades and cost/fill details |
| `paper_orders` | Simulated order intents and statuses; not broker orders |
| `paper_fills` | Simulated fill price, quantity, time, spread/slippage assumptions |
| `paper_positions` | Open/closed position state, legs, stop/target and P&L |
| `daily_risk_state` | Start capital, opened trades, realized/unrealized P&L, lock state |
| `alerts` | Message, channel, delivery status, dedupe key |
| `audit_log` | Configuration changes and important state transitions |
| `system_events` | Feed gaps, reconnects, errors and service health events |
| `data_coverage` | What history has been fetched, per provider, contract, timeframe and trading day (§16.1) |
| `data_reconciliations` | Canonical provider per contract-day and how sources were compared (§16.1) |

Add indexes for `(instrument_id, timeframe, timestamp)`, trading date, strategy ID, signal status, expiry/strike and dedupe keys. Use migrations; never rely on automatic production schema creation.

### 16.1 Historical data storage

Historical candles are fetched once, stored in PostgreSQL/TimescaleDB, and reused by every backtest and by the market-context calculations. Provider quotas (FYERS expired-data limits, Breeze daily quota) make re-downloading expensive, so the system must always know what it already holds.

**Candles per provider.** `candles` keeps one row per provider: the unique key is `(instrument_id, timeframe, ts, source)`. Candles from different providers are never overwritten by each other; the canonical series for a contract-day is chosen through `data_reconciliations`.

**`data_coverage`** — one row per `(provider, instrument_id, timeframe, trading_date)`, unique:

| Field | Purpose |
|---|---|
| `provider` | `FYERS`, `BREEZE`, `DHAN`, `NSE_BHAVCOPY`, … |
| `instrument_id` | Stable internal contract ID (§7.3), never a reusable provider token |
| `timeframe`, `trading_date` | What was requested |
| `status` | `COMPLETE`, `PARTIAL`, `EMPTY` (provider returned nothing), `NOT_AVAILABLE` (provider says no data), `FAILED` (error) |
| `candle_count`, `expected_candle_count` | Expected = full session for the timeframe (75 five-minute candles for 09:15–15:30), less any exchange-declared halt |
| `first_ts`, `last_ts` | Range actually returned |
| `fetched_at`, `request_ref` | When, and which job/request fetched it |
| `raw_archive_path` | Path of the archived raw response (below) |
| `content_hash` | Hash of the normalised candles, to detect silent provider revisions on re-fetch |
| `retry_after`, `error` | Back-off for `FAILED`/`EMPTY`; error text |

Rules:
1. A backfill job first reads `data_coverage` and requests only contract-days that are missing, `PARTIAL`, or `FAILED`/`EMPTY` past `retry_after`. `COMPLETE` and `NOT_AVAILABLE` rows are not re-requested unless the user forces a refresh.
2. `PARTIAL` days list the missing intervals in `system_events` with type `DATA_GAP`.
3. A coverage report (per underlying, expiry, provider and date range) is available from the API and is stored with every backtest run.
4. Coverage writes and candle writes for one contract-day happen in one transaction.

**`data_reconciliations`** — one row per `(instrument_id, timeframe, trading_date)`:

| Field | Purpose |
|---|---|
| `canonical_provider` | Provider whose candles the backtest uses for that contract-day |
| `method` | `SINGLE_SOURCE`, `PREFERRED_ORDER` (first `COMPLETE` provider in the configured order), `CROSS_CHECKED` (compared and within tolerance), `MERGED` (gaps filled from a second provider) |
| `compared_providers` | Providers compared |
| `max_close_diff_pct`, `mismatched_candles` | Result of the comparison on overlapping candles |
| `interval_sources` | Only for `MERGED`: which provider supplied each interval |
| `rule_version`, `decided_at`, `notes` | Reproducibility |

Rules:
1. Provider order defaults to FYERS, then Breeze, then Dhan (§7.3.1); configurable.
2. When two providers overlap, closes are compared; a difference above `data.reconciliation.max_close_diff_pct` on more than `max_mismatched_candles` candles marks the contract-day `CONFLICT` and the backtest excludes it unless the user overrides.
3. `MERGED` is allowed only when enabled in config and is reported on every trade that uses it.
4. Every `backtest_trades` row stores the reconciliation ID for each leg, so its data source can be traced.

**Raw archive.** Every provider response is stored compressed under `./data/raw/<provider>/<yyyy>/<mm>/<trading_date>/<instrument_id>_<timeframe>.json.gz` before normalisation. Candles can then be rebuilt after a normalisation bug fix without spending provider quota. Raw archives are kept indefinitely and excluded from Git.

**TimescaleDB policies** (defaults, configurable in `data:` §21):

| Table | Chunk interval | Compression | Retention |
|---|---|---|---|
| `candles` | 7 days | Compress chunks older than 14 days; segment by `instrument_id, timeframe, source`, order by `ts` | Keep indefinitely (backtests need full history) |
| `market_ticks` (optional) | 1 day | Compress after 2 days | Drop after 30 days |
| `strategy_evaluations` | 7 days | Compress after 30 days | Keep 365 days |
| `system_events` | 7 days | Compress after 30 days | Keep 180 days |

Size guide (approximate, for planning only): tracking 2 underlyings × 2 expiries × 42 contracts (ATM ±10 strikes, CE and PE) × 75 candles × 250 trading days is about 3.2 million candle rows a year per provider, well under 1 GB before compression. Ticks are the only table that grows fast, hence the short retention.

**Tests:** backfill skips `COMPLETE` days; `PARTIAL` days are re-requested only for missing intervals; a changed `content_hash` on re-fetch raises a `system_events` warning; reconciliation picks the canonical provider deterministically; `CONFLICT` days are excluded from backtests; retention jobs never touch `candles`.

## 17. Security and operational requirements

- Use environment variables or a secrets manager for FYERS credentials, Telegram token and database credentials.
- Encrypt sensitive tokens at rest; restrict database and log access.
- Use secure, HTTP-only cookies or a properly implemented token-based auth flow for the dashboard.
- Add CSRF protection where cookie auth is used, rate limiting and strict CORS allowlists.
- Validate all inputs; never execute user-supplied code or YAML tags.
- Restrict admin/settings endpoints to the authenticated owner.
- Keep an append-only audit trail for risk/configuration changes.
- Back up PostgreSQL daily and test restoration.
- Add health/readiness endpoints and graceful worker shutdown.
- Use NTP/time synchronization; alert on clock drift.
- Handle market holidays, special sessions and exchange circular changes through a maintained calendar/configuration source.
- Do not treat an API success response as proof of market data completeness; monitor timestamps and gaps.

## 18. Testing and acceptance criteria

### 18.1 Unit tests

- Pivot/CPR formulas and virgin CPR logic.
- PDH/PDL and gap calculations.
- Candle construction/finalization and timezone boundaries.
- All 15 strategy rules with positive, negative and boundary fixtures.
- Option contract selection and expiry selection.
- Long option and defined-risk spread payoff calculations.
- Lot rounding, tick rounding and charges.
- Per-trade risk, daily risk, max trade count and lockout state machine.
- Stop-based long-option sizing: risk to stop, slippage/gap buffer, capital-deployed limit, and rejection when no valid stop exists.
- Stop-overrun accounting: a gapped stop counts its full realised loss toward the daily limit.
- Signal deduplication and re-entry logic.

### 18.2 Integration tests

- FYERS adapter mocked responses, auth expiry and reconnect.
- Historical backfill and WebSocket-to-candle pipeline, including coverage-aware resume (no re-download of `COMPLETE` contract-days) and provider reconciliation (§16.1).
- DB persistence and Redis event flow.
- Strategy → option setup → risk gate → paper trade lifecycle.
- Telegram delivery/retry/deduplication.
- API auth and dashboard WebSocket authorization.

### 18.3 Deterministic replay tests

Given the same market-data fixture, instrument master, rule version and settings, the engine must produce the same ordered signals, risk decisions and paper trades. Persist data/config/code versions for reproducibility.

### 18.4 V1 acceptance checklist

- [ ] FYERS authentication and live market data work with secrets protected.
- [ ] NIFTY and BANKNIFTY 5-minute spot candles are built and finalized correctly.
- [ ] Instrument master is refreshed and archived; actual expiries/lot sizes/tick sizes are used.
- [ ] Historical option-data feasibility is proven for the supported date range.
- [ ] Downloaded history is recorded in `data_coverage`; every backtest trade traces to a `data_reconciliations` row (§16.1).
- [ ] All 15 strategies have complete rulebook entries and user-approved operational definitions before being enabled.
- [ ] Backtest and live paper mode use the same strategy engine.
- [ ] Historical options P&L uses actual contract-specific historical data.
- [ ] Costs, bid/ask spread, slippage and conservative intrabar fill assumptions are included.
- [ ] Maximum 2 opened trades/day is enforced across both underlyings.
- [ ] Every trade is one lot and must fit in available capital; at most 2 trades per day (v1.8: no rupee loss caps).
- [ ] Premium outlay is checked against available capital separately from risk.
- [ ] Stop overruns are recorded and reported in backtests and paper results.
- [ ] Risk budget is shared across open positions and realized losses.
- [ ] Naked short options are disabled; selling is via defined-risk spreads only.
- [ ] Paper trades use live option quotes and never send broker orders.
- [ ] Telegram and dashboard alerts are deduplicated and auditable.
- [ ] Daily square-off and risk lockout work across restart/reconnect.
- [ ] Dashboard clearly shows PAPER mode and data/broker health.
- [ ] No live order placement code path is available in V1.

## 19. Delivery phases and implementation order

### Phase 0 — Data and rules feasibility (must happen first)

1. Verify FYERS account/API access and market-data permissions.
2. Run historical-data feasibility tests for spot and expired options.
3. Archive sample symbol masters and validate current expiry/lot metadata.
4. Inspect all relevant PDF pages and produce `docs/STRATEGY_RULEBOOK.md` for all 15 patterns.
5. List every ambiguous rule and obtain user approval for its operational parameterization.

**Exit gate:** No strategy coding until the strategy rulebook and data feasibility report exist. Do not claim options backtesting is supported until actual expired contract data has been retrieved and validated.

### Phase 1 — Foundation

- Repository, Docker Compose, PostgreSQL/TimescaleDB, Redis, FastAPI, React shell.
- Authentication for app owner, configuration and audit log.
- FYERS adapter, token/session status, symbol master archive.
- Health checks and structured logs.

### Phase 2 — Market data and context

- WebSocket ingestion and reconnect handling.
- Historical candle backfill.
- Canonical 5-minute candle builder.
- PDH/PDL, CPR, pivots, gaps, virgin CPR and cross-index context.
- Chart UI and data-quality indicators.

### Phase 3 — Strategy engine

- Strategy base contract and rulebook loader.
- Implement each strategy behind feature flags.
- Unit/fixture tests per strategy.
- Signal lifecycle, deduplication and rejection reasons.

### Phase 4 — Options and risk

- Contract/expiry/strike discovery.
- Long option and defined-risk spread payoff engine.
- Liquidity/quote freshness checks.
- Shared risk engine with 2 trades/day, one lot per trade (v1.8; was ₹500/trade, ₹1,000/day).

### Phase 5 — Backtesting

- Event-driven replay.
- Contract-specific option price replay.
- Costs, slippage and fill model.
- Metrics, trade list, charts and reproducible reports.

### Phase 6 — Live paper trading and alerts

- Live signal processing.
- Simulated option fills/positions.
- Telegram and dashboard notifications.
- Pause/resume, daily lockout, square-off and restart recovery.

### Phase 7 — Local hardening and deployment

- Full regression and deterministic replay tests.
- Security review and secrets validation.
- Local monitoring, backup/restore and runbooks.
- Run the complete V1 stack on the user's Windows machine using Docker Desktop and Docker Compose.
- Validate that the platform survives container restarts and recovers paper positions and risk locks from persistent storage.
- Observe in paper mode before considering any future remote deployment or live-execution project.

## 20. V1 deployment topology — Docker Desktop (local only)

**V1 must run locally on the user's Windows computer using Docker Desktop. Do not deploy V1 to a VPS, AWS, Azure, GCP, or any public cloud.** The repository must include a working `docker-compose.yml`, `.env.example`, Dockerfiles, health checks, named volumes and a one-command startup path.

Recommended local services:

- `frontend`: React production build served by Nginx; publish only the dashboard port to localhost.
- `backend-api`: FastAPI/Uvicorn; publish the API port to localhost.
- `worker`: Celery worker for data processing, backtests, reports and notifications.
- `scheduler`: one scheduler process for market-session jobs and contract-master refreshes; ensure only one active scheduler instance.
- `postgres`: PostgreSQL with TimescaleDB extension; persistent named volume.
- `redis`: internal event bus/cache; no host port publication required unless needed for local debugging.
- `prometheus` and `grafana`: optional Compose profile, disabled by default to reduce local resource usage.

### 20.1 Local host and networking rules

- Support Docker Desktop on Windows 10/11 with the WSL2 backend. Document Docker Desktop installation, WSL2 prerequisites and resource allocation.
- Use Docker Compose service DNS names inside containers (for example, `postgres`, `redis`, `backend-api`); never use `localhost` for container-to-container connections.
- Bind published application ports to `127.0.0.1` by default, not `0.0.0.0`, so the dashboard/API are not exposed to the LAN unintentionally.
- The browser accesses the dashboard through `http://localhost:<frontend-port>`; the frontend calls the API through a same-origin reverse-proxy path such as `/api` to avoid hardcoded container addresses.
- Configure the FYERS OAuth redirect/callback URI for local development using the exact localhost callback URL registered in the FYERS developer app. If FYERS does not accept the chosen localhost callback form, document the supported secure local callback flow; do not work around it by exposing secrets.
- Telegram outbound requests and FYERS API/WebSocket connections require internet access. The application and database remain local; market data is received from FYERS over the internet.
- Do not require a public domain, public IP, inbound firewall opening or HTTPS reverse proxy for localhost-only V1. Document that any later remote access requires a separate security design.

### 20.2 Persistence, restart and backup

- Use named Docker volumes for PostgreSQL data. Do not store database files only inside an ephemeral container filesystem.
- Persist application-generated reports, downloaded instrument masters and permitted historical datasets under a clearly documented host-mounted `./data` directory or named volume.
- Persist paper-trade positions, daily trade count, realized/unrealized P&L, risk lock state, signal deduplication keys and strategy configuration in PostgreSQL, not only in process memory or Redis.
- On restart, reconcile open paper positions using the latest valid market data. If the last quote is stale or missing, mark valuation as stale and block new entries until data is healthy; never fabricate a fill or silently close a position.
- Provide `scripts/backup.ps1` and `scripts/restore.ps1` (or equivalent documented commands) for local PostgreSQL backups and restoration. Backups should be written outside the database container and must not include `.env` secrets.
- Provide safe commands for `docker compose up -d --build`, `docker compose down`, viewing logs, running migrations, creating a backup and restoring a backup. Warn that `docker compose down -v` deletes persistent volumes and must not be used for normal shutdown.

### 20.3 Windows host operational requirements

- The host must remain powered on, connected to the internet and not enter sleep/hibernation during market monitoring. Document Windows power settings needed during paper-trading sessions.
- Docker Desktop must be running before the market session. Provide a health/status page that clearly reports container, database, Redis, FYERS authentication, WebSocket and last-tick status.
- The application must use `Asia/Kolkata` for market-session logic regardless of the Windows host timezone. Store timestamps in UTC.
- Handle Windows restarts, Docker Desktop restarts, network interruptions, FYERS token expiry and WebSocket reconnects safely. After a disconnect, block new entries until market data has recovered and the system has reconciled state.
- Provide a local-only first-run setup guide and avoid assuming the user has Python, Node.js or PostgreSQL installed on Windows; those runtime dependencies should run inside containers. Docker Desktop is the required host dependency.

### 20.4 Resource guidance

Target a practical local development setup with at least 4 CPU cores and 8 GB RAM available to Docker Desktop; 16 GB system RAM is recommended when running the frontend, backend, worker, database and optional observability services together. Keep Prometheus/Grafana optional. Provide health checks and sensible resource usage; do not run unnecessary microservices.

### 20.5 Local security

- Keep `.env` out of Git and provide `.env.example` with placeholder values only.
- Never expose FYERS app secret, access token, Telegram bot token or database password to frontend code or browser storage.
- Bind app ports to loopback by default. Keep PostgreSQL and Redis internal to the Compose network.
- Do not enable remote dashboard access, public tunnels or port forwarding in V1.
- Document that local deployment does not eliminate the need to protect the Windows account, Docker Desktop and backup files.

## 21. Configuration example

```yaml
app:
  timezone: Asia/Kolkata
  mode: PAPER
  live_order_execution_enabled: false

# v1.11: no global capital section, and no editable risk limits: capital, trades per day and the gap buffer are
# each strategy's own (strategies.accounts below). The risk section keeps the fixed rules.
risk:
  include_unrealized_pnl: true
  include_estimated_charges: true
  allow_scale_in: false
  block_naked_option_selling: true
  long_option_risk_model: STOP_BASED        # risk = loss at option stop + costs + buffer
  require_option_stop: true
  credit_spread_risk_model: WIDTH_BASED     # fixed in V1, see §22 item 9
  check_capital_deployed: true

market:
  underlyings:
    - NIFTY
    - BANKNIFTY
  signal_timeframe: 5m
  exchange_timezone: Asia/Kolkata
  square_off_time: "15:20"

options:
  modes:
    - BUY_OPTIONS
    - DEFINED_RISK_SELLING
  default_strike_selection: ATM
  expiry_selection: NEAREST_VALID_LISTED
  require_live_bid_ask: true
  max_quote_age_seconds: 5

data:
  history_provider_order: [FYERS, BREEZE, DHAN]   # §7.3.1, §16.1
  raw_archive_dir: ./data/raw
  reconciliation:
    max_close_diff_pct: 0.50
    max_mismatched_candles: 3
    allow_merged_contract_days: false
  timescale:
    candles: {chunk: 7d, compress_after: 14d, retain: forever}
    market_ticks: {enabled: false, chunk: 1d, compress_after: 2d, retain: 30d}
    strategy_evaluations: {chunk: 7d, compress_after: 30d, retain: 365d}
    system_events: {chunk: 7d, compress_after: 30d, retain: 180d}

alerts:
  telegram_enabled: true
  dashboard_enabled: true

execution:
  paper_trading_enabled: true
  live_orders_enabled: false

strategies:                                  # v1.11: each strategy's own paper account (§11.5)
  enabled: [S01, C002v2]
  accounts:
    S01:    {capital_inr: 100000, max_trades_per_day: 2, gap_buffer_pct_of_stop: 20}
    C002v2: {capital_inr: 200000, max_trades_per_day: 2, gap_buffer_pct_of_stop: 20}
```

This is an initial config shape. Validate and refine it with Pydantic; do not assume the example alone defines all runtime settings.

## 22. Known risks, limitations and decisions to resolve

1. **Historical options data entitlement:** Verify actual FYERS plan and expired F&O intraday access. This is a critical feasibility dependency for realistic option backtests. FYERS Standard (10 expired intraday requests/day) is insufficient; Prime is required, with ICICI Breeze as the secondary source (§7.3.1). **Verified 2026-12-20 on the user's FYERS Prime account:** a read-only probe requested the ATM CE and PE for the last 7 trading days of every NIFTY and BANKNIFTY monthly expiry from January 2022 to November 2026 (363 calls, no rate-limit errors). Every contract returned 5-minute candles with open interest. Full 09:15-15:30 sessions: NIFTY 96%, BANKNIFTY 89% of contract-days (BANKNIFTY's 2024 Wednesday expiries were probed one day late, which accounts for some of its shortfall); most shortfalls are partial days (5-minute bars with no trades in a strike), and whole missing days are rare (for example 2022-10-24 Muhurat trading and 2023-09-28). Sampled NIFTY weeklies from 2023-2025 were complete. Coverage before 2022 is untested. Backtests must still read `data_coverage` and skip or flag incomplete contract-days.
2. **Strategy interpretation:** The book includes chart-reading concepts that are not always expressed as numeric rules. They require formalization and approval.
3. **Options execution realism:** OHLC-only option data cannot reproduce queue position or exact bid/ask fills. Reports must state fill assumptions and uncertainty.
4. **Option selling risk:** V1 uses defined-risk spreads only to make maximum loss calculable. Naked short selling is out of scope.
5. **Cross-index correlation:** NIFTY and BANKNIFTY may diverge. Cross-index filters must be strategy-specific and configurable, not treated as a universal veto.
6. **Exchange contract changes:** Expiry day, lot size, strike interval and symbol naming may change. Always discover from current contract metadata and exchange notices.
7. **Operational outages:** WebSocket disconnects, stale quotes, token expiry, internet loss and Windows host sleep/restart can invalidate setups. The safe response is to pause new entries and flag the system.
8. **Stop-based risk and gaps (v1.2):** Long-option risk is the planned loss at the stop. Gaps and fast markets can fill stops worse than planned, so realised losses may exceed ₹500. Mitigations: a non-zero slippage/gap buffer, bid-side stop simulation, overrun tracking, and full realised loss counted toward the daily limit.
9. **Decided — credit-spread risk model** (the ₹500 cap mentioned here was removed in v1.8; spreads are one lot if capital allows)**:** V1 sizes credit spreads by width-based maximum loss only; a stop-based model for spreads is not permitted. At ₹500 per trade, most one-lot spreads will exceed the cap and be rejected, so defined-risk selling is expected to produce few trades. The risk engine must record these as `SPREAD_MAX_LOSS_OVER_CAP` rejections so the effect is visible in backtests and the journal.
10. **Regulatory/broker conditions:** Before any future live execution phase, review current SEBI/exchange algo-trading requirements, broker API terms, static-IP requirements (if applicable), order tagging and approval processes. Do not infer that a paper-trading implementation is automatically approved for live automation.

11. **Measured effect of the ₹500 cap (2026-12-20; superseded by v1.8, which removes the cap).** Priced on the live chain (Friday 18 Dec close; NIFTY lot 65, BANKNIFTY lot 30) with the §10.4 model, one ATM lot costs roughly: NIFTY ₹240–620 for a 0.1% spot stop, ₹1,100–1,500 for 0.2%, ₹2,000–2,400 for 0.3%; BANKNIFTY ₹660–810 for 0.05% and ₹1,250–1,350 for 0.1%. Credit spreads one strike wide cost about ₹1,750–2,050 per lot at maximum loss. The 30 confirmed signals of the Phase 3 replay had spot stops from 0.03% to 0.51% (median about 0.15%). So at ₹1,00,000 capital only NIFTY signals with stops of about 0.1% or less fit one lot; BANKNIFTY and spreads are rejected (`RISK_OVER_TRADE_CAP`, `SPREAD_MAX_LOSS_OVER_CAP`). This is the approved rule working as written; changing it is a user decision (capital, cap percentage, or strike policy).

12. **First backtests (2026-12-20, 23 Jul – 18 Dec 2026, both indices, all 15 strategies, Settings defaults otherwise).** Spot history held covers 102 trading days. At ₹1,00,000 capital: 29 confirmed signals, **0 trades**; every signal was rejected (`BELOW_ONE_LOT`/`RISK_OVER_TRADE_CAP` for long options, `SPREAD_MAX_LOSS_OVER_CAP` for spreads), confirming item 11. With capital set to ₹10,00,000 (caps ₹5,000/₹10,000): 24 trades, win rate 42%, net −₹8,075 after ₹3,499 charges and ₹8,441 assumed spread, profit factor 0.79, maximum drawdown ₹20,091. Spot signal study over the same days: 28 trades, win rate 39%, expectancy −1.3 index points, profit factor 0.98. Five months is too short to judge the strategies, and backtests before January 2026 need older lot sizes in the reference table and a longer spot backfill.

13. **Backtests under v1.8 (2026-12-20, same days, ₹1,00,000 capital, one lot, fixed 2R reference, pivot trailing stop, no target exit).** 110 confirmed signals (29 under v1.7; the extra ones were `INSUFFICIENT_ROOM` rejections before). Options: 88 trades, win rate 32%, net +₹15,729 after ₹7,342 charges and ₹11,914 assumed spread, profit factor 1.14, average 0.15R, maximum drawdown ₹32,917 (a third of capital). Rejected: 13 setup invalid, 13 low open interest, 10 premium out of range, 9 trade limit (counts overlap). The chronological split is uneven: train +₹3,285 (PF 1.05), validation +₹13,815 (PF 1.36), test −₹1,371 (PF 0.76, 7 trades). Spot signal study: 97 trades, win rate 39%, expectancy +16.3 index points, profit factor 1.31. Without a loss cap, one BANKNIFTY or wide-stop NIFTY lot can lose several thousand rupees; the sample is still too short to judge.

## 23. Official references

Use these official references during implementation and verify that the pages have not changed:

- FYERS API v3 getting started: https://fyers.in/api-docs/v3/getting-started/
- FYERS API documentation: https://fyers.in/api-docs/
- FYERS API standards/auth conventions: https://fyers.in/api-docs/v3/api/api-standards/
- FYERS historical data API: https://fyers.in/api-docs/v3/api/market-data/historical-data/
- FYERS quotes API: https://fyers.in/api-docs/v3/api/market-data/quotes/
- FYERS WebSocket overview: https://fyers.in/api-docs/v3/api/websockets/
- FYERS Data Socket connect/subscribe: https://fyers.in/api-docs/v3/api/websockets/data-socket/overview/data-socket-connect-and-subscribe/
- FYERS Data Socket symbol updates: https://fyers.in/api-docs/v3/api/websockets/data-socket/data-socket-symbol-update/
- FYERS API plans/rate limits: https://fyers.in/notice-board/changes-to-fyers-api-rate-limits-and-usage

The uploaded strategy PDF is the source for the 15 named strategies and 5-minute spot-chart requirement. The implementation agent must use the exact uploaded PDF available in the project context to complete the rulebook; this specification intentionally does not invent conditions where the book's chart examples or discretionary descriptions need further interpretation.

---

## Final implementation directive

Start with **Phase 0**. Deliver (1) FYERS data-feasibility report, (2) complete `STRATEGY_RULEBOOK.md` with source page references and unresolved questions, and (3) a runnable local Windows/Docker Desktop project skeleton with tests and Docker Compose. Only after those deliverables are reviewed should the agent proceed to strategy implementation. Keep V1 permanently in paper-only mode unless a separately reviewed and explicitly approved future specification replaces this restriction.

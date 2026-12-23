// Same-origin API client. The session lives in an HTTP-only cookie; unsafe methods send the CSRF token.

export class ApiError extends Error {
  constructor(public status: number, message: string, public details?: unknown) {
    super(message);
  }
}

function csrfToken(): string {
  const match = document.cookie.match(/(?:^|; )qe_csrf=([^;]*)/);
  return match ? decodeURIComponent(match[1]) : "";
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = {};
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken();
  const res = await fetch(`/api/v1${path}`, {
    method,
    headers,
    credentials: "same-origin",
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  });
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = data?.error ?? {};
    throw new ApiError(res.status, err.message ?? res.statusText, err.details);
  }
  return data as T;
}

export interface Me { username: string; csrf_token: string }

export interface SettingsOut {
  version: number;
  config: Record<string, Record<string, unknown>>;
}

export interface FyersStatus { configured: boolean; authenticated: boolean; expires_at: string | null; redirect_uri: string }

export interface SystemHealth {
  mode: string;
  checked_at: string;
  dependencies: Record<string, string>;
  worker: { status: string; last_heartbeat: string | null };
  fyers: FyersStatus;
  symbol_master: { status: string; last_snapshot: string | null };
  market_feed: { status: string; last_tick: string | null; last_candle: string | null };
  recent_issues: { ts: string; type: string; severity: string; message: string }[];
}

export interface AuditEntry { ts: string; actor: string; action: string; entity: string; details: Record<string, unknown> | null }

export interface StrategyInfo {
  strategy_id: string;
  name: string;
  version: string;
  status: string;
  direction: string;
  source_pages: string;
  cross_index: string;
  allowed_sessions: string[];
  enabled: boolean;  // on for paper trading
  backtest_enabled?: boolean;  // on for backtest (shown on the Backtest page)
  emits_signals: boolean;
  required_levels: string[];
  params: Record<string, unknown>;
  approved_at: string;
  signals: { confirmed: number; rejected: number; research: number; last_date: string | null };
  backtest: BacktestStats | null;
  backtest_merged_trades: number;
  custom?: {
    base_id: string; version: number; description: string; summary: string[]; stop: string; option_trade: string; window: { start: string; end: string } | null;
    max_signals_per_day: number | null; definition: StrategyDefinition | PremiumDefinition | OptionLegsDefinition;
    kind?: StrategyKind; policy?: string | null;
  };
  runnable?: boolean;
}

// ---- strategy builder
export type Operand =
  | { type: "candle"; field: "open" | "high" | "low" | "close"; ago: number }
  | { type: "level"; name: string }
  | { type: "indicator"; name: "ema" | "sma" | "rsi"; period: number }
  | { type: "metric"; name: string }
  | { type: "number"; value: string };

export type Condition =
  | { kind: "compare"; left: Operand; op: string; right: Operand; tolerance_pct?: string }
  | { kind: "pattern"; pattern: string; ago: number };

export interface StrategyDefinition {
  kind?: "signal";
  direction: "LONG" | "SHORT";
  conditions: Condition[];
  window: { start: string; end: string };
  max_signals_per_day: number;
  stop: { type: "candle" | "level" | "percent" | "points"; level?: string | null; value?: string | null };
  cross_index: "OFF" | "BLOCK_ON_OPPOSING_MAJOR_LEVEL" | "CONFIRM" | "NEUTRAL_ALLOWED";
  options?: OptionPlan | null;
}

export type OptionMode = "BUY_OPTIONS" | "DEFINED_RISK_SELLING";
export interface OptionPlan {
  modes: OptionMode[];
  strike_selection: "ATM" | "ITM1" | "OTM1";
  spread_short_strike: "ATM" | "OTM1";
  spread_width_strikes: number;
  min_days_to_expiry: number;
}

export interface TradePolicy {
  holding: "INTRADAY" | "OVERNIGHT";
  square_off: string | null;
  exit_next_day_at: string;
  sizing: "FIXED_LOTS" | "RISK_BUDGET";
  lots: number;
  risk_budget_inr: number | null;
}

/** Option premium breakout (BTST): settings of its own, no index conditions. */
export interface PremiumDefinition {
  kind: "premium_breakout";
  underlying: "NIFTY" | "BANKNIFTY" | "FINNIFTY" | "MIDCPNIFTY";
  sides: ("CE" | "PE")[];
  selection_time: string;
  premium_min: string; premium_max: string; premium_target: string;
  skip_expiry_day: boolean;
  min_days_to_expiry: number;
  entry_multiplier: string;
  entry_validity: "SESSION" | "UNTIL_EXIT";
  entry_until: string;
  stop_multiplier: string;
  max_stops_per_day: number;
  stop_scope: "STRATEGY" | "PER_SIDE";
  policy: TradePolicy;
}

/** Multi-leg option strategy (spec §10.7): every setting is the strategy's own. */
export type LegsIndex = "NIFTY" | "BANKNIFTY" | "FINNIFTY" | "MIDCPNIFTY";
export interface StrikeCriteria {
  mode: "STRIKE_TYPE" | "PREMIUM_RANGE" | "PREMIUM_GTE" | "PREMIUM_LTE";
  strike_type?: string | null;  // ATM, ITM1..ITM10, OTM1..OTM10
  premium_low?: string | null; premium_high?: string | null; premium?: string | null;
}
export interface LegExit { unit: "POINTS" | "PCT"; value: string }
export interface Momentum { move: "POINTS_UP" | "POINTS_DOWN" | "PCT_UP" | "PCT_DOWN"; value: string }
export interface OptionLeg {
  lots: number;
  position: "BUY" | "SELL";
  option_type: "CE" | "PE";
  expiry: "WEEKLY" | "NEXT_WEEKLY" | "MONTHLY" | "NEXT_MONTHLY";
  strike: StrikeCriteria;
  target: LegExit | null; stop_loss: LegExit | null; momentum: Momentum | null;
}
export interface OverallExit { mode: "MAX_AMOUNT" | "PREMIUM_PCT"; value: string }
export interface OptionLegsDefinition {
  kind: "option_legs";
  underlying: LegsIndex;
  strategy_type: "INTRADAY" | "BTST" | "STBT";
  entry_time: string; exit_time: string;
  legs: OptionLeg[];
  overall_stop_loss: OverallExit | null; overall_target: OverallExit | null; overall_momentum: Momentum | null;
  /** After a leg's stop loss, legs still waiting to enter are cancelled for the day. */
  stop_cancels_waiting?: boolean;
}

export type StrategyKind = "signal" | "premium_breakout" | "option_legs";

export interface CustomStrategyOut {
  id: string; base_id: string; name: string; description: string; direction: string; version: number;
  definition: StrategyDefinition | PremiumDefinition | OptionLegsDefinition; summary: string[]; stop: string; option_trade: string;
  kind?: StrategyKind; policy?: string | null;
}

export interface PremiumSide {
  state: "WAITING" | "OPEN" | "DONE"; reason: string | null; candidates?: number; eligible?: number;
  contract_key?: string; symbol?: string; strike?: string; premium?: string; trigger?: string; bid?: string | null;
  ask?: string | null; position_id?: string | null; entered_at?: string; fill?: string; stop?: string; net_pnl?: string;
  // multi-leg cycles (kind option_legs): one entry per leg, L1, L2, ..., plus OVERALL
  n?: number; position?: "BUY" | "SELL"; option_type?: "CE" | "PE"; lots?: number; expiry?: string; target?: string | null;
}
export interface LegsOverall { spot?: string | null; trades?: number; premium?: string; trigger?: string; exit?: string | null; exit_pnl?: string }
export interface PremiumCycleOut {
  id: string; kind?: "premium_breakout" | "option_legs"; strategy_id: string; strategy_version: number; trading_date: string; underlying: string;
  expiry: string | null; status: "ACTIVE" | "DONE" | "NO_TRADE"; sides: Record<string, PremiumSide>;
  reasons: string[]; selected_at: string | null; updated_at: string | null;
}

export interface Choice { value: string; label: string }
export interface BuilderCatalog {
  levels: Choice[]; metrics: Choice[]; patterns: Choice[]; ops: Choice[]; indicators: Choice[];
  candle_fields: string[]; max_conditions: number;
}

export interface PreviewOut {
  candles: number; notes: string[];
  signals: { status: string; candle_ts: string; candle_number: number; direction: string | null; entry: string | null;
    stop: string | null; stop_basis: string | null; targets: SignalTarget[]; reason_codes: string[]; explanation: string }[];
}

export interface BacktestStats {
  trades: number; net_pnl: string | null; win_rate_pct: string | null; avg_win: string | null; avg_loss: string | null;
  expectancy: string | null; avg_r: string | null; profit_factor: string | null;
}

export interface StrategyCatalogue {
  rulebook_version: string;
  signal_stats_days: number;
  latest_backtest: { id: string; start_date: string; end_date: string; underlyings: string[] | null; units: string | null } | null;
  strategies: StrategyInfo[];
}

export interface SignalTarget { name: string; price: string; r_multiple: string }

export interface SignalRow {
  id: string;
  dedupe_key: string;
  trading_date: string;
  underlying: string;
  strategy_id: string;
  strategy_ids: string[];
  status: string;
  direction: string | null;
  candle_ts: string;
  candle_number: number;
  entry: string | null;
  stop: string | null;
  targets: SignalTarget[] | null;
  reason_codes: string[];
  flags: string[];
  explanation: string;
  mode: string;
  research: boolean;
  rule_versions: Record<string, string>;
  risk?: "ALLOWED" | "REJECTED" | null;
  selected_structure?: string | null;
}

/** One strategy's own paper account and limits (spec v1.11); also given per strategy for a backtest. */
export interface StrategyAccount { capital_inr: number; max_trades_per_day: number; gap_buffer_pct_of_stop: number }
export const DEFAULT_ACCOUNT: StrategyAccount = { capital_inr: 100_000, max_trades_per_day: 2, gap_buffer_pct_of_stop: 20 };
/** Book strategies keep the spec's ceiling of 2 trades a day; your own strategies may take up to 10. */
export const maxTradesFor = (sid: string) => (/^S\d{2}$/.test(sid) ? 2 : 10);
export const accountsOf = (s: SettingsOut | null): Record<string, StrategyAccount> =>
  ((s?.config.strategies as { accounts?: Record<string, StrategyAccount> } | undefined)?.accounts) ?? {};

export interface RiskAccount {
  strategy_id: string; enabled: boolean; state: string; capital_inr: number; gap_buffer_pct_of_stop: number;
  start_capital: string; max_trades: number; opened_trades: number; daily_net_pnl: string; open_risk: string;
  capital_in_use: string; locks: string[];
}

export interface RiskStatus {
  trading_date: string;
  state: string;
  data_guard_reasons: string[];
  lots_per_trade: number;
  manual_pause: boolean;
  accounts: RiskAccount[];
  total: { start_capital: string; daily_net_pnl: string; open_risk: string; capital_in_use: string; opened_trades: number };
  health: { feed_ok: boolean; broker_ok: boolean; master_ok: boolean; market_open: boolean };
}

export interface SetupLeg { side: string; fill: string; symbol: string; strike: string; option_type: string; bid: string | null; ask: string | null }

export interface OptionSetupOut {
  id: string;
  structure: string;
  mode: string;
  valid: boolean;
  selected: boolean;
  reasons: string[];
  expiry: string | null;
  spot: string | null;
  lot_size: number;
  entry_premium: string | null;
  stop_premium: string | null;
  target_premium: string | null;
  breakeven: string | null;
  legs: SetupLeg[];
  pricing: Record<string, unknown>;
  per_lot?: { risk: string; capital: string; premium_at_risk: string | null; charges: Record<string, string | boolean> };
  chain_error?: string;
}

export interface RiskEventOut {
  ts: string;
  option_setup_id: string | null;
  allowed: boolean;
  lots: number;
  risk_inr: string | null;
  reasons: string[];
  state: string;
  one_lot_risk: string | null;
  structure: string;
}

export interface SignalDetail { signal: SignalRow; option_setups: OptionSetupOut[]; risk_events: RiskEventOut[] }

export interface BacktestSummary {
  id: string; created_at: string | null; status: string; mode: string; start_date: string; end_date: string;
  underlyings: string[] | null; capital_inr: string | null; trades: number | null; net_pnl: string | null;
  error: string | null; finished_at: string | null; strategies?: string[] | null;
  return_pct?: string | null; win_rate_pct?: string | null; profit_factor?: string | null; max_drawdown?: string | null;
  data: { data_from: string | null; data_to: string | null; days_with_data: number; weekdays_requested: number;
          weekdays_without_data: number; partial: boolean } | null;
}

export interface BacktestGroupStats {
  trades: number; wins?: number; losses?: number; gross_profit?: string; gross_loss?: string; net_pnl: string; win_rate_pct: string | null; avg_win: string | null; avg_loss: string | null;
  expectancy: string | null; avg_r: string | null; profit_factor: string | null; from?: string; to?: string;
}

/** A multi-leg strategy's backtest report (spec §10.7). */
export interface LegsReport {
  cycles: number; cycles_traded: number; legs_entered: number; not_entered: Record<string, number>;
  by_leg: Record<string, BacktestGroupStats>; by_exit_reason: Record<string, BacktestGroupStats>;
  by_year: Record<string, BacktestGroupStats>;
  cycle_pnl: { cycles: number; net_pnl: string; win_rate_pct: string | null; best: string | null; worst: string | null };
  held_overnight: number; flags: Record<string, number>; losses_beyond_stop: number;
}

/** A premium-breakout strategy's backtest report (spec §12.6). */
export interface PremiumReport {
  cycles: number; side_days: number; entries: number; not_entered: Record<string, number>;
  by_side: Record<string, BacktestGroupStats>; by_year: Record<string, BacktestGroupStats>;
  by_days_to_expiry: Record<string, BacktestGroupStats>; by_overnight_index_gap: Record<string, BacktestGroupStats>;
  by_exit_reason: Record<string, BacktestGroupStats>; held_overnight: number; entry_gaps: number;
  entries_next_session: number; stop_gaps: number; ambiguous_bars: number; exits_on_last_price: number;
  losses_beyond_stop: number;
}

/** One strategy's saved backtest inputs (spec §12.1, v1.15). `account` null = its paper account. */
export interface BacktestConfig {
  start_date: string | null; end_date: string | null; underlyings: string[];
  mode: "OPTIONS" | "UNDERLYING_SIGNAL_BACKTEST";
  trigger_model: "OPTION_PREMIUM" | "UNDERLYING_TOUCH" | "UNDERLYING_CLOSE";
  spread_pct: number; slippage_ticks: number; account: StrategyAccount | null;
}

export interface BacktestMetrics {
  overall?: BacktestGroupStats;
  option_legs?: Record<string, LegsReport> | { skipped: string };
  premium_breakout?: Record<string, PremiumReport> | { skipped: string };
  costs?: Record<string, string> | null;
  gross_pnl?: string;
  return_pct?: string;
  end_capital?: string;
  max_drawdown?: string;
  max_drawdown_from?: string | null;
  longest_drawdown_days?: number;
  max_consecutive_losses?: number;
  max_consecutive_wins?: number;
  largest_loss?: string | null;
  best_trade?: string | null;
  avg_holding_minutes?: number | null;
  trading_days?: number;
  days_traded?: number;
  signals_confirmed?: number;
  rejected?: number;
  stop_overruns?: { count: number; worst_inr: string; average_inr: string | null; worst_r: string; average_r?: string | null;
    trades: { key: string; planned: string; realised: string }[] };
  capital?: { peak_capital_deployed: string; average_capital_deployed: string | null; starting_capital?: string | null;
    peak_utilization_pct?: string | null; average_utilization_pct?: string | null };
  accounts?: Record<string, { capital_inr: number; end_capital: string; max_trades_per_day: number; gap_buffer_pct_of_stop: number }>;
  strategy_rejections?: Record<string, number>;
  by?: Record<string, Record<string, BacktestGroupStats>>;
  equity_curve?: { date: string; pnl: string; cumulative: string }[];
  rejections_by_reason?: Record<string, number>;
  splits?: Record<string, BacktestGroupStats>;
  [group: string]: unknown;
}

export interface BacktestDetail extends BacktestSummary {
  params: Record<string, unknown>; versions: Record<string, unknown>; coverage: Record<string, unknown>;
  metrics: BacktestMetrics; assumptions: string[];
}

export interface BacktestTradeOut {
  seq: number; trading_date: string; underlying: string; strategy_ids: string[]; direction: string; outcome: string;
  structure: string | null; entry_ts: string | null; exit_ts: string | null; exit_reason: string | null;
  lots: number | null; planned_risk: string | null; gross_pnl: string | null; charges: string | null;
  net_pnl: string | null; r_multiple: string | null; reasons: string[];
}

export interface PaperStatus { mode: "LIVE_PAPER" | "PAUSED" | "DISABLED"; active: boolean; open_positions: number; banner: string }

export interface PaperLeg { contract_key: string; symbol: string; side: string; strike: string; option_type: string; entry: string; exit?: string }

export interface PaperPositionOut {
  id: string; trading_date: string; underlying: string; strategy_ids: string[]; account: string; direction: string; structure: string;
  mode: string; status: "OPEN" | "CLOSED"; expiry: string; lots: number; quantity: number; legs: PaperLeg[];
  stop_premium: string | null; target_premium: string | null; planned_risk: string; capital: string;
  spot_stop?: string | null; trail?: { candle_close: string; spot_close: string; spot_stop: string; stop_premium: string }[];
  opened_at: string; closed_at: string | null; exit_reason: string | null; unrealized_pnl: string | null;
  last_quotes: Record<string, { bid: string | null; ask: string | null; quote_ts: string }>;
  last_marked_at: string | null; gross_pnl: string | null; charges: string | null; net_pnl: string | null;
  overrun: string | null; flags: string[]; signal_id: string | null; cycle_id?: string | null;
  orders?: { id: string; intent: string; reason: string; symbol: string; side: string; quantity: number; created_at: string;
    fill: { price: string; bid: string | null; ask: string | null; quote_ts: string | null; slippage_ticks: number; flags: string[] } | null }[];
}

export interface AlertOut { id: string; created_at: string | null; kind: string; status: string; attempts: number; error: string | null; message: string; sent_at: string | null }

export interface TelegramStatus { configured: boolean; enabled: boolean; last_sent_at: string | null }

// ---- links between the Strategies and Backtest pages (spec §9.5, v1.15)
/** Premium-breakout and multi-leg strategies pick option contracts themselves (Strategies → Options tab). */
export const isOptionKind = (s: StrategyInfo | undefined) =>
  s?.custom?.kind === "premium_breakout" || s?.custom?.kind === "option_legs";
export const strategyHref = (s: StrategyInfo | undefined, sid: string) =>
  `/strategies?${isOptionKind(s) ? "type=options&" : ""}sel=${encodeURIComponent(sid)}`;
export const backtestHref = (sid: string, run?: string) =>
  `/backtests?strategy=${encodeURIComponent(sid)}${run ? `&run=${run}` : ""}`;

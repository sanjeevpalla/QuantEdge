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
  risk_amounts_inr: { max_risk_per_trade_inr: number; max_daily_loss_inr: number };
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
  enabled: boolean;
  emits_signals: boolean;
}

export interface StrategyCatalogue { rulebook_version: string; strategies: StrategyInfo[] }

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
}

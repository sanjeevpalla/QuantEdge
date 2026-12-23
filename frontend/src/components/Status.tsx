const TONE: Record<string, string> = {
  ok: "good", connected: "good", "true": "good", live: "good", complete: "good",
  partial: "warn", empty: "warn", reconnecting: "warn", auth_required: "warn", disconnected: "bad", failed: "bad",
  market_closed: "neutral", outside_market_hours: "neutral", not_running: "neutral", not_available: "neutral",
  stale: "warn", degraded: "warn", not_started: "neutral", missing: "warn",
  down: "bad", "false": "bad",
  confirmed: "good", rejected: "bad", done: "good", queued: "neutral", running: "warn", live_paper: "good", paused: "warn", sent: "good", skipped: "neutral", pending: "neutral", manual_pause: "warn", allowed: "good", normal: "good", data_guard: "warn",
  waiting: "neutral", open: "good", finished: "neutral",
  trade_limit_reached: "warn", daily_risk_locked: "bad", suppressed: "warn", enabled: "good", disabled: "neutral",
};

export function Status({ value }: { value: string | boolean }) {
  const text = String(value);
  const tone = text.startsWith("error") ? "bad" : TONE[text] ?? "neutral";
  return <span className={`status ${tone}`}>{text.replaceAll("_", " ")}</span>;
}

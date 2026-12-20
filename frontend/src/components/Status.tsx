const TONE: Record<string, string> = {
  ok: "good", connected: "good", "true": "good",
  stale: "warn", degraded: "warn", not_started: "neutral", missing: "warn",
  down: "bad", "false": "bad",
};

export function Status({ value }: { value: string | boolean }) {
  const text = String(value);
  const tone = text.startsWith("error") ? "bad" : TONE[text] ?? "neutral";
  return <span className={`status ${tone}`}>{text.replace("_", " ")}</span>;
}

import { useState } from "react";
import type { SignalRow } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

function istTime(ts: string): string {
  return new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function Signals() {
  const [day, setDay] = useState("");
  const [underlying, setUnderlying] = useState("");
  const [research, setResearch] = useState(false);
  const q = new URLSearchParams({ limit: "300" });
  if (day) q.set("date", day);
  if (underlying) q.set("underlying", underlying);
  if (research) q.set("include_research", "true");
  const { data, error, reload } = useApi<{ signals: SignalRow[] }>(`/signals?${q.toString()}`, 30000);

  return (
    <>
      <h1>Signals</h1>
      <p className="lead">
        Strategy signals from final 5-minute candles (rulebook v0.16). CONFIRMED signals passed every shared check;
        REJECTED and SUPPRESSED ones are kept with their reasons. Signals are not orders: paper execution arrives in Phase 4.
      </p>
      <div className="toolbar">
        <label>Date <input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
        <label>Index
          <select value={underlying} onChange={(e) => setUnderlying(e.target.value)}>
            <option value="">Both</option><option>NIFTY</option><option>BANKNIFTY</option>
          </select>
        </label>
        <label className="check"><input type="checkbox" checked={research} onChange={() => setResearch(!research)} /> Include research (disabled strategies)</label>
        <button className="link" onClick={reload}>Refresh</button>
      </div>
      {error && <p className="error">{error}</p>}
      {data && data.signals.length === 0 && <p className="muted">No signals for this filter.</p>}
      {data && data.signals.length > 0 && (
        <table>
          <thead>
            <tr><th>Date</th><th>Time (IST)</th><th>Index</th><th>Strategy</th><th>Status</th><th>Side</th>
              <th>Entry</th><th>Stop</th><th>Target</th><th>Reasons / flags</th></tr>
          </thead>
          <tbody>
            {data.signals.map((s) => {
              const t = s.targets?.[0];
              return (
                <tr key={s.id} title={s.explanation}>
                  <td>{s.trading_date}</td>
                  <td>{istTime(s.candle_ts)} <span className="muted small">#{s.candle_number}</span></td>
                  <td>{s.underlying}</td>
                  <td>{s.strategy_ids.join(" + ")}{s.research && <span className="muted small"> research</span>}</td>
                  <td><Status value={s.status.toLowerCase()} /></td>
                  <td>{s.direction ?? ""}</td>
                  <td>{s.entry ?? ""}</td>
                  <td>{s.stop ?? ""}</td>
                  <td>{t ? <>{t.price} <span className="muted small">{t.name}</span></> : ""}</td>
                  <td className="small">{[...s.reason_codes, ...s.flags].join(", ")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

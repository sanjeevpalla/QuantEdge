import { Fragment, useState } from "react";
import type { SignalDetail, SignalRow } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

function istTime(ts: string): string {
  return new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
}

function SetupDetail({ id }: { id: string }) {
  const { data, error } = useApi<SignalDetail>(`/signals/${id}`);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted small">Loading…</p>;
  if (data.option_setups.length === 0) {
    return <p className="muted small">No option setup: only confirmed live signals from enabled strategies are priced.</p>;
  }
  const events = Object.fromEntries(data.risk_events.map((e) => [e.option_setup_id, e]));
  return (
    <table className="compact">
      <thead><tr><th>Structure</th><th>Legs</th><th>Entry</th><th>Stop</th><th>1-lot risk</th><th>Lots</th><th>Decision</th></tr></thead>
      <tbody>
        {data.option_setups.map((st) => {
          const ev = events[st.id];
          return (
            <tr key={st.id}>
              <td>{st.structure.replaceAll("_", " ").toLowerCase()}{st.selected && <strong> · selected</strong>}<div className="muted small">exp. {st.expiry ?? "—"} · lot {st.lot_size}</div></td>
              <td className="small">{st.legs.map((l) => `${l.side} ${l.strike} ${l.option_type} @ ${l.fill}`).join("; ") || "—"}</td>
              <td>{st.entry_premium ?? "—"}</td>
              <td>{st.stop_premium ?? "—"}</td>
              <td>{st.per_lot ? `₹${st.per_lot.risk}` : "—"}</td>
              <td>{ev?.lots ?? 0}</td>
              <td><Status value={ev?.allowed ? "allowed" : "rejected"} /> <span className="small">{ev ? ev.reasons.join(", ") : st.reasons.join(", ")}</span></td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function Signals() {
  const [day, setDay] = useState("");
  const [underlying, setUnderlying] = useState("");
  const [research, setResearch] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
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
        REJECTED and SUPPRESSED ones are kept with their reasons. Confirmed live signals are priced as option setups and checked by the risk engine; click a row for details. Signals are not orders: paper execution arrives in Phase 6.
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
              <th>Entry</th><th>Stop</th><th>Target</th><th>Risk</th><th>Reasons / flags</th></tr>
          </thead>
          <tbody>
            {data.signals.map((s) => {
              const t = s.targets?.[0];
              return (
                <Fragment key={s.id}>
                <tr title={s.explanation} className="clickable" onClick={() => setOpen(open === s.id ? null : s.id)}>
                  <td>{s.trading_date}</td>
                  <td>{istTime(s.candle_ts)} <span className="muted small">#{s.candle_number}</span></td>
                  <td>{s.underlying}</td>
                  <td>{s.strategy_ids.join(" + ")}{s.research && <span className="muted small"> research</span>}</td>
                  <td><Status value={s.status.toLowerCase()} /></td>
                  <td>{s.direction ?? ""}</td>
                  <td>{s.entry ?? ""}</td>
                  <td>{s.stop ?? ""}</td>
                  <td>{t ? <>{t.price} <span className="muted small">{t.name}</span></> : ""}</td>
                  <td>{s.risk ? <><Status value={s.risk.toLowerCase()} />{s.selected_structure && <span className="muted small"> {s.selected_structure.replaceAll("_", " ").toLowerCase()}</span>}</> : ""}</td>
                  <td className="small">{[...s.reason_codes, ...s.flags].join(", ")}</td>
                </tr>
                {open === s.id && <tr><td colSpan={11}><SetupDetail id={s.id} /></td></tr>}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

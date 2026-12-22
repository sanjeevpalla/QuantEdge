// Paper-trading controls (moved from the removed Control Center page): pause/resume, emergency stop, risk state.
import { useState } from "react";
import { api } from "../lib/api";
import type { PaperStatus, RiskStatus } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useConfirm, useToast } from "./Dialogs";
import { Status } from "./Status";

export function RiskStateCard() {
  const { data, error } = useApi<RiskStatus>("/risk/status", 15_000);
  return (
    <section className="card">
      <h2>Risk engine {data && <Status value={data.state.toLowerCase()} />}</h2>
      {error && <p className="error">{error}</p>}
      {data && (
        <dl>
          <dt>Trading date</dt><dd>{data.trading_date}</dd>
          <dt>Trades opened</dt><dd>{data.opened_trades} of {data.max_trades}</dd>
          <dt>Size</dt><dd>{data.lots_per_trade} lot per trade</dd>
          <dt>Capital in use</dt><dd>₹{data.capital_in_use}</dd>
          <dt>Net P&amp;L today</dt><dd>₹{data.daily_net_pnl}</dd>
          {data.data_guard_reasons.length > 0 && (<><dt>Data guard</dt><dd className="small">{data.data_guard_reasons.join(", ").replaceAll("_", " ").toLowerCase()}</dd></>)}
        </dl>
      )}
      <p className="muted small">Net P&amp;L includes open paper positions marked at the bid/ask.</p>
    </section>
  );
}

export function PaperEngineCard() {
  const { data, error, reload } = useApi<PaperStatus>("/paper/status", 10_000);
  const [msg, setMsg] = useState<string | null>(null);
  const confirm = useConfirm();
  const toast = useToast();

  async function act(path: string, done: string, ask?: Parameters<typeof confirm>[0]) {
    if (ask && !(await confirm(ask))) return;
    try {
      const r = await api<PaperStatus & { closed?: string[]; still_open?: string[] }>(path, { method: "POST" });
      const left = r.still_open && r.still_open.length ? `${r.still_open.length} position(s) had no quote and are still open.` : null;
      setMsg(left);
      reload();
      toast(left ? "warning" : "success", done, left ?? undefined);
    } catch (e) { setMsg((e as Error).message); toast("error", "Action failed", (e as Error).message); }
  }

  return (
    <section className="card">
      <h2>Paper engine {data && <Status value={data.mode.toLowerCase()} />}</h2>
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <dl>
            <dt>Open positions</dt><dd>{data.open_positions}</dd>
            <dt>Real orders</dt><dd>never sent</dd>
          </dl>
          <div className="toolbar">
            {data.mode === "LIVE_PAPER"
              ? <button onClick={() => void act("/paper/pause", "New paper entries paused")}>Pause new entries</button>
              : <button onClick={() => void act("/paper/resume", "Paper trading resumed")}>Resume</button>}
            <button className="danger"
              onClick={() => void act("/paper/emergency-stop", "Emergency stop done", {
                title: "Emergency stop?", tone: "danger", confirmLabel: "Stop and close all",
                message: "Paper trading is paused and every open paper position is closed now at the bid/ask.",
              })}>
              Emergency stop
            </button>
          </div>
          <p className="muted small">Pause blocks new paper entries; open positions are still managed to their exit. Emergency stop also closes them.</p>
        </>
      )}
      {msg && <p className="error">{msg}</p>}
    </section>
  );
}

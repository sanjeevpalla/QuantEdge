import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import type { PaperStatus, RiskStatus, SettingsOut, SystemHealth } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const inr = (n: number) => `₹${n.toLocaleString("en-IN")}`;

interface Overview {
  feed: { state: string; last_tick_at?: string | null };
  trading_date: string;
  indices: Record<string, {
    last: { price: string; exch_ts: string } | null;
    previous_day: { close: string } | null;
    cpr: { top: string; bottom: string; class: string } | null;
    context_ready: boolean;
    data_quality: string[];
  }>;
}

function MarketsCard() {
  const { data, error } = useApi<Overview>("/market/overview", 5_000);
  return (
    <section className="card wide">
      <h2>Markets {data && <Status value={data.feed.state.toLowerCase()} />}</h2>
      {error && <p className="error">{error}</p>}
      {data && (
        <table className="compact">
          <thead><tr><th>Index</th><th>Last</th><th>Change vs prev. close</th><th>CPR today</th><th>Context</th></tr></thead>
          <tbody>{Object.entries(data.indices).map(([name, ix]) => {
            const last = ix.last ? Number(ix.last.price) : null;
            const prev = ix.previous_day ? Number(ix.previous_day.close) : null;
            const chg = last !== null && prev ? ((last - prev) / prev) * 100 : null;
            return (
              <tr key={name}>
                <td><Link to="/chart">{name}</Link></td>
                <td>{last?.toLocaleString("en-IN") ?? "—"}</td>
                <td className={chg === null ? "" : chg >= 0 ? "notice" : "error"}>{chg === null ? "—" : `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`}</td>
                <td>{ix.cpr ? `${ix.cpr.bottom} – ${ix.cpr.top} (${ix.cpr.class.toLowerCase().replaceAll("_", " ")})` : "—"}</td>
                <td>{ix.context_ready ? (ix.data_quality.length ? ix.data_quality.join(", ") : "ready") : "not built yet (09:00 IST job)"}</td>
              </tr>
            );
          })}</tbody>
        </table>
      )}
    </section>
  );
}

function RiskStateCard() {
  const { data, error } = useApi<RiskStatus>("/risk/status", 15_000);
  return (
    <section className="card">
      <h2>Risk engine {data && <Status value={data.state.toLowerCase()} />}</h2>
      {error && <p className="error">{error}</p>}
      {data && (
        <dl>
          <dt>Trading date</dt><dd>{data.trading_date}</dd>
          <dt>Trades opened</dt><dd>{data.opened_trades} of {data.max_trades}</dd>
          <dt>Cap per trade</dt><dd>₹{data.per_trade_cap}</dd>
          <dt>Budget left today</dt><dd>₹{data.remaining_daily_risk} of ₹{data.daily_loss_limit}</dd>
          <dt>Net P&amp;L today</dt><dd>₹{data.daily_net_pnl}</dd>
          {data.data_guard_reasons.length > 0 && (<><dt>Data guard</dt><dd className="small">{data.data_guard_reasons.join(", ").replaceAll("_", " ").toLowerCase()}</dd></>)}
        </dl>
      )}
      <p className="muted small">Net P&amp;L includes open paper positions marked at the bid/ask.</p>
    </section>
  );
}

function PaperCard() {
  const { data, error, reload } = useApi<PaperStatus>("/paper/status", 10_000);
  const [msg, setMsg] = useState<string | null>(null);

  async function act(path: string, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    try {
      const r = await api<PaperStatus & { closed?: string[]; still_open?: string[] }>(path, { method: "POST" });
      setMsg(r.still_open && r.still_open.length ? `${r.still_open.length} position(s) had no quote and are still open.` : null);
      reload();
    } catch (e) { setMsg((e as Error).message); }
  }

  return (
    <section className="card">
      <h2>Paper engine {data && <Status value={data.mode.toLowerCase()} />}</h2>
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <dl>
            <dt>Open positions</dt><dd><Link to="/paper">{data.open_positions}</Link></dd>
            <dt>Real orders</dt><dd>never sent</dd>
          </dl>
          <div className="toolbar">
            {data.mode === "LIVE_PAPER"
              ? <button onClick={() => void act("/paper/pause")}>Pause new entries</button>
              : <button onClick={() => void act("/paper/resume")}>Resume</button>}
            <button style={{ background: "var(--bad)" }}
              onClick={() => void act("/paper/emergency-stop", "Emergency stop: pause paper trading and close every open paper position now?")}>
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

export function ControlCenter() {
  const settings = useApi<SettingsOut>("/settings");
  const health = useApi<SystemHealth>("/health", 30_000);
  const risk = settings.data?.config.risk as Record<string, number> | undefined;
  const capital = settings.data?.config.capital as Record<string, number> | undefined;

  return (
    <>
      <h1>Control Center</h1>
      <p className="lead">Strategies, option setups, the risk engine and the paper engine run during market hours. Every trade is simulated.</p>
      <div className="grid">
        <MarketsCard />
        <PaperCard />
        <RiskStateCard />
        <section className="card">
          <h2>Risk limits</h2>
          {settings.error && <p className="error">{settings.error}</p>}
          {risk && capital && settings.data && (
            <dl>
              <dt>Capital</dt><dd>{inr(capital.initial_capital_inr)}</dd>
              <dt>Trades per day</dt><dd>{risk.max_trades_per_day}</dd>
              <dt>Max loss per trade</dt><dd>{inr(settings.data.risk_amounts_inr.max_risk_per_trade_inr)} ({risk.max_risk_per_trade_pct}%)</dd>
              <dt>Max loss per day</dt><dd>{inr(settings.data.risk_amounts_inr.max_daily_loss_inr)} ({risk.max_daily_loss_pct}%)</dd>
            </dl>
          )}
        </section>
        <section className="card">
          <h2>Readiness</h2>
          {health.data && (
            <dl>
              <dt>Database</dt><dd><Status value={health.data.dependencies.postgres} /></dd>
              <dt>Worker</dt><dd><Status value={health.data.worker.status} /></dd>
              <dt>FYERS</dt><dd><Status value={health.data.fyers.authenticated ? "connected" : "not connected"} /></dd>
              <dt>Symbol master</dt><dd><Status value={health.data.symbol_master.status} /></dd>
              <dt>Market feed</dt><dd><Status value={health.data.market_feed.status} /></dd>
            </dl>
          )}
          <p><Link to="/health">Full system health →</Link></p>
        </section>
      </div>
    </>
  );
}

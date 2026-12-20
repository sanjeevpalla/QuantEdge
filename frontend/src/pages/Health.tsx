import type { SystemHealth } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const when = (s: string | null) => (s ? new Date(s).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST" : "—");

export function Health() {
  const { data, error, reload } = useApi<SystemHealth>("/health", 15_000);
  return (
    <>
      <h1>System Health <button className="link" onClick={reload}>Refresh</button></h1>
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <p className="muted">Checked {when(data.checked_at)} · refreshes every 15 s</p>
          <table>
            <thead><tr><th>Component</th><th>Status</th><th>Detail</th></tr></thead>
            <tbody>
              <tr><td>PostgreSQL</td><td><Status value={data.dependencies.postgres} /></td><td>TimescaleDB {data.dependencies.timescaledb}</td></tr>
              <tr><td>Redis</td><td><Status value={data.dependencies.redis} /></td><td /></tr>
              <tr><td>Worker and scheduler</td><td><Status value={data.worker.status} /></td><td>Last heartbeat {when(data.worker.last_heartbeat)}</td></tr>
              <tr><td>FYERS login</td><td><Status value={data.fyers.authenticated} /></td><td>{data.fyers.authenticated ? `Valid until ${when(data.fyers.expires_at)}` : data.fyers.configured ? "Not connected today" : "App ID / secret missing in .env"}</td></tr>
              <tr><td>Symbol master</td><td><Status value={data.symbol_master.status} /></td><td>Last snapshot {data.symbol_master.last_snapshot ?? "—"}</td></tr>
              <tr><td>Market feed</td><td><Status value={data.market_feed.status} /></td><td>Last tick {when(data.market_feed.last_tick)} · last stored candle {when(data.market_feed.last_candle)}</td></tr>
            </tbody>
          </table>
          <h2>Recent warnings and errors</h2>
          {data.recent_issues.length === 0 ? <p className="muted">None.</p> : (
            <table>
              <thead><tr><th>Time</th><th>Severity</th><th>Type</th><th>Message</th></tr></thead>
              <tbody>{data.recent_issues.map((i, n) => (
                <tr key={n}><td>{when(i.ts)}</td><td>{i.severity}</td><td>{i.type}</td><td>{i.message}</td></tr>
              ))}</tbody>
            </table>
          )}
        </>
      )}
    </>
  );
}

import { Link } from "react-router-dom";
import type { SettingsOut, SystemHealth } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const inr = (n: number) => `₹${n.toLocaleString("en-IN")}`;

export function ControlCenter() {
  const settings = useApi<SettingsOut>("/settings");
  const health = useApi<SystemHealth>("/health", 30_000);
  const risk = settings.data?.config.risk as Record<string, number> | undefined;
  const capital = settings.data?.config.capital as Record<string, number> | undefined;

  return (
    <>
      <h1>Control Center</h1>
      <p className="lead">The market feed, signals and paper positions are not running yet: they arrive in Phases 2–6.</p>
      <div className="grid">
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

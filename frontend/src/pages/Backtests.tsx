import { useState } from "react";
import { Link } from "react-router-dom";
import { accountsOf, api, ApiError, DEFAULT_ACCOUNT } from "../lib/api";
import type {
  BacktestDetail, BacktestGroupStats, BacktestMetrics, BacktestSummary, LegsReport, BacktestTradeOut, SettingsOut, StrategyAccount, StrategyCatalogue,
} from "../lib/api";
import { AccountFields, accountProblem } from "../components/AccountDialog";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const SPOT = "UNDERLYING_SIGNAL_BACKTEST";

function istTime(ts: string | null): string {
  if (!ts) return "—";
  return new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
}

function yesterday(): string {
  const d = new Date(Date.now() - 86400000);
  return d.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

function money(v: string | null | undefined, units: string): string {
  if (v === null || v === undefined) return "—";
  return units === "INR" ? `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : `${v} pts`;
}

// ---- form ---------------------------------------------------------------------------------------------------
function NewRun({ onCreated }: { onCreated: (id: string) => void }) {
  const catalogue = useApi<StrategyCatalogue>("/strategies");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState(yesterday());
  const [unds, setUnds] = useState<string[]>(["NIFTY", "BANKNIFTY"]);
  const [mode, setMode] = useState("OPTIONS");
  const [picked, setPicked] = useState<string[]>([]);
  const settings = useApi<SettingsOut>("/settings");
  const paper = accountsOf(settings.data);
  const [accts, setAccts] = useState<Record<string, StrategyAccount>>({});
  const all = catalogue.data?.strategies ?? [];
  // None ticked = the strategies switched on for paper trading.
  const shown = all.filter((s) => s.backtest_enabled !== false && s.runnable !== false);  // on for backtest (Strategies page)
  const runIds = picked.length ? picked : shown.map((s) => s.strategy_id);
  const acct = (sid: string) => accts[sid] ?? paper[sid] ?? DEFAULT_ACCOUNT;
  const nameOf = (sid: string) => { const s = all.find((x) => x.strategy_id === sid); return s?.custom ? `${s.name} v${s.custom.version}` : s?.name ?? sid; };
  const problem = runIds.map((sid) => { const p = accountProblem(acct(sid), sid); return p ? `${sid}: ${p}` : null; }).find(Boolean) ?? null;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    if (!runIds.length) { setBusy(false); setError("Tick at least one strategy (none is switched on for paper trading)."); return; }
    const body: Record<string, unknown> = {
      start_date: start, end_date: end, underlyings: unds, mode, strategies: runIds,
      accounts: Object.fromEntries(runIds.map((sid) => [sid, acct(sid)])),
    };
    try {
      const run = await api<BacktestSummary>("/backtests", { method: "POST", body });
      onCreated(run.id);
    } catch (err) {
      const details = err instanceof ApiError && Array.isArray(err.details)
        ? (err.details as { msg: string }[]).map((d) => d.msg).join("; ") : "";
      setError(`${(err as Error).message}${details ? `: ${details}` : ""}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={submit}>
      <h2>New backtest</h2>
      <div className="toolbar">
        <label>From <input type="date" required value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>To <input type="date" required value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        {["NIFTY", "BANKNIFTY"].map((u) => (
          <label key={u} className="check"><input type="checkbox" checked={unds.includes(u)} onChange={() => setUnds(toggle(unds, u))} /> {u}</label>
        ))}
        <label>Mode
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="OPTIONS">Options P&amp;L (expired contracts)</option>
            <option value={SPOT}>Spot signal study</option>
          </select>
        </label>
      </div>
      <p className="muted small">
        Strategies on for backtest (switch them on or off in <Link to="/strategies">Strategies</Link>; none ticked = all of them):{" "}
        {shown.length === 0 && <strong>none is on for backtest.</strong>}
        {shown.map((s) => (
          <label key={s.strategy_id} className="check" title={s.name} style={{ marginRight: ".6rem" }}>
            <input type="checkbox" checked={picked.includes(s.strategy_id)} onChange={() => setPicked(toggle(picked, s.strategy_id))} /> {s.custom ? `${s.name} v${s.custom.version}` : s.strategy_id}
          </label>
        ))}
      </p>
      {runIds.length > 0 && (
        <table className="bt-accounts">
          <thead><tr><th>Capital and limits for each strategy</th><th /></tr></thead>
          <tbody>
            {runIds.map((sid) => (
              <tr key={sid}>
                <td><b>{nameOf(sid)}</b> <span className="muted small">{sid}{!accts[sid] && paper[sid] ? " · from its paper account" : ""}</span></td>
                <td><AccountFields sid={sid} compact value={acct(sid)} onChange={(a) => setAccts({ ...accts, [sid]: a })} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {mode === SPOT && <p className="muted small">Spot signal study — not an options P&amp;L backtest. Results are in index points; only the trades a day apply.</p>}
      {mode === "OPTIONS" && <p className="muted small">Each strategy runs in its own account: every trade is one lot, which must fit that strategy's capital, at most its trades a day. The first run over a new period downloads expired-contract candles from FYERS and can take a few minutes.</p>}
      {problem && <p className="error">{problem}</p>}
      {error && <p className="error">{error}</p>}
      <button disabled={busy || !start || unds.length === 0 || !!problem}>{busy ? "Queuing…" : "Run backtest"}</button>
    </form>
  );
}

// ---- equity curve -------------------------------------------------------------------------------------------
function EquityCurve({ points, units }: { points: { date: string; cumulative: string }[]; units: string }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) return <p className="muted small">Not enough days for a curve.</p>;
  const W = 880, H = 220, L = 64, R = 12, T = 12, B = 24;
  const ys = points.map((p) => Number(p.cumulative));
  const lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
  const span = hi - lo || 1;
  const x = (i: number) => L + (i / (points.length - 1)) * (W - L - R);
  const y = (v: number) => T + (1 - (v - lo) / span) * (H - T - B);
  const path = ys.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  const ticks = [lo, 0, hi].filter((v, i, a) => a.indexOf(v) === i);
  const h = hover === null ? null : points[hover];

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const frac = (e.clientX - box.left) / box.width;
    setHover(Math.max(0, Math.min(points.length - 1, Math.round(frac * (points.length - 1)))));
  }

  return (
    <div style={{ position: "relative" }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Cumulative net P&L by trading day">
        {ticks.map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={v === 0 ? "#98a2b3" : "#e4e7ec"} strokeWidth={1} />
            <text x={L - 6} y={y(v) + 4} textAnchor="end" fontSize={11} fill="#667085">{money(String(Math.round(v)), units)}</text>
          </g>
        ))}
        <text x={L} y={H - 6} fontSize={11} fill="#667085">{points[0].date}</text>
        <text x={W - R} y={H - 6} fontSize={11} fill="#667085" textAnchor="end">{points[points.length - 1].date}</text>
        <path d={path} fill="none" stroke="var(--accent)" strokeWidth={2} strokeLinejoin="round" />
        {hover !== null && (
          <>
            <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="#98a2b3" strokeWidth={1} />
            <circle cx={x(hover)} cy={y(ys[hover])} r={4} fill="var(--accent)" stroke="#fff" strokeWidth={2} />
          </>
        )}
        <rect x={L} y={T} width={W - L - R} height={H - T - B} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {h && (
        <div className="card small" style={{ position: "absolute", top: 0, right: 0, padding: ".4rem .6rem", pointerEvents: "none" }}>
          {h.date} · cumulative {money(h.cumulative, units)}
        </div>
      )}
      <details className="small">
        <summary className="muted">Table view</summary>
        <table className="compact">
          <thead><tr><th>Date</th><th>Cumulative</th></tr></thead>
          <tbody>{points.map((p) => <tr key={p.date}><td>{p.date}</td><td>{money(p.cumulative, units)}</td></tr>)}</tbody>
        </table>
      </details>
    </div>
  );
}

// ---- detail -------------------------------------------------------------------------------------------------
function StatsRow({ name, s, units }: { name: string; s: BacktestGroupStats; units: string }) {
  return (
    <tr>
      <td>{name}{s.from && <div className="muted small">{s.from} → {s.to}</div>}</td>
      <td>{s.trades}</td><td>{money(s.net_pnl, units)}</td><td>{s.win_rate_pct ?? "—"}%</td>
      <td>{money(s.expectancy, units)}</td><td>{s.avg_r ?? "—"}</td><td>{s.profit_factor ?? "—"}</td>
    </tr>
  );
}

const STATS_HEAD = <tr><th></th><th>Trades</th><th>Net</th><th>Win rate</th><th>Expectancy</th><th>Avg R</th><th>Profit factor</th></tr>;

const words = (s: string) => s.replaceAll("_", " ").toLowerCase();

/** Multi-leg strategies (spec §10.7): each strategy's cycles, legs and why legs were not entered. */
function LegsSection({ report, units }: { report: NonNullable<BacktestMetrics["option_legs"]>; units: string }) {
  if ("skipped" in report) return <p className="muted small">Multi-leg strategies: {String(report.skipped)}.</p>;
  return (
    <>
      {Object.entries(report as Record<string, LegsReport>).map(([sid, r]) => (
        <div key={sid} className="card wide" style={{ marginBottom: "1rem" }}>
          <h2>{sid} <span className="muted small">multi-leg · {r.cycles} days, {r.cycles_traded} traded, {r.legs_entered} legs entered{r.held_overnight ? `, ${r.held_overnight} held overnight` : ""}</span></h2>
          <p className="small">Whole days (all legs together): net {money(r.cycle_pnl.net_pnl, units)} · win rate {r.cycle_pnl.win_rate_pct ?? "—"}% ·
            best {money(r.cycle_pnl.best, units)} · worst {money(r.cycle_pnl.worst, units)}</p>
          <table className="compact"><thead>{STATS_HEAD}</thead><tbody>
            {Object.entries(r.by_leg).map(([k, s]) => <StatsRow key={k} name={k} s={s} units={units} />)}
            {Object.entries(r.by_exit_reason).map(([k, s]) => <StatsRow key={"x" + k} name={`exit: ${words(k)}`} s={s} units={units} />)}
          </tbody></table>
          {Object.keys(r.not_entered).length > 0 && (
            <p className="small"><strong>Legs not entered:</strong> {Object.entries(r.not_entered).map(([k, v]) => `${words(k)} ${v}`).join(" · ")}</p>
          )}
          {Object.keys(r.flags).length > 0 && (
            <p className="small muted">Fill flags: {Object.entries(r.flags).map(([k, v]) => `${words(k)} ${v}`).join(" · ")}
              {r.losses_beyond_stop ? ` · losses beyond the stop ${r.losses_beyond_stop}` : ""}</p>
          )}
        </div>
      ))}
    </>
  );
}

function RunDetail({ id }: { id: string }) {
  const { data, error } = useApi<BacktestDetail>(`/backtests/${id}`, 5000);
  const [outcome, setOutcome] = useState("TRADE");
  const [group, setGroup] = useState("strategy");
  const trades = useApi<{ trades: BacktestTradeOut[] }>(`/backtests/${id}/trades?outcome=${outcome}`);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  if (data.status === "QUEUED" || data.status === "RUNNING") return <p className="muted">Run {data.status.toLowerCase()}… this page refreshes.</p>;
  if (data.status === "FAILED") return <p className="error">Run failed: {data.error}</p>;
  const m = data.metrics;
  const units = (m.units as string) ?? "INR";
  const by = (m.by ?? {}) as Record<string, Record<string, BacktestGroupStats>>;
  const spot = data.coverage.spot as { days_with_candles: number; days_missing: string[] } | undefined;
  const optCov = data.coverage.option_contract_days as Record<string, number> | undefined;
  const o = m.overall;

  return (
    <>
      {data.data?.partial && (
        <p className="warning">
          <strong>Partial data.</strong> {data.start_date} → {data.end_date} was requested, but index candles are stored
          only {data.data.data_from ? `for ${data.data.data_from} → ${data.data.data_to}` : "for none of it"} ({data.data.days_with_data} of {data.data.weekdays_requested} weekdays;
          the rest are listed under Data coverage, exchange holidays included). Results cover those days only. Backfill index
          history for the earlier period first.
        </p>
      )}
      {data.mode === SPOT && <p className="notice"><strong>Spot signal study — not an options P&amp;L backtest.</strong></p>}
      <div className="grid">
        <div className="card"><dl>
          <dt>Trades</dt><dd>{o?.trades ?? 0} <span className="muted small">({String(m.rejected ?? 0)} rejected)</span></dd>
          <dt>Net P&amp;L</dt><dd>{money(o?.net_pnl, units)}</dd>
          <dt>Win rate</dt><dd>{o?.win_rate_pct ?? "—"}%</dd>
          <dt>Profit factor</dt><dd>{o?.profit_factor ?? "—"}</dd>
        </dl></div>
        <div className="card"><dl>
          <dt>Expectancy</dt><dd>{money(o?.expectancy, units)} <span className="muted small">avg R {o?.avg_r ?? "—"}</span></dd>
          <dt>Max drawdown</dt><dd>{money(m.max_drawdown, units)}</dd>
          <dt>Largest loss</dt><dd>{money(m.largest_loss, units)}</dd>
          <dt>Max losing streak</dt><dd>{m.max_consecutive_losses ?? 0}</dd>
        </dl></div>
        {m.costs && <div className="card"><dl>
          {Object.entries(m.costs).map(([k, v]) => <div key={k}><dt>{k.replaceAll("_", " ")}</dt><dd>{money(v, "INR")}</dd></div>)}
        </dl></div>}
      </div>

      <div className="card wide" style={{ marginBottom: "1rem" }}>
        <h2>Equity curve <span className="muted small">cumulative net, {units === "INR" ? "₹" : "index points"}</span></h2>
        <EquityCurve points={m.equity_curve ?? []} units={units} />
      </div>

      {m.splits && (
        <>
          <h2>Chronological split</h2>
          <table className="compact"><thead>{STATS_HEAD}</thead><tbody>
            {Object.entries(m.splits).map(([k, s]) => <StatsRow key={k} name={k} s={s} units={units} />)}
          </tbody></table>
        </>
      )}

      <h2>Breakdown <select value={group} onChange={(e) => setGroup(e.target.value)}>
        {Object.keys(by).map((k) => <option key={k} value={k}>{k.replaceAll("_", " ")}</option>)}
      </select></h2>
      <table className="compact"><thead>{STATS_HEAD}</thead><tbody>
        {Object.entries(by[group] ?? {}).map(([k, s]) => <StatsRow key={k} name={k} s={s} units={units} />)}
      </tbody></table>

      {m.option_legs && <LegsSection report={m.option_legs} units={units} />}

      {m.rejections_by_reason && Object.keys(m.rejections_by_reason).length > 0 && (
        <p className="small"><strong>Rejections by reason:</strong>{" "}
          {Object.entries(m.rejections_by_reason).map(([k, v]) => `${k} ${v}`).join(" · ")}</p>
      )}

      <h2>Trades <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
        <option value="TRADE">Taken</option><option value="REJECTED">Rejected</option>
      </select></h2>
      {trades.data && (
        <table className="compact">
          <thead><tr><th>Date</th><th>Index</th><th>Strategy</th><th>Side</th><th>Structure</th><th>Entry</th><th>Exit</th>
            <th>Lots</th><th>Risk</th><th>Net</th><th>R</th><th>Reasons</th></tr></thead>
          <tbody>
            {trades.data.trades.map((t) => (
              <tr key={t.seq}>
                <td>{t.trading_date}</td><td>{t.underlying}</td><td>{t.strategy_ids.join(" + ")}</td><td>{t.direction}</td>
                <td className="small">{t.structure?.replaceAll("_", " ").toLowerCase() ?? "—"}</td>
                <td>{istTime(t.entry_ts)}</td>
                <td>{istTime(t.exit_ts)} <span className="muted small">{t.exit_reason?.toLowerCase().replaceAll("_", " ")}</span></td>
                <td>{t.lots ?? "—"}</td><td>{money(t.planned_risk, units)}</td><td>{money(t.net_pnl, units)}</td>
                <td>{t.r_multiple ?? "—"}</td><td className="small">{t.reasons.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="grid">
        <div className="card">
          <h2>Assumptions</h2>
          <ul className="small">{data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
        </div>
        <div className="card">
          <h2>Data coverage</h2>
          <p className="small">Spot days with candles: {spot?.days_with_candles ?? 0}
            {spot && spot.days_missing.length > 0 && <> · missing: {spot.days_missing.join(", ")}</>}</p>
          {optCov && Object.keys(optCov).length > 0 && (
            <p className="small">Option contract-days: {Object.entries(optCov).map(([k, v]) => <span key={k}><Status value={k.toLowerCase()} /> {v} </span>)}</p>
          )}
          <p className="small muted">{String(data.coverage.reconciliation ?? "")}</p>
          <details className="small"><summary className="muted">Versions</summary><pre>{JSON.stringify(data.versions, null, 1)}</pre></details>
        </div>
      </div>
    </>
  );
}

// ---- page ---------------------------------------------------------------------------------------------------
export function Backtests() {
  const { data, error, reload } = useApi<{ backtests: BacktestSummary[] }>("/backtests", 10000);
  const [open, setOpen] = useState<string | null>(null);

  return (
    <>
      <h1>Backtest</h1>
      <p className="lead">
        Replays the strategy engine over stored candles and simulates option trades on expired-contract history, with the
        same setup, charges and risk rules as live paper trading. Missing data is reported, never filled in.
      </p>
      <div className="grid"><NewRun onCreated={(id) => { setOpen(id); reload(); }} /></div>
      {error && <p className="error">{error}</p>}
      {data && data.backtests.length > 0 && (
        <table>
          <thead><tr><th>Created</th><th>Period</th><th>Index</th><th>Mode</th><th>Capital</th><th>Status</th><th>Trades</th><th>Net</th></tr></thead>
          <tbody>
            {data.backtests.map((b) => (
              <tr key={b.id} className="clickable" onClick={() => setOpen(open === b.id ? null : b.id)}
                style={open === b.id ? { background: "#eef4ff" } : undefined}>
                <td className="small">{b.created_at ? new Date(b.created_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) : ""}</td>
                <td>{b.start_date} → {b.end_date}
                  {b.data?.partial && <div className="small warn-text">data only {b.data.data_from ? `${b.data.data_from} → ${b.data.data_to}` : "none"}</div>}</td>
                <td>{b.underlyings?.join(", ")}</td>
                <td className="small">{b.mode === SPOT ? "spot study" : "options"}</td>
                <td>{b.mode === SPOT ? "—" : b.capital_inr ? money(String(b.capital_inr), "INR") : "—"}</td>
                <td><Status value={b.status.toLowerCase()} />{b.data?.partial && <> <Status value="partial" /></>}</td>
                <td>{b.trades ?? "—"}</td>
                <td>{b.net_pnl === null ? "—" : money(b.net_pnl, b.mode === SPOT ? "pts" : "INR")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open && <RunDetail key={open} id={open} />}
    </>
  );
}

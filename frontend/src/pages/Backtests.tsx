import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { accountsOf, api, ApiError, DEFAULT_ACCOUNT, isOptionKind, strategyHref } from "../lib/api";
import type {
  BacktestConfig, BacktestDetail, BacktestGroupStats, BacktestMetrics, BacktestSummary, BacktestTradeOut, LegsReport,
  PremiumReport, SettingsOut, StrategyAccount, StrategyCatalogue, StrategyInfo,
} from "../lib/api";
import { AccountFields, accountProblem } from "../components/AccountDialog";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const SPOT = "UNDERLYING_SIGNAL_BACKTEST";
const UNDS = ["NIFTY", "BANKNIFTY"];

function istTime(ts: string | null): string {
  if (!ts) return "—";
  return new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
}

function istDay(offsetDays: number): string {
  return new Date(Date.now() + offsetDays * 86400000).toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

function money(v: string | number | null | undefined, units: string): string {
  if (v === null || v === undefined || v === "") return "—";
  return units === "INR" ? `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : `${v} pts`;
}

const pct = (v: string | null | undefined) => (v === null || v === undefined ? "—" : `${v}%`);
const words = (s: string) => s.replaceAll("_", " ").toLowerCase();
const tone = (v: string | null | undefined) => (v == null ? "" : Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : "");

function errText(err: unknown): string {
  const details = err instanceof ApiError && Array.isArray(err.details)
    ? (err.details as { msg: string }[]).map((d) => d.msg).join("; ") : "";
  return `${(err as Error).message}${details ? `: ${details}` : ""}`;
}

const kindText = (s: StrategyInfo) =>
  s.custom?.kind === "option_legs" ? "Multi-leg options" : s.custom?.kind === "premium_breakout" ? "Premium breakout"
    : s.custom ? "Index conditions" : "Book strategy";
const nameOf = (s: StrategyInfo) => (s.custom ? `${s.name} v${s.custom.version}` : s.name);

// ---- one strategy's own backtest configuration ---------------------------------------------------------------
function ConfigForm({ s, saved, fallback, paper, onRun }: {
  s: StrategyInfo; saved: BacktestConfig | undefined; fallback: BacktestConfig; paper: StrategyAccount | undefined;
  onRun: (id: string) => void;
}) {
  const sid = s.strategy_id;
  const option = isOptionKind(s);
  const init = (): BacktestConfig => ({
    ...fallback, ...saved,
    start_date: saved?.start_date ?? istDay(-366), end_date: saved?.end_date ?? istDay(-1),
  });
  const [c, setC] = useState<BacktestConfig>(init);
  const [busy, setBusy] = useState<"" | "save" | "run">("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const set = (p: Partial<BacktestConfig>) => { setC({ ...c, ...p }); setMsg(null); };
  const acct = c.account ?? paper ?? DEFAULT_ACCOUNT;
  const problem = accountProblem(acct, sid)
    ?? (!c.start_date || !c.end_date ? "Pick the period." : c.end_date < c.start_date ? "The end is before the start." : null)
    ?? (!option && c.underlyings.length === 0 ? "Pick at least one index." : null);
  const toggle = (u: string) => set({ underlyings: c.underlyings.includes(u) ? c.underlyings.filter((x) => x !== u) : [...c.underlyings, u] });

  async function save(): Promise<boolean> {
    try {
      await api(`/backtests/configs/${sid}`, { method: "PUT", body: c });
      return true;
    } catch (err) { setMsg({ ok: false, text: errText(err) }); return false; }
  }

  async function run() {
    setBusy("run");
    setMsg(null);
    try {
      if (!(await save())) return;
      const body = {
        start_date: c.start_date, end_date: c.end_date, strategies: [sid], accounts: { [sid]: acct },
        underlyings: option ? ["NIFTY"] : c.underlyings, mode: option ? "OPTIONS" : c.mode,
        trigger_model: c.trigger_model, spread_pct: c.spread_pct, slippage_ticks: c.slippage_ticks,
      };
      const r = await api<BacktestSummary>("/backtests", { method: "POST", body });
      onRun(r.id);
    } catch (err) { setMsg({ ok: false, text: errText(err) }); } finally { setBusy(""); }
  }

  return (
    <div className="bt-config">
      <div className="bt-fields">
        <label>From <input type="date" value={c.start_date ?? ""} onChange={(e) => set({ start_date: e.target.value || null })} /></label>
        <label>To <input type="date" value={c.end_date ?? ""} onChange={(e) => set({ end_date: e.target.value || null })} /></label>
        {!option && (
          <>
            <span className="bt-field"><span>Index</span>
              <span>{UNDS.map((u) => <label key={u} className="check"><input type="checkbox" checked={c.underlyings.includes(u)} onChange={() => toggle(u)} /> {u}</label>)}</span>
            </span>
            <label>Mode
              <select value={c.mode} onChange={(e) => set({ mode: e.target.value as BacktestConfig["mode"] })}>
                <option value="OPTIONS">Options P&amp;L (expired contracts)</option>
                <option value={SPOT}>Spot signal study (index points)</option>
              </select>
            </label>
            {c.mode === "OPTIONS" && (
              <label>Stop trigger
                <select value={c.trigger_model} onChange={(e) => set({ trigger_model: e.target.value as BacktestConfig["trigger_model"] })}>
                  <option value="OPTION_PREMIUM">Option premium (as paper trading)</option>
                  <option value="UNDERLYING_TOUCH">Index touches the stop</option>
                  <option value="UNDERLYING_CLOSE">Index candle closes past the stop</option>
                </select>
              </label>
            )}
          </>
        )}
        {(option || c.mode === "OPTIONS") && (
          <>
            <label>Spread % <input type="number" min={0} max={20} step={0.1} value={c.spread_pct} onChange={(e) => set({ spread_pct: Number(e.target.value) })} style={{ width: "5rem" }} /></label>
            <label>Slippage ticks <input type="number" min={0} max={20} value={c.slippage_ticks} onChange={(e) => set({ slippage_ticks: Number(e.target.value) })} style={{ width: "4.5rem" }} /></label>
          </>
        )}
      </div>
      <div className="bt-acct">
        <span className="small"><b>Account</b> <span className="muted">{c.account ? "its own for backtests" : paper ? "from its paper account" : "default account"}</span>
          {c.account && <> · <button type="button" className="linkish" onClick={() => set({ account: null })}>use the paper account</button></>}</span>
        <AccountFields sid={sid} compact value={acct} onChange={(a) => set({ account: a })} />
      </div>
      {option && <p className="muted small">The index, expiry, strikes and times come from the strategy itself. The first run over a new period downloads expired-contract candles from FYERS.</p>}
      {!option && c.mode === SPOT && <p className="muted small">Spot signal study — not an options P&amp;L backtest. Results are in index points.</p>}
      {problem && <p className="error small">{problem}</p>}
      {msg && <p className={msg.ok ? "notice small" : "error small"}>{msg.text}</p>}
      <div className="bt-actions">
        <button disabled={!!busy || !!problem} onClick={() => void run()}>{busy === "run" ? "Queuing…" : "Run backtest"}</button>
        <button type="button" className="secondary" disabled={!!busy || !!problem}
          onClick={async () => { setBusy("save"); if (await save()) setMsg({ ok: true, text: "Saved for this strategy." }); setBusy(""); }}>
          {busy === "save" ? "Saving…" : "Save settings"}</button>
      </div>
    </div>
  );
}

function RunsTable({ runs, open, onOpen }: { runs: BacktestSummary[]; open: string | null; onOpen: (id: string) => void }) {
  if (!runs.length) return <p className="muted small">No runs yet. Set the period and run it.</p>;
  return (
    <div className="bt-scroll"><table className="compact">
      <thead><tr><th>Run</th><th>Period</th><th>Status</th><th>Trades</th><th>Net</th><th>Return</th><th>Win rate</th><th>PF</th><th>Max DD</th></tr></thead>
      <tbody>
        {runs.map((b) => {
          const u = b.mode === SPOT ? "pts" : "INR";
          const others = (b.strategies?.length ?? 1) - 1;
          return (
            <tr key={b.id} className="clickable" onClick={() => onOpen(b.id)} style={open === b.id ? { background: "var(--accent-50)" } : undefined}>
              <td className="small">{b.created_at ? new Date(b.created_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" }) : ""}
                {others > 0 && <div className="muted">with {others} other{others > 1 ? "s" : ""}</div>}</td>
              <td className="small">{b.start_date} → {b.end_date}{b.mode === SPOT && <div className="muted">spot study</div>}
                {b.data?.partial && <div className="warn-text">data only {b.data.data_from ? `${b.data.data_from} → ${b.data.data_to}` : "none"}</div>}</td>
              <td><Status value={b.status.toLowerCase()} /></td>
              <td>{b.trades ?? "—"}</td>
              <td className={tone(b.net_pnl)}>{b.net_pnl == null ? "—" : money(b.net_pnl, u)}</td>
              <td>{pct(b.return_pct)}</td><td>{pct(b.win_rate_pct)}</td><td>{b.profit_factor ?? "—"}</td>
              <td>{b.max_drawdown == null ? "—" : money(b.max_drawdown, u)}</td>
            </tr>
          );
        })}
      </tbody>
    </table></div>
  );
}

// ---- equity curve -------------------------------------------------------------------------------------------
function EquityCurve({ points, units }: { points: { date: string; pnl: string; cumulative: string }[]; units: string }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) return <p className="muted small">Not enough days for a curve.</p>;
  const W = 880, H = 230, L = 72, R = 12, T = 12, B = 24;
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
          {h.date} · day {money(h.pnl, units)} · cumulative {money(h.cumulative, units)}
        </div>
      )}
      <details className="small">
        <summary className="muted">Table view</summary>
        <table className="compact">
          <thead><tr><th>Date</th><th>Day</th><th>Cumulative</th></tr></thead>
          <tbody>{points.map((p) => <tr key={p.date}><td>{p.date}</td><td>{money(p.pnl, units)}</td><td>{money(p.cumulative, units)}</td></tr>)}</tbody>
        </table>
      </details>
    </div>
  );
}

// ---- dashboard pieces ---------------------------------------------------------------------------------------
function StatsRow({ name, s, units }: { name: string; s: BacktestGroupStats; units: string }) {
  return (
    <tr>
      <td>{name}{s.from && <div className="muted small">{s.from} → {s.to}</div>}</td>
      <td>{s.trades}{s.wins !== undefined && <span className="muted small"> ({s.wins}W/{s.losses}L)</span>}</td>
      <td className={tone(s.net_pnl)}>{money(s.net_pnl, units)}</td><td>{pct(s.win_rate_pct)}</td>
      <td>{money(s.avg_win, units)}</td><td>{money(s.avg_loss, units)}</td>
      <td>{money(s.expectancy, units)}</td><td>{s.avg_r ?? "—"}</td><td>{s.profit_factor ?? "—"}</td>
    </tr>
  );
}

const STATS_HEAD = <tr><th></th><th>Trades</th><th>Net</th><th>Win rate</th><th>Avg win</th><th>Avg loss</th><th>Expectancy</th><th>Avg R</th><th>Profit factor</th></tr>;

function StatsTable({ rows, units, label }: { rows: Record<string, BacktestGroupStats>; units: string; label?: (k: string) => string }) {
  const entries = Object.entries(rows);
  if (!entries.length) return <p className="muted small">No trades.</p>;
  return (
    <div className="bt-scroll"><table className="compact"><thead>{STATS_HEAD}</thead><tbody>
      {entries.map(([k, s]) => <StatsRow key={k} name={label ? label(k) : k} s={s} units={units} />)}
    </tbody></table></div>
  );
}

function Kpi({ label, value, sub, cls }: { label: string; value: ReactNode; sub?: ReactNode; cls?: string }) {
  return <div className="bt-kpi"><span className="bt-kpi-l">{label}</span><span className={`bt-kpi-v ${cls ?? ""}`}>{value}</span>{sub && <span className="bt-kpi-s">{sub}</span>}</div>;
}

function Facts({ title, rows }: { title: string; rows: [string, ReactNode][] }) {
  return (
    <section className="card bt-facts">
      <h2>{title}</h2>
      <dl>{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
    </section>
  );
}

const counts = (r: Record<string, number>) => Object.entries(r).map(([k, v]) => `${words(k)} ${v}`).join(" · ");

/** Multi-leg strategies (spec §10.7): each strategy's cycles, legs and why legs were not entered. */
function LegsSection({ report, units }: { report: NonNullable<BacktestMetrics["option_legs"]>; units: string }) {
  if ("skipped" in report) return <p className="muted small">Multi-leg strategies: {String(report.skipped)}.</p>;
  return (
    <>
      {Object.entries(report as Record<string, LegsReport>).map(([sid, r]) => (
        <section key={sid} className="card bt-section">
          <h2>Multi-leg report · {sid} <span className="muted small">{r.cycles} days, {r.cycles_traded} traded, {r.legs_entered} legs entered{r.held_overnight ? `, ${r.held_overnight} held overnight` : ""}</span></h2>
          <div className="bt-kpis">
            <Kpi label="Whole-day net" value={money(r.cycle_pnl.net_pnl, units)} cls={tone(r.cycle_pnl.net_pnl)} sub="all legs of a day together" />
            <Kpi label="Day win rate" value={pct(r.cycle_pnl.win_rate_pct)} />
            <Kpi label="Best day" value={money(r.cycle_pnl.best, units)} />
            <Kpi label="Worst day" value={money(r.cycle_pnl.worst, units)} />
            <Kpi label="Losses beyond the stop" value={r.losses_beyond_stop} />
          </div>
          <h3>By leg</h3><StatsTable rows={r.by_leg} units={units} />
          <h3>By exit reason</h3><StatsTable rows={r.by_exit_reason} units={units} label={words} />
          <h3>By year</h3><StatsTable rows={r.by_year} units={units} />
          {Object.keys(r.not_entered).length > 0 && <p className="small"><strong>Legs not entered:</strong> {counts(r.not_entered)}</p>}
          {Object.keys(r.flags).length > 0 && <p className="small muted">Fill flags: {counts(r.flags)}</p>}
        </section>
      ))}
    </>
  );
}

/** Premium-breakout strategies (spec §12.6). */
function PremiumSection({ report, units }: { report: NonNullable<BacktestMetrics["premium_breakout"]>; units: string }) {
  if ("skipped" in report) return <p className="muted small">Premium-breakout strategies: {String(report.skipped)}.</p>;
  return (
    <>
      {Object.entries(report as Record<string, PremiumReport>).map(([sid, r]) => (
        <section key={sid} className="card bt-section">
          <h2>Premium-breakout report · {sid} <span className="muted small">{r.cycles} days, {r.side_days} side-days, {r.entries} entries, {r.held_overnight} held overnight</span></h2>
          <div className="bt-kpis">
            <Kpi label="Gap entries" value={r.entry_gaps} /><Kpi label="Next-session entries" value={r.entries_next_session} />
            <Kpi label="Stop gaps" value={r.stop_gaps} /><Kpi label="Ambiguous candles" value={r.ambiguous_bars} />
            <Kpi label="Exits on last price" value={r.exits_on_last_price} /><Kpi label="Losses beyond the stop" value={r.losses_beyond_stop} />
          </div>
          <h3>By side</h3><StatsTable rows={r.by_side} units={units} />
          <h3>By days to expiry</h3><StatsTable rows={r.by_days_to_expiry} units={units} />
          <h3>By overnight index gap</h3><StatsTable rows={r.by_overnight_index_gap} units={units} />
          <h3>By exit reason</h3><StatsTable rows={r.by_exit_reason} units={units} label={words} />
          <h3>By year</h3><StatsTable rows={r.by_year} units={units} />
          {Object.keys(r.not_entered).length > 0 && <p className="small"><strong>Sides not traded:</strong> {counts(r.not_entered)}</p>}
        </section>
      ))}
    </>
  );
}

const BY_LABEL: Record<string, string> = {
  strategy: "Strategy", underlying: "Index", direction: "Direction", instrument: "Instrument", structure: "Structure",
  month: "Month", weekday: "Weekday", hour: "Time of day", days_to_expiry: "Days to expiry", exit_reason: "Exit reason",
};

// ---- the results dashboard ----------------------------------------------------------------------------------
function Dashboard({ id, catalogue }: { id: string; catalogue: StrategyInfo[] }) {
  const { data, error } = useApi<BacktestDetail>(`/backtests/${id}`, 5000);
  const [outcome, setOutcome] = useState("TRADE");
  const [group, setGroup] = useState("strategy");
  const trades = useApi<{ trades: BacktestTradeOut[] }>(`/backtests/${id}/trades?outcome=${outcome}`);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  if (data.status === "QUEUED" || data.status === "RUNNING") return <section className="card bt-section"><p className="muted">Run {data.status.toLowerCase()}… the results appear here when it finishes.</p></section>;
  if (data.status === "FAILED") return <section className="card bt-section"><p className="error">Run failed: {data.error}</p></section>;
  const m = data.metrics;
  const units = (m.units as string) ?? "INR";
  const by = m.by ?? {};
  const spot = data.coverage.spot as { days_with_candles: number; days_missing: string[] } | undefined;
  const optCov = data.coverage.option_contract_days as Record<string, number> | undefined;
  const o = m.overall;
  const so = m.stop_overruns;
  const cap = m.capital;
  const sids = (data.params.strategies as string[] | undefined) ?? [];
  const find = (sid: string) => catalogue.find((x) => x.strategy_id === sid);
  const label = (sid: string) => { const s = find(sid); return s ? nameOf(s) : sid; };
  const groups = Object.keys(by);
  const g = groups.includes(group) ? group : groups[0];
  const rejections = m.rejections_by_reason ?? {};
  const notConfirmed = m.strategy_rejections ?? {};

  return (
    <div className="bt-dash">
      <div className="bt-dash-head">
        <h2>Results <span className="muted small">{data.start_date} → {data.end_date} · {data.mode === SPOT ? "spot signal study" : "options P&L"}
          {data.finished_at && ` · finished ${new Date(data.finished_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" })}`}</span></h2>
        <span className="small">{sids.map((sid, i) => <span key={sid}>{i > 0 && ", "}<Link to={strategyHref(find(sid), sid)}>{label(sid)}</Link></span>)}</span>
      </div>
      {data.data?.partial && (
        <p className="warning">
          <strong>Partial data.</strong> {data.start_date} → {data.end_date} was requested, but index candles are stored
          only {data.data.data_from ? `for ${data.data.data_from} → ${data.data.data_to}` : "for none of it"} ({data.data.days_with_data} of {data.data.weekdays_requested} weekdays;
          the rest are listed under Data coverage). Results cover those days only.
        </p>
      )}
      {data.mode === SPOT && <p className="notice"><strong>Spot signal study — not an options P&amp;L backtest.</strong> Results are in index points.</p>}

      <div className="bt-kpis bt-kpis-main">
        <Kpi label="Net P&L" value={money(o?.net_pnl, units)} cls={tone(o?.net_pnl)} sub={m.gross_pnl ? `gross ${money(m.gross_pnl, units)}` : undefined} />
        {m.return_pct !== undefined && <Kpi label="Return" value={pct(m.return_pct)} cls={tone(m.return_pct)} sub={cap?.starting_capital ? `on ${money(cap.starting_capital, "INR")}` : undefined} />}
        {m.end_capital && <Kpi label="End capital" value={money(m.end_capital, "INR")} />}
        <Kpi label="Trades" value={o?.trades ?? 0} sub={`${o?.wins ?? 0} won · ${o?.losses ?? 0} lost · ${m.rejected ?? 0} rejected`} />
        <Kpi label="Win rate" value={pct(o?.win_rate_pct)} />
        <Kpi label="Profit factor" value={o?.profit_factor ?? "—"} />
        <Kpi label="Expectancy" value={money(o?.expectancy, units)} sub={`avg R ${o?.avg_r ?? "—"}`} />
        <Kpi label="Max drawdown" value={money(m.max_drawdown, units)} sub={m.longest_drawdown_days ? `longest ${m.longest_drawdown_days} days under the peak` : undefined} />
      </div>

      <section className="card bt-section">
        <h2>Equity curve <span className="muted small">cumulative net, {units === "INR" ? "₹" : "index points"}</span></h2>
        <EquityCurve points={m.equity_curve ?? []} units={units} />
      </section>

      <div className="bt-facts-grid">
        <Facts title="Trade quality" rows={[
          ["Average win", money(o?.avg_win, units)], ["Average loss", money(o?.avg_loss, units)],
          ["Expectancy per trade", money(o?.expectancy, units)], ["Average R multiple", o?.avg_r ?? "—"],
          ["Gross profit", money(o?.gross_profit, units)], ["Gross loss", money(o?.gross_loss, units)],
          ["Best trade", money(m.best_trade, units)], ["Average holding", m.avg_holding_minutes != null ? `${m.avg_holding_minutes} min` : "—"],
        ]} />
        <Facts title="Risk" rows={[
          ["Max drawdown", <>{money(m.max_drawdown, units)}{m.max_drawdown_from && <span className="muted small"> from {m.max_drawdown_from}</span>}</>],
          ["Drawdown duration", `${m.longest_drawdown_days ?? 0} days (longest)`],
          ["Largest loss", money(m.largest_loss, units)],
          ["Consecutive losses", m.max_consecutive_losses ?? 0], ["Consecutive wins", m.max_consecutive_wins ?? 0],
          ...(so ? [
            ["Stop overruns", so.count],
            ["Overrun worst / average", `${money(so.worst_inr, "INR")} / ${money(so.average_inr, "INR")}`],
            ["Overrun worst / average R", `${so.worst_r} / ${so.average_r ?? "—"}`],
          ] as [string, ReactNode][] : []),
        ]} />
        {cap && <Facts title="Capital" rows={[
          ["Starting capital", money(cap.starting_capital, "INR")], ["End capital", money(m.end_capital, "INR")],
          ["Peak deployed (premium or margin)", money(cap.peak_capital_deployed, "INR")],
          ["Average deployed", money(cap.average_capital_deployed, "INR")],
          ["Peak utilisation", pct(cap.peak_utilization_pct)], ["Average utilisation", pct(cap.average_utilization_pct)],
          ["Days traded", `${m.days_traded ?? 0} of ${m.trading_days ?? 0} trading days`],
        ]} />}
        {m.costs && <Facts title="Costs" rows={[
          ["Gross P&L", money(m.gross_pnl, "INR")],
          ...Object.entries(m.costs).map(([k, v]) => [k === "charges" ? "Charges (total)" : words(k).replace(/^./, (x) => x.toUpperCase()), money(v, "INR")] as [string, ReactNode]),
          ["Net P&L", money(o?.net_pnl, "INR")],
        ]} />}
        {!cap && <Facts title="Activity" rows={[["Days traded", `${m.days_traded ?? 0} of ${m.trading_days ?? 0} trading days`], ["Signals confirmed", m.signals_confirmed ?? 0]]} />}
      </div>
      {m.costs && <p className="muted small">Spread and slippage are already in the fill prices; charges are brokerage, taxes and fees on the dated schedule.</p>}

      {m.splits && (
        <section className="card bt-section">
          <h2>Train / validation / test <span className="muted small">chronological 60/20/20 split of the trading days (spec §12.3): judge a change on the later parts, not the period it was tuned on</span></h2>
          <StatsTable rows={m.splits} units={units} />
        </section>
      )}

      {groups.length > 0 && (
        <section className="card bt-section">
          <h2>Results by</h2>
          <div className="bt-tabs" role="tablist">
            {groups.map((k) => <button key={k} role="tab" aria-selected={g === k} className={g === k ? "on" : ""} onClick={() => setGroup(k)}>{BY_LABEL[k] ?? words(k)}</button>)}
          </div>
          <StatsTable rows={by[g] ?? {}} units={units} label={g === "exit_reason" || g === "structure" ? words : g === "strategy" ? label : undefined} />
        </section>
      )}

      {m.premium_breakout && <PremiumSection report={m.premium_breakout} units={units} />}
      {m.option_legs && <LegsSection report={m.option_legs} units={units} />}

      {(Object.keys(rejections).length > 0 || Object.keys(notConfirmed).length > 0 || (so?.trades.length ?? 0) > 0) && (
        <section className="card bt-section">
          <h2>Rejections and overruns</h2>
          {Object.keys(rejections).length > 0 && (
            <><h3>Trades rejected, by reason <span className="muted small">risk, liquidity, no data, lot size…</span></h3>
              <div className="bt-chips">{Object.entries(rejections).map(([k, v]) => <span key={k} className="bt-chip">{words(k)} <b>{v}</b></span>)}</div></>
          )}
          {Object.keys(notConfirmed).length > 0 && (
            <><h3>Signals not confirmed, by reason</h3>
              <div className="bt-chips">{Object.entries(notConfirmed).map(([k, v]) => <span key={k} className="bt-chip">{words(k)} <b>{v}</b></span>)}</div></>
          )}
          {so && so.trades.length > 0 && (
            <><h3>Losses beyond the stop <span className="muted small">planned risk vs realised loss</span></h3>
              <table className="compact"><thead><tr><th>Trade</th><th>Planned</th><th>Realised</th></tr></thead><tbody>
                {so.trades.map((t) => <tr key={t.key}><td className="small">{t.key}</td><td>{money(t.planned, "INR")}</td><td>{money(t.realised, "INR")}</td></tr>)}
              </tbody></table></>
          )}
        </section>
      )}

      {m.accounts && Object.keys(m.accounts).length > 0 && (
        <section className="card bt-section">
          <h2>Accounts</h2>
          <table className="compact"><thead><tr><th>Strategy</th><th>Capital</th><th>End capital</th><th>Trades a day</th><th>Gap buffer</th></tr></thead><tbody>
            {Object.entries(m.accounts).map(([sid, a]) => (
              <tr key={sid}><td><Link to={strategyHref(find(sid), sid)}>{label(sid)}</Link></td>
                <td>{money(a.capital_inr, "INR")}</td><td className={tone(String(Number(a.end_capital) - a.capital_inr))}>{money(a.end_capital, "INR")}</td>
                <td>{a.max_trades_per_day}</td><td>{a.gap_buffer_pct_of_stop}% of the stop</td></tr>
            ))}
          </tbody></table>
        </section>
      )}

      <section className="card bt-section">
        <h2>Trades <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="TRADE">Taken</option><option value="REJECTED">Rejected</option>
        </select></h2>
        {trades.data && trades.data.trades.length > 0 && (
          <div className="bt-scroll"><table className="compact">
            <thead><tr><th>Date</th><th>Index</th><th>Strategy</th><th>Side</th><th>Structure</th><th>Entry</th><th>Exit</th>
              <th>Lots</th><th>Risk</th><th>Gross</th><th>Charges</th><th>Net</th><th>R</th><th>Reasons</th></tr></thead>
            <tbody>
              {trades.data.trades.map((t) => (
                <tr key={t.seq}>
                  <td>{t.trading_date}</td><td>{t.underlying}</td><td>{t.strategy_ids.join(" + ")}</td><td>{t.direction}</td>
                  <td className="small">{t.structure ? words(t.structure) : "—"}</td>
                  <td>{istTime(t.entry_ts)}</td>
                  <td>{istTime(t.exit_ts)} <span className="muted small">{t.exit_reason ? words(t.exit_reason) : ""}</span></td>
                  <td>{t.lots ?? "—"}</td><td>{money(t.planned_risk, units)}</td><td>{money(t.gross_pnl, units)}</td>
                  <td>{money(t.charges, units)}</td><td className={tone(t.net_pnl)}>{money(t.net_pnl, units)}</td>
                  <td>{t.r_multiple ?? "—"}</td><td className="small">{t.reasons.map(words).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
        {trades.data && trades.data.trades.length === 0 && <p className="muted small">None.</p>}
      </section>

      <div className="bt-facts-grid">
        <section className="card">
          <h2>Assumptions</h2>
          <ul className="small">{data.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
        </section>
        <section className="card">
          <h2>Data coverage</h2>
          <p className="small">Index days with candles: {spot?.days_with_candles ?? 0}
            {spot && spot.days_missing.length > 0 && <> · missing: {spot.days_missing.join(", ")}</>}</p>
          {optCov && Object.keys(optCov).length > 0 && (
            <p className="small">Option contract-days: {Object.entries(optCov).map(([k, v]) => <span key={k}><Status value={k.toLowerCase()} /> {v} </span>)}</p>
          )}
          <p className="small muted">{String(data.coverage.reconciliation ?? "")}</p>
          <details className="small"><summary className="muted">Versions</summary><pre>{JSON.stringify(data.versions, null, 1)}</pre></details>
          <details className="small"><summary className="muted">Inputs</summary><pre>{JSON.stringify(data.params, null, 1)}</pre></details>
        </section>
      </div>
    </div>
  );
}

// ---- the selected strategy ----------------------------------------------------------------------------------
function StrategyPanel({ s, saved, fallback, paper, run, setRun }: {
  s: StrategyInfo; saved: BacktestConfig | undefined; fallback: BacktestConfig; paper: StrategyAccount | undefined;
  run: string | null; setRun: (id: string | null) => void;
}) {
  const runs = useApi<{ backtests: BacktestSummary[] }>(`/backtests?strategy=${encodeURIComponent(s.strategy_id)}`, 10000);
  return (
    <section className="card bt-panel">
      <div className="bt-panel-head">
        <div>
          <div className="bt-eyebrow">{kindText(s)} · {s.strategy_id}</div>
          <h2>{nameOf(s)}</h2>
          {s.custom?.description && <p className="muted small">{s.custom.description}</p>}
        </div>
        <Link className="bt-about" to={strategyHref(s, s.strategy_id)}>About this strategy →</Link>
      </div>
      <h3>Backtest settings <span className="muted small">this strategy's own, kept between runs</span></h3>
      <ConfigForm s={s} saved={saved} fallback={fallback} paper={paper} onRun={(id) => { setRun(id); runs.reload(); }} />
      <h3>Runs</h3>
      <RunsTable runs={runs.data?.backtests ?? []} open={run} onOpen={(id) => setRun(run === id ? null : id)} />
    </section>
  );
}

// ---- page ---------------------------------------------------------------------------------------------------
export function Backtests() {
  const catalogue = useApi<StrategyCatalogue>("/strategies");
  const cfgs = useApi<{ configs: Record<string, BacktestConfig>; default: BacktestConfig }>("/backtests/configs");
  const settings = useApi<SettingsOut>("/settings");
  const latest = useApi<{ backtests: BacktestSummary[] }>("/backtests?limit=200", 15000);
  const [params, setParams] = useSearchParams();
  const all = useMemo(() => catalogue.data?.strategies ?? [], [catalogue.data]);
  const shown = all.filter((s) => s.backtest_enabled !== false && s.runnable !== false);  // on for backtest (Strategies page)
  const asked = params.get("strategy");
  const sel = shown.find((s) => s.strategy_id === asked) ?? shown[0] ?? null;
  const selId = sel?.strategy_id ?? null;
  const run = params.get("run");
  const paper = accountsOf(settings.data);
  const askedOff = asked && catalogue.data && !shown.some((s) => s.strategy_id === asked) ? all.find((s) => s.strategy_id === asked) : undefined;

  const lastRun = (sid: string) => latest.data?.backtests.find((b) => b.strategies?.includes(sid));
  const pick = (sid: string) => setParams({ strategy: sid });
  const setRun = (id: string | null) => setParams(selId ? (id ? { strategy: selId, run: id } : { strategy: selId }) : {});

  // With no run chosen, open the strategy's latest finished run.
  useEffect(() => {
    if (!selId || run || !latest.data) return;
    const b = latest.data.backtests.find((x) => x.strategies?.includes(selId) && x.status === "DONE");
    if (b) setParams({ strategy: selId, run: b.id }, { replace: true });
  }, [selId, run, latest.data, setParams]);

  return (
    <>
      <h1>Backtest</h1>
      <p className="lead">
        Each strategy that is on for backtest is listed here with its own settings. A run replays it over stored candles
        and simulates its option trades on expired-contract history, with the same setup, charges and rules as paper
        trading. Missing data is reported, never filled in. Switch strategies on or off for backtest
        in <Link to="/strategies">Strategies</Link>.
      </p>
      {catalogue.error && <p className="error">{catalogue.error}</p>}
      {askedOff && <p className="warning"><strong>{nameOf(askedOff)}</strong> is switched off for backtest. Switch it on in <Link to={strategyHref(askedOff, askedOff.strategy_id)}>Strategies</Link> to backtest it.</p>}
      {catalogue.data && shown.length === 0 && <p className="warning">No strategy is on for backtest. Switch one on in <Link to="/strategies">Strategies</Link>.</p>}
      {shown.length > 0 && (
        <div className="bt-layout">
          <nav className="bt-list" aria-label="Strategies on for backtest">
            <div className="bt-list-h">On for backtest <span className="muted">{shown.length}</span></div>
            {shown.map((s) => {
              const b = lastRun(s.strategy_id);
              const u = b?.mode === SPOT ? "pts" : "INR";
              return (
                <button key={s.strategy_id} className={`bt-item ${selId === s.strategy_id ? "on" : ""}`} onClick={() => pick(s.strategy_id)}>
                  <span className="bt-item-name">{nameOf(s)}</span>
                  <span className="bt-item-meta">{s.strategy_id} · {kindText(s)}</span>
                  <span className="bt-item-last">{!b ? "not run yet" : b.status !== "DONE" ? words(b.status)
                    : <>{b.start_date.slice(0, 7)} → {b.end_date.slice(0, 7)} · <span className={tone(b.net_pnl)}>{money(b.net_pnl, u)}</span> · {b.trades ?? 0} trades</>}</span>
                </button>
              );
            })}
          </nav>
          {sel && cfgs.data && (
            <StrategyPanel key={sel.strategy_id} s={sel} saved={cfgs.data.configs[sel.strategy_id]} fallback={cfgs.data.default}
              paper={paper[sel.strategy_id]} run={run} setRun={setRun} />
          )}
        </div>
      )}
      {run && <Dashboard key={run} id={run} catalogue={all} />}
    </>
  );
}

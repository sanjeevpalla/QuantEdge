import { Fragment, useState } from "react";
import { accountsOf, api, DEFAULT_ACCOUNT } from "../lib/api";
import { Link } from "react-router-dom";
import type { AlertOut, LegsOverall, PaperPositionOut, PaperStatus, PremiumCycleOut, SettingsOut, StrategyCatalogue } from "../lib/api";
import { useApi } from "../lib/useApi";
import { useConfirm, useToast } from "../components/Dialogs";
import { Status } from "../components/Status";
import { PaperEngineCard, RiskStateCard } from "../components/TradingControls";

const t = (ts: string | null) =>
  ts ? new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }) : "—";
const inr = (v: string | null | undefined) => (v === null || v === undefined ? "—" : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })}`);
const tone = (v: string | null | undefined) => (v === null || v === undefined ? "" : Number(v) >= 0 ? "notice" : "error");
const words = (s: string | null) => (s ?? "").replaceAll("_", " ").toLowerCase();

function today(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

function Detail({ id, onChanged }: { id: string; onChanged: () => void }) {
  const { data, error, reload } = useApi<PaperPositionOut>(`/paper/positions/${id}`);
  const [msg, setMsg] = useState<string | null>(null);
  const confirm = useConfirm();
  const toast = useToast();
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted small">Loading…</p>;

  async function close() {
    const ok = await confirm({ title: "Close this paper position?", message: "It is closed now at the current bid/ask.", confirmLabel: "Close position", tone: "warning" });
    if (!ok) return;
    try {
      await api(`/paper/positions/${id}/close`, { method: "POST" });
      setMsg(null); reload(); onChanged();
      toast("success", "Paper position closed");
    } catch (e) { setMsg((e as Error).message); }
  }

  return (
    <div className="small">
      <table className="compact">
        <thead><tr><th>Time (IST)</th><th>Order</th><th>Contract</th><th>Side</th><th>Qty</th><th>Fill</th><th>Bid / ask then</th><th>Slippage</th></tr></thead>
        <tbody>
          {data.orders?.map((o) => (
            <tr key={o.id}>
              <td>{t(o.created_at)}</td><td>{o.intent.toLowerCase()} · {words(o.reason)}</td><td>{o.symbol}</td><td>{o.side}</td><td>{o.quantity}</td>
              <td>{o.fill?.price ?? "—"}</td><td>{o.fill ? `${o.fill.bid ?? "—"} / ${o.fill.ask ?? "—"}` : "—"}</td>
              <td>{o.fill ? `${o.fill.slippage_ticks} tick(s)` : ""} {o.fill?.flags.join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.status === "OPEN" && <p><button className="link" onClick={() => void close()}>Close now</button> {msg && <span className="error">{msg}</span>}</p>}
    </div>
  );
}

const STATE_LABEL: Record<string, string> = { WAITING: "waiting", OPEN: "open", DONE: "finished" };

function LegsCycles({ cycles }: { cycles: PremiumCycleOut[] }) {
  return (
    <>
      <h2>Multi-leg strategies</h2>
      <p className="muted small">Each leg's contract and premium at the entry time, the price that enters it (simple momentum), and where it stands. A BTST or STBT cycle stays listed until it closes.</p>
      <table className="compact">
        <thead><tr><th>Day</th><th>Strategy</th><th>Leg</th><th>Expiry</th><th>Contract</th><th>Price then</th><th>Enter at</th><th>State</th><th>Result</th></tr></thead>
        <tbody>
          {cycles.flatMap((c) => {
            const legs = Object.entries(c.sides).filter(([k]) => k.startsWith("L")).sort((a, b) => Number(a[0].slice(1)) - Number(b[0].slice(1)));
            const ov = (c.sides as unknown as Record<string, LegsOverall>).OVERALL;
            if (legs.length === 0) {
              return [<tr key={c.id}><td>{c.trading_date}</td><td>{c.strategy_id}</td><td>—</td><td colSpan={6} className="small">No selection: {c.reasons.map(words).join(", ")}</td></tr>];
            }
            const rows = legs.map(([k, v]) => (
              <tr key={c.id + k}>
                <td>{c.trading_date}</td><td>{c.strategy_id} <span className="muted small">{c.underlying}</span></td>
                <td>{k} <span className={`ol-pos ${v.position === "SELL" ? "sell" : "buy"}`}>{v.position === "SELL" ? "sell" : "buy"} {v.lots} × {v.option_type}</span></td>
                <td>{v.expiry ?? "—"}</td><td className="small">{v.strike ? `${Number(v.strike)} ${v.option_type}` : "—"}</td>
                <td>{v.premium ?? "—"}</td><td>{v.trigger ? Number(v.trigger).toFixed(2) : v.state === "DONE" ? "—" : "entry time"}</td>
                <td><Status value={STATE_LABEL[v.state] ?? v.state.toLowerCase()} /> <span className="small muted">
                  {v.state === "WAITING" ? "waiting" : v.state === "OPEN" ? `${v.position === "SELL" ? "sold" : "bought"} ${v.fill}${v.stop ? ` · stop ${v.stop}` : ""}${v.target ? ` · target ${v.target}` : ""}` : words(v.reason)}</span></td>
                <td className={tone(v.net_pnl)}>{v.net_pnl ? inr(v.net_pnl) : ""}</td>
              </tr>
            ));
            if (ov?.trigger || ov?.exit) {
              rows.push(<tr key={c.id + "ov"}><td /><td /><td className="small">All legs</td><td colSpan={6} className="small muted">
                {ov.trigger ? `combined premium ${ov.premium}, enter all at ${Number(ov.trigger).toFixed(2)}` : ""}
                {ov.exit ? `${ov.trigger ? " · " : ""}${words(ov.exit)} at ${inr(ov.exit_pnl ?? "0")} combined` : ""}</td></tr>);
            }
            return rows;
          })}
        </tbody>
      </table>
    </>
  );
}

/** The strategies switched on for paper trading (Strategies page), each with its own paper account. */
function PaperStrategies() {
  const cat = useApi<StrategyCatalogue>("/strategies", 30_000);
  const settings = useApi<SettingsOut>("/settings", 30_000);
  const accounts = accountsOf(settings.data);
  const on = (cat.data?.strategies ?? []).filter((s) => s.enabled);
  if (cat.error) return <p className="error">{cat.error}</p>;
  if (!cat.data) return null;
  const kindText = (s: (typeof on)[number]) =>
    s.custom?.kind === "option_legs" ? "Options · multi-leg" : s.custom?.kind === "premium_breakout" ? "Options · premium breakout" : s.custom ? "Index · built" : "Index · book";
  return (
    <>
      <h2>Strategies paper trading <span className="muted small">{on.length}</span></h2>
      {on.length === 0 ? (
        <p className="muted small">No strategy is on for paper trading. Switch one on in <Link to="/strategies">Strategies</Link>.</p>
      ) : (
        <table className="compact">
          <thead><tr><th>Strategy</th><th>Type</th><th>Capital</th><th>Trades / day</th><th>Gap buffer</th><th /></tr></thead>
          <tbody>
            {on.map((s) => {
              const a = accounts[s.strategy_id] ?? DEFAULT_ACCOUNT;
              return (
                <tr key={s.strategy_id}>
                  <td>{s.name}{s.custom && <span className="muted small"> · v{s.custom.version}</span>} <span className="muted small">{s.strategy_id}</span></td>
                  <td className="small">{kindText(s)}</td>
                  <td>{inr(String(a.capital_inr))}</td><td>{a.max_trades_per_day}</td><td>{a.gap_buffer_pct_of_stop}% of stop</td>
                  <td><Link className="small" to={s.custom?.kind && s.custom.kind !== "signal" ? "/strategies?type=options" : "/strategies"}>Manage</Link></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

function Cycles({ day }: { day: string }) {
  const { data, error } = useApi<{ cycles: PremiumCycleOut[] }>(`/paper/cycles?date=${day}`, 5_000);
  const all = data?.cycles ?? [];
  if (error) return <p className="error">{error}</p>;
  if (!data || all.length === 0) return null;
  const legs = all.filter((c) => c.kind === "option_legs");
  const cycles = all.filter((c) => c.kind !== "option_legs");
  return (
    <>
      {legs.length > 0 && <LegsCycles cycles={legs} />}
      {cycles.length > 0 && <>
      <h2>Premium breakout</h2>
      <p className="muted small">Contracts frozen at the selection time, the price that triggers a buy, and where each side stands. A cycle held overnight stays listed until it closes.</p>
      <table className="compact">
        <thead><tr><th>Day</th><th>Strategy</th><th>Expiry</th><th>Side</th><th>Contract</th><th>Price then</th><th>Buy at</th><th>State</th><th>Result</th></tr></thead>
        <tbody>
          {cycles.flatMap((c) => {
            const sides = Object.entries(c.sides);
            if (sides.length === 0) {
              return [<tr key={c.id}><td>{c.trading_date}</td><td>{c.strategy_id}</td><td>—</td><td colSpan={6} className="small">No selection: {c.reasons.map(words).join(", ")}</td></tr>];
            }
            return sides.map(([side, v]) => (
              <tr key={c.id + side}>
                <td>{c.trading_date}</td><td>{c.strategy_id} <span className="muted small">{c.underlying}</span></td><td>{c.expiry ?? "—"}</td>
                <td>{side}</td><td className="small">{v.strike ? `${Number(v.strike)} ${side}` : "—"}</td>
                <td>{v.premium ?? "—"}</td><td>{v.trigger ? Number(v.trigger).toFixed(2) : "—"}</td>
                <td><Status value={STATE_LABEL[v.state] ?? v.state.toLowerCase()} /> <span className="small muted">{v.state === "WAITING" ? "waiting for trigger" : v.state === "OPEN" ? `bought ${v.fill} · stop ${v.stop}` : words(v.reason)}</span></td>
                <td className={tone(v.net_pnl)}>{v.net_pnl ? inr(v.net_pnl) : ""}</td>
              </tr>
            ));
          })}
        </tbody>
      </table>
      </>}
    </>
  );
}

export function Paper() {
  const [day, setDay] = useState(today());
  const [open, setOpen] = useState<string | null>(null);
  const status = useApi<PaperStatus>("/paper/status", 10_000);
  const positions = useApi<{ positions: PaperPositionOut[] }>(`/paper/positions?date=${day}`, 5_000);
  const alerts = useApi<{ alerts: AlertOut[] }>(`/alerts?date=${day}&limit=50`, 15_000);
  const rows = positions.data?.positions ?? [];
  const closedNet = rows.filter((p) => p.status === "CLOSED").reduce((s, p) => s + Number(p.net_pnl ?? 0), 0);
  const openMtm = rows.filter((p) => p.status === "OPEN").reduce((s, p) => s + Number(p.unrealized_pnl ?? 0), 0);

  return (
    <>
      <h1>Paper Trading {status.data && <Status value={status.data.mode.toLowerCase()} />}</h1>
      <p className="lead">
        Simulated positions opened by the risk engine on live option quotes. Long options exit when the bid crosses the option stop
        (filled at that bid, not the stop level) or at square-off; the target shown is the 2R premium, for reference only.
        After a 5-minute close beyond a pivot the stop steps behind it and never loosens. Spreads close at square-off. Nothing is sent to a broker.
      </p>
      <div className="grid">
        <PaperEngineCard />
        <RiskStateCard />
      </div>
      <PaperStrategies />
      <Cycles day={day} />
      <h2>Positions</h2>
      <div className="toolbar">
        <label>Date <input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
        <span className="small">Closed net <strong className={tone(String(closedNet))}>{inr(String(closedNet))}</strong> · open (marked at bid/ask) <strong className={tone(String(openMtm))}>{inr(String(openMtm))}</strong></span>
      </div>
      {positions.error && <p className="error">{positions.error}</p>}
      {positions.data && rows.length === 0 && <p className="muted">No paper positions on this date.</p>}
      {rows.length > 0 && (
        <table>
          <thead><tr><th>Opened</th><th>Index</th><th>Strategy</th><th>Structure</th><th>Legs (entry → exit)</th><th>Lots</th>
            <th>Stop / target</th><th>Planned risk</th><th>Status</th><th>P&amp;L</th></tr></thead>
          <tbody>
            {rows.map((p) => (
              <Fragment key={p.id}>
                <tr className="clickable" onClick={() => setOpen(open === p.id ? null : p.id)}>
                  <td>{t(p.opened_at)}</td>
                  <td>{p.underlying} <span className="muted small">{p.direction}</span></td>
                  <td>{p.strategy_ids.join(" + ")}</td>
                  <td className="small">{words(p.structure)}<div className="muted">exp. {p.expiry}</div></td>
                  <td className="small">{p.legs.map((l) => <div key={l.contract_key}>{l.side} {l.strike} {l.option_type} {l.entry} → {l.exit ?? "…"}</div>)}</td>
                  <td>{p.lots} <span className="muted small">({p.quantity})</span></td>
                  <td className="small">{p.stop_premium ?? "—"} / {p.target_premium ?? "—"}
                    {p.trail && p.trail.length > 0 && <div className="muted">trailed {p.trail.length}× · spot stop {p.spot_stop}</div>}</td>
                  <td>{inr(p.planned_risk)}</td>
                  <td>{p.status === "OPEN" ? <Status value="live" /> : <span className="small">{words(p.exit_reason)} {t(p.closed_at)}</span>}
                    {p.flags.length > 0 && <div className="small error">{p.flags.map(words).join(", ")}</div>}</td>
                  <td className={tone(p.status === "OPEN" ? p.unrealized_pnl : p.net_pnl)}>
                    {p.status === "OPEN" ? <>{inr(p.unrealized_pnl)} <div className="muted small">marked {t(p.last_marked_at)}</div></>
                      : <>{inr(p.net_pnl)} <div className="muted small">charges {inr(p.charges)}{p.overrun && Number(p.overrun) > 0 ? ` · overrun ${inr(p.overrun)}` : ""}</div></>}
                  </td>
                </tr>
                {open === p.id && <tr><td colSpan={10}><Detail id={p.id} onChanged={positions.reload} /></td></tr>}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}
      <h2>Alerts</h2>
      {alerts.data && alerts.data.alerts.length === 0 && <p className="muted small">No alerts on this date.</p>}
      {alerts.data && alerts.data.alerts.length > 0 && (
        <table className="compact">
          <thead><tr><th>Time</th><th>Kind</th><th>Telegram</th><th>Message</th></tr></thead>
          <tbody>
            {alerts.data.alerts.map((a) => (
              <tr key={a.id}>
                <td>{t(a.created_at)}</td><td className="small">{words(a.kind)}</td>
                <td><Status value={a.status.toLowerCase()} />{a.error && <div className="small muted">{a.error}</div>}</td>
                <td className="small" style={{ whiteSpace: "pre-line" }}>{a.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

import { type CSSProperties, type ReactNode, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  accountsOf, api, ApiError, backtestHref, DEFAULT_ACCOUNT, type BacktestStats, type OptionLegsDefinition, type PremiumDefinition, type SettingsOut, type StrategyAccount,
  type StrategyCatalogue, type StrategyInfo,
} from "../lib/api";
import { AccountDialog, accountText } from "../components/AccountDialog";
import { useApi } from "../lib/useApi";
import { useConfirm, useToast } from "../components/Dialogs";
import { FAMILIES, GUIDE, SHARED_EXIT, type Family, type Guide, type Sketch } from "../lib/strategyGuide";

const UP = "#089981";
const DOWN = "#f23645";
const LEVEL: Record<string, string> = { pd: "#475467", pivot: "#8a5a00", ref: "#7a4cc2", day: "#0f7d6e" };

type Side = "all" | "LONG" | "SHORT" | "BOTH";
const SIDE_LABEL: Record<string, string> = { LONG: "Bullish", SHORT: "Bearish", BOTH: "Both" };
const SESSION_LABEL: Record<string, string> = { opening: "Opening", midday: "Midday", late_afternoon: "Late afternoon" };

function errorText(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

function money(x: string | null | undefined, units: string | null | undefined): string {
  if (x == null) return "—";
  const n = Number(x);
  const s = Math.abs(n).toLocaleString("en-IN", { maximumFractionDigits: units === "INR" ? 0 : 1 });
  return `${n < 0 ? "−" : ""}${units === "INR" ? "₹" : ""}${s}${units === "INR" ? "" : " pts"}`;
}

function PatternSketch({ s, title }: { s: Sketch; title: string }) {
  const W = 260, H = 120, padL = 6, padR = 58, padT = 10, padB = 10;
  const prev = s.prev ?? [];
  const all = [...prev, ...s.today];
  const ys = all.flatMap((k) => [k[2], k[3]]).concat((s.levels ?? []).map((l) => l.y));
  if (s.band) ys.push(s.band.lo, s.band.hi);
  const lo = Math.min(...ys) - 2, hi = Math.max(...ys) + 2;
  const y = (v: number) => padT + (hi - v) / (hi - lo) * (H - padT - padB);
  const gap = prev.length ? 1 : 0;
  const slots = all.length + gap;
  const step = (W - padL - padR) / slots;
  const bw = Math.max(4, step * 0.56);
  const x = (i: number) => padL + step * (i + (i >= prev.length ? gap : 0)) + step / 2;
  const entryIdx = prev.length + s.entry;
  const ek = all[entryIdx];
  const ex = x(entryIdx);
  const long = s.side === "long";
  const markY = long ? y(ek[3]) + 6 : y(ek[2]) - 6;
  const tri = long ? `${ex},${markY} ${ex - 5},${markY + 8} ${ex + 5},${markY + 8}` : `${ex},${markY} ${ex - 5},${markY - 8} ${ex + 5},${markY - 8}`;
  return (
    <svg className="sg-sketch" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Schematic: ${title}`}>
      {s.band && (
        <g>
          <rect x={padL} width={W - padL - padR} y={y(s.band.hi)} height={y(s.band.lo) - y(s.band.hi)}
                fill={s.band.virgin ? "#f3e8ff" : "#e8f0fc"} stroke={s.band.virgin ? "#7a4cc2" : "#1f5fbf"} strokeOpacity={0.35} />
          <text x={W - padR + 4} y={(y(s.band.hi) + y(s.band.lo)) / 2 + 3} className="sg-lbl" fill={s.band.virgin ? "#7a4cc2" : "#1f5fbf"}>{s.band.label}</text>
        </g>
      )}
      {prev.length > 0 && (
        <g>
          <line x1={x(prev.length - 1) + step * 0.95} x2={x(prev.length - 1) + step * 0.95} y1={padT - 6} y2={H - 2} stroke="#c3c8d2" strokeDasharray="2 3" />
          <text x={padL} y={H - 1} className="sg-lbl muted-fill">prev day</text>
        </g>
      )}
      {(s.levels ?? []).map((l) => (
        <g key={l.label}>
          <line x1={padL} x2={W - padR} y1={y(l.y)} y2={y(l.y)} stroke={LEVEL[l.kind]} strokeWidth={1.2}
                strokeDasharray={l.kind === "pivot" ? "1 3" : "5 3"} />
          <text x={W - padR + 4} y={y(l.y) + 3} className="sg-lbl" fill={LEVEL[l.kind]}>{l.label}</text>
        </g>
      ))}
      {all.map((k, i) => {
        const [o, c, h, l] = k;
        const color = c >= o ? UP : DOWN;
        const faded = i < prev.length;
        const top = y(Math.max(o, c)), bot = y(Math.min(o, c));
        return (
          <g key={i} opacity={faded ? 0.4 : 1}>
            <line x1={x(i)} x2={x(i)} y1={y(h)} y2={y(l)} stroke={color} strokeWidth={1.2} />
            <rect x={x(i) - bw / 2} y={top} width={bw} height={Math.max(1.2, bot - top)} fill={color} rx={1} />
          </g>
        );
      })}
      <polygon points={tri} fill="#2962ff" />
      <line x1={ex + bw / 2 + 1} x2={W - padR} y1={y(ek[1])} y2={y(ek[1])} stroke="#2962ff" strokeWidth={1} strokeOpacity={0.6} />
      <text x={W - padR + 4} y={y(ek[1]) + 3} className="sg-lbl" fill="#2962ff">{long ? "Buy" : "Sell"}</text>
    </svg>
  );
}

type Fam = Family | "custom";
const FAMILY_ORDER: Fam[] = ["custom", "opening", "levels", "candle1", "daypattern"];
const FAM_LABEL: Record<Fam, string> = { ...FAMILIES, custom: "My strategies" };
const famOf = (s: StrategyInfo): Fam | undefined => (s.custom ? "custom" : GUIDE[s.strategy_id]?.family);
const FAMILY_INFO: Record<Fam, { color: string; icon: string; blurb: string }> = {
  custom: { color: "#c11574", icon: "✎", blurb: "Strategies you built with the strategy builder. They run, backtest and paper trade like the book strategies." },
  opening: { color: "#1f5fbf", icon: "☀", blurb: "Decided by the first candle(s) against yesterday's high/low and the opening gap." },
  levels: { color: "#0f7d6e", icon: "▤", blurb: "Reactions to and breakouts of today's CPR, virgin CPRs and gap borders." },
  candle1: { color: "#7a4cc2", icon: "①", blurb: "Retests and breakouts of a big first candle's high or low, any time of day." },
  daypattern: { color: "#b45309", icon: "⋀", blurb: "M and W reversals at a retest of the day's high or low." },
};

/** A plain read of the latest backtest; small samples are called out rather than ranked. */
function edgeOf(bt: BacktestStats | null): { label: string; tone: string; title: string } {
  if (!bt || !bt.trades) return { label: "No trades", tone: "none", title: "No trades in the latest backtest" };
  const pf = bt.profit_factor == null ? (Number(bt.net_pnl) > 0 ? Infinity : 0) : Number(bt.profit_factor);
  const sample = `${bt.trades} trade${bt.trades === 1 ? "" : "s"}`;
  if (bt.trades < 10) return { label: `Small sample · ${sample}`, tone: "small", title: "Fewer than 10 trades: too few to judge" };
  if (pf >= 1.2) return { label: "Positive edge", tone: "pos", title: `Profit factor ${bt.profit_factor ?? "∞"} over ${sample}` };
  if (pf >= 1) return { label: "Break-even", tone: "flat", title: `Profit factor ${bt.profit_factor} over ${sample}` };
  return { label: "Negative edge", tone: "neg", title: `Profit factor ${bt.profit_factor ?? "0"} over ${sample}` };
}

function SideBadge({ d }: { d: string }) {
  return <span className={`sg-side ${d.toLowerCase()}`}>{d === "LONG" ? "▲ " : d === "SHORT" ? "▼ " : "⇅ "}{SIDE_LABEL[d] ?? d}</span>;
}

function Toggle({ on, label, onChange, busy, locked }: { on: boolean; label: string; onChange: () => void; busy: boolean; locked?: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={busy || Boolean(locked)} title={locked}
            className={`sg-switch${on ? " on" : ""}`} onClick={(e) => { e.stopPropagation(); onChange(); }}>
      <span />
    </button>
  );
}

const pfNum = (bt: BacktestStats | null) =>
  !bt || !bt.trades ? null : bt.profit_factor == null ? (Number(bt.net_pnl) > 0 ? Infinity : 0) : Number(bt.profit_factor);

function StatLine({ bt, merged, units }: { bt: BacktestStats | null; merged: number; units: string | null | undefined }) {
  if (!bt) {
    return <p className="sg-stat-empty">{merged ? `Backtest: only in ${merged} merged trade${merged === 1 ? "" : "s"}` : "No backtest trades yet"}</p>;
  }
  const net = Number(bt.net_pnl ?? 0);
  const win = bt.win_rate_pct != null ? Number(bt.win_rate_pct) : null;
  return (
    <div className="sg-stats">
      <div><span>Trades</span><b>{bt.trades}</b></div>
      <div>
        <span>Win rate</span><b>{win != null ? `${win.toFixed(0)}%` : "—"}</b>
        {win != null && <i className="sg-winbar"><i style={{ width: `${Math.min(100, win)}%` }} /></i>}
      </div>
      <div><span>Net</span><b className={net > 0 ? "pos" : net < 0 ? "neg" : ""}>{money(bt.net_pnl, units)}</b></div>
      <div><span>PF</span><b className={(pfNum(bt) ?? 0) >= 1.2 ? "pos" : (pfNum(bt) ?? 0) < 1 ? "neg" : ""}>{bt.profit_factor ?? "—"}</b></div>
    </div>
  );
}

function fmtParam(v: unknown): string {
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}

function Metric({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return <div className="sg-metric"><span>{label}</span><b className={tone}>{value}</b></div>;
}

function Performance({ s, cat }: { s: StrategyInfo; cat: StrategyCatalogue }) {
  const bt = cat.latest_backtest;
  const b = s.backtest;
  const net = Number(b?.net_pnl ?? 0);
  const edge = edgeOf(b);
  return (
    <>
      <div className="sg-sec-h">
        <h3>Latest backtest</h3>
        {bt && <span className="muted small">{bt.start_date} → {bt.end_date} · {(bt.underlyings ?? []).join(", ")}</span>}
      </div>
      {!bt ? <p className="muted small">No finished backtest yet.</p> : !b ? (
        <p className="muted small">{s.backtest_merged_trades ? `Only in ${s.backtest_merged_trades} trade(s) merged with other strategies.` : "No trades in this run."}</p>
      ) : (
        <>
          <span className={`sg-edge ${edge.tone}`} title={edge.title}>{edge.label}</span>
          <div className="sg-metrics">
            <Metric label="Trades" value={b.trades} />
            <Metric label="Win rate" value={b.win_rate_pct != null ? `${Number(b.win_rate_pct).toFixed(0)}%` : "—"} />
            <Metric label="Net P&L" value={money(b.net_pnl, bt.units)} tone={net > 0 ? "pos" : net < 0 ? "neg" : ""} />
            <Metric label="Profit factor" value={b.profit_factor ?? "—"} />
            <Metric label="Avg win" value={money(b.avg_win, bt.units)} tone="pos" />
            <Metric label="Avg loss" value={money(b.avg_loss, bt.units)} tone="neg" />
            <Metric label="Expectancy" value={money(b.expectancy, bt.units)} />
            <Metric label="Avg R" value={b.avg_r ? `${b.avg_r}R` : "—"} />
          </div>
          {s.backtest_merged_trades > 0 && <p className="muted small">Plus {s.backtest_merged_trades} trade(s) merged with other strategies.</p>}
        </>
      )}
      <Link className="sg-link" to={backtestHref(s.strategy_id)}>Backtest this strategy →</Link>

      <div className="sg-sec-h"><h3>Signals</h3><span className="muted small">last {cat.signal_stats_days} days{s.signals.last_date && ` · latest ${s.signals.last_date}`}</span></div>
      <div className="sg-metrics three">
        <Metric label="Confirmed" value={s.signals.confirmed} tone="pos" />
        <Metric label="Rejected" value={s.signals.rejected} tone="neg" />
        <Metric label="Research" value={s.signals.research} />
      </div>
      <Link className="sg-link" to="/signals">Open Signals →</Link>
    </>
  );
}

type Tab = "overview" | "rules" | "performance";
const TABS: [Tab, string][] = [["overview", "Overview"], ["rules", "Rules"], ["performance", "Performance"]];
/** The strategy's own paper account (spec v1.11), with an edit button. */
function AccountRow({ account, saved, onEdit, busy }: { account: StrategyAccount; saved: boolean; onEdit: () => void; busy: boolean }) {
  return (
    <div className="sg-account">
      <b>Paper account</b>
      <span className="muted">{saved ? accountText(account) : "set when you switch it on"}</span>
      <button type="button" className="sg-act" onClick={onEdit} disabled={busy}>{saved ? "Edit" : "Set up"}</button>
    </div>
  );
}

const backtestOn = (s: StrategyInfo) => s.backtest_enabled !== false;

function DetailShell({ s, fam, meta, tab, setTab, onToggle, onBacktest, busy, actions, account, children }: {
  s: StrategyInfo; fam: Fam; meta: string; tab: Tab; setTab: (t: Tab) => void; onToggle: () => void; onBacktest: () => void;
  busy: boolean; actions?: ReactNode; account?: ReactNode; children: ReactNode;
}) {
  const info = FAMILY_INFO[fam];
  return (
    <aside className="sg-detail" aria-label={`${s.name} details`} style={{ "--fam": info.color } as CSSProperties}>
      <div className="sg-detail-top">
        <div className="sg-detail-title">
          <span className="sg-fam-icon" aria-hidden>{info.icon}</span>
          <div>
            <div className="sg-eyebrow">{FAM_LABEL[fam]} · {meta}</div>
            <h2>{s.name}</h2>
            {s.custom && <div className="sg-version">Version {s.custom.version}</div>}
          </div>
        </div>
        <div className="sg-chips"><SideBadge d={s.direction} />{s.enabled ? <span className="sg-state on">● Paper trading</span> : <span className="sg-state">○ Not paper trading</span>}</div>
        <div className="sg-onrow">
          <div className="sg-onpair">
            <span className="sg-sw">
              <Toggle on={backtestOn(s)} busy={busy} label={`Backtest ${s.name}`} onChange={onBacktest} />
              <b>Backtest</b><span className="muted">{backtestOn(s) ? <>listed on the <Link to={backtestHref(s.strategy_id)}>Backtest page →</Link></> : "off"}</span>
            </span>
            <span className="sg-sw">
              <Toggle on={s.enabled} busy={busy} label={`Paper trade ${s.name}`} onChange={onToggle} locked={lockedText(s)} />
              <b>Paper trading</b><span className="muted">{s.runnable === false ? "cannot be paper traded" : s.enabled ? "trading in its own paper account" : "off"}</span>
            </span>
          </div>
          {actions}
        </div>
        {account}
        <div className="sg-tabs" role="tablist">
          {TABS.map(([t, label]) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{label}</button>
          ))}
        </div>
      </div>
      <div className="sg-detail-body">{children}</div>
    </aside>
  );
}

const lockedText = (s: StrategyInfo) =>
  s.runnable === false && !s.enabled ? "This strategy kind cannot be paper traded" : undefined;

const legsOf = (s: StrategyInfo): OptionLegsDefinition | null =>
  s.custom?.kind === "option_legs" ? (s.custom.definition as OptionLegsDefinition) : null;

const LEG_TYPE: Record<OptionLegsDefinition["strategy_type"], string> = { INTRADAY: "Intraday", BTST: "BTST", STBT: "STBT" };
const legsTime = (l: OptionLegsDefinition) =>
  `${LEG_TYPE[l.strategy_type]} · ${l.entry_time.slice(0, 5)} in, ${l.exit_time.slice(0, 5)} out${l.strategy_type === "INTRADAY" ? "" : " next day"}`;

const premiumOf = (s: StrategyInfo): PremiumDefinition | null =>
  s.custom?.kind === "premium_breakout" ? (s.custom.definition as PremiumDefinition) : null;

const holdingText = (p: PremiumDefinition) =>
  p.policy.holding === "OVERNIGHT" ? `overnight, out ${p.policy.exit_next_day_at.slice(0, 5)} next day` : `intraday${p.policy.square_off ? `, out ${p.policy.square_off.slice(0, 5)}` : ""}`;

function CustomDetail({ s, cat, onToggle, onBacktest, busy, onDelete, tab, setTab, account }: {
  s: StrategyInfo; cat: StrategyCatalogue; onToggle: () => void; onBacktest: () => void; busy: boolean; onDelete: () => void; tab: Tab; setTab: (t: Tab) => void;
  account: ReactNode;
}) {
  const c = s.custom!;
  const w = c.window;
  const pd = premiumOf(s);
  const ld = legsOf(s);
  return (
    <DetailShell s={s} fam="custom" meta={`${s.strategy_id} · saved ${s.approved_at}`} tab={tab} setTab={setTab}
                 onToggle={onToggle} onBacktest={onBacktest} busy={busy} account={account}
                 actions={<span className="sg-actions">
                   <Link className="sg-act" to={`/strategies/${s.strategy_id}/edit`}>
                     <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-4-4L4 16v4z" /><path d="M13.5 6.5l4 4" /></svg>Edit
                   </Link>
                   <button type="button" className="sg-act del" onClick={onDelete} disabled={busy}>
                     <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16" /><path d="M10 11v6M14 11v6" /><path d="M6 7l1 13h10l1-13" /><path d="M9 7V4h6v3" /></svg>Delete
                   </button>
                 </span>}>
      {pd && tab === "overview" && (
        <>
          <p className="sg-lead">{c.description || "Option premium breakout."}</p>
          <div className="sb-rules">
            <span className="sb-rules-h">How it trades</span>
            <ul>{c.summary.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </div>
          <div className="sg-facts">
            <Metric label="Pick" value={`${pd.selection_time.slice(0, 5)} · ₹${pd.premium_min}–${pd.premium_max}`} />
            <Metric label="Holding" value={pd.policy.holding === "OVERNIGHT" ? "Overnight" : "Intraday"} />
            <Metric label="Size" value={pd.policy.sizing === "FIXED_LOTS" ? `${pd.policy.lots} lot${pd.policy.lots > 1 ? "s" : ""}` : `₹${pd.policy.risk_budget_inr?.toLocaleString("en-IN")} risk`} />
          </div>
        </>
      )}
      {pd && tab === "rules" && (
        <dl className="sg-dl">
          <dt>Selection</dt><dd>{c.summary[0]}.</dd>
          <dt>Entry</dt><dd>{c.summary[1]}; filled at the ask.</dd>
          <dt>Stop</dt><dd>{c.summary[2]}. Sold at the bid; a gap below the stop fills at the next bid.</dd>
          <dt>Exit</dt><dd>{c.policy ? c.policy.charAt(0).toUpperCase() + c.policy.slice(1) : holdingText(pd)}. No profit target.</dd>
          <dt>Allowance</dt><dd>Its own trade limit: it does not use up the daily limit of the other strategies.</dd>
        </dl>
      )}
      {ld && tab === "overview" && (
        <>
          <p className="sg-lead">{c.description || "Multi-leg option strategy."}</p>
          <div className="sb-rules">
            <span className="sb-rules-h">How it trades</span>
            <ul>{c.summary.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </div>
          <div className="sg-facts">
            <Metric label="Type" value={LEG_TYPE[ld.strategy_type]} />
            <Metric label="Legs" value={ld.legs.length} />
            <Metric label="Time" value={`${ld.entry_time.slice(0, 5)}–${ld.exit_time.slice(0, 5)}`} />
          </div>
        </>
      )}
      {ld && tab === "rules" && (
        <dl className="sg-dl">
          <dt>When</dt><dd>{c.summary[0]}.</dd>
          {c.summary.slice(1).flatMap((x, i) => [<dt key={`t${i}`}>{x.split(":")[0]}</dt>, <dd key={`d${i}`}>{x.slice(x.indexOf(":") + 1).trim()}.</dd>])}
        </dl>
      )}
      {!pd && !ld && tab === "overview" && (
        <>
          <p className="sg-lead">{c.description || "Your own strategy."}</p>
          <div className="sb-rules">
            <span className="sb-rules-h">{s.direction === "LONG" ? "Buy" : "Sell"} when all of these hold at a candle close</span>
            <ul>{c.summary.map((x, i) => <li key={i}>{x}</li>)}</ul>
          </div>
          <div className="sg-facts">
            <Metric label="Window" value={w ? `${w.start.slice(0, 5)}–${w.end.slice(0, 5)}` : "until 15:00"} />
            <Metric label="Signals / day" value={c.max_signals_per_day ?? 1} />
            <Metric label="Option trade" value={c.option_trade === "Settings defaults" ? "Settings" : "Own plan"} />
          </div>
        </>
      )}
      {!pd && !ld && tab === "rules" && (
        <dl className="sg-dl">
          <dt>Entry</dt><dd>Close of the first candle where every condition holds.</dd>
          <dt>Stop</dt><dd>{c.stop}, plus the 0.03% buffer (at most 0.60% from entry).</dd>
          <dt>Exit</dt><dd>{SHARED_EXIT}</dd>
          <dt>Option trade</dt><dd>{c.option_trade === "Settings defaults" ? "Settings defaults (Settings → Options)" : c.option_trade.charAt(0).toUpperCase() + c.option_trade.slice(1)}</dd>
          <dt>When</dt><dd>{w ? `Candle closes ${w.start.slice(0, 5)}–${w.end.slice(0, 5)}` : "Until 15:00"}; up to {c.max_signals_per_day ?? 1} signal{(c.max_signals_per_day ?? 1) > 1 ? "s" : ""} a day.</dd>
          <dt>Cross-index</dt><dd>{s.cross_index === "OFF" ? "off" : s.cross_index.replaceAll("_", " ").toLowerCase()}</dd>
        </dl>
      )}
      {tab === "performance" && <Performance s={s} cat={cat} />}
    </DetailShell>
  );
}

function Detail({ s, g, cat, onToggle, onBacktest, busy, tab, setTab, account }: {
  s: StrategyInfo; g: Guide; cat: StrategyCatalogue; onToggle: () => void; onBacktest: () => void; busy: boolean; tab: Tab; setTab: (t: Tab) => void;
  account: ReactNode;
}) {
  return (
    <DetailShell s={s} fam={g.family} meta={`rule v${s.version} · book p. ${s.source_pages}`} tab={tab} setTab={setTab}
                 onToggle={onToggle} onBacktest={onBacktest} busy={busy} account={account}>
      {tab === "overview" && (
        <>
          <div className="sg-sketch-wrap"><PatternSketch s={g.sketch} title={s.name} /></div>
          <p className="sg-lead">{g.idea}</p>
          <div className="sg-facts">
            <Metric label="Window" value={s.allowed_sessions ? s.allowed_sessions.map((x) => SESSION_LABEL[x] ?? x).join(" + ") : "until 15:00"} />
            <Metric label="Cross-index" value={s.cross_index.replaceAll("_", " ").toLowerCase()} />
            <Metric label="Edge" value={edgeOf(s.backtest).label} tone={edgeOf(s.backtest).tone} />
          </div>
          <h3>Setup</h3>
          <ul className="sg-list">{g.setup.map((x) => <li key={x}>{x}</li>)}</ul>
        </>
      )}
      {tab === "rules" && (
        <>
          <dl className="sg-dl">
            <dt>Entry</dt><dd>{g.trigger}</dd>
            <dt>Stop</dt><dd>{g.stop}</dd>
            <dt>Exit</dt><dd>{SHARED_EXIT}</dd>
            <dt>When</dt><dd>{g.window}{s.allowed_sessions ? ` Sessions: ${s.allowed_sessions.map((x) => SESSION_LABEL[x] ?? x).join(", ")}.` : ""}</dd>
            <dt>Cross-index</dt><dd>{s.cross_index.replaceAll("_", " ").toLowerCase()}</dd>
            <dt>Levels</dt><dd>{s.required_levels.map((l) => l.replaceAll("_", " ").toLowerCase()).join(", ")}</dd>
          </dl>
          {g.notes && <><h3>Notes</h3><ul className="sg-list">{g.notes.map((x) => <li key={x}>{x}</li>)}</ul></>}
          <div className="sg-sec-h"><h3>Parameters</h3><span className="muted small">approved {s.approved_at}</span></div>
          <div className="sg-params">
            {Object.entries(s.params).map(([k, v]) => (
              <div key={k}><span>{k.replaceAll("_", " ")}</span><code>{fmtParam(v)}</code></div>
            ))}
          </div>
          <p className="muted small">Plus the shared rulebook values (stop buffer 0.03%, max stop 0.60%, 2R target, pivot trailing). Change them in Settings.</p>
        </>
      )}
      {tab === "performance" && <Performance s={s} cat={cat} />}
    </DetailShell>
  );
}

// ---- market tabs: Equity, and Derivatives with Index, Options and Futures
type Market = "equity" | "derivatives";
type DerivType = "index" | "options" | "futures";
/** Where a strategy is listed. The 15 book strategies and index-condition strategies trade index signals: Index.
 * Premium-breakout and multi-leg strategies pick option contracts themselves: Options. No equity or futures
 * strategy kind exists yet. */
const placeOf = (s: StrategyInfo): [Market, DerivType | null] => {
  const k = s.custom?.kind;
  if (k === "premium_breakout" || k === "option_legs") return ["derivatives", "options"];
  return ["derivatives", "index"];
};
const DERIV_TABS: [DerivType, string, string][] = [
  ["index", "Index", "Signals on the index's 5-minute candles, traded as options"],
  ["options", "Options", "Contracts picked by strike or premium, one or more legs"],
  ["futures", "Futures", "Index futures · coming later"],
];
const NEW_URL: Record<string, string> = {
  equity: "/strategies/new?market=equity", index: "/strategies/new", options: "/strategies/new?kind=legs",
  futures: "/strategies/new?market=futures",
};
const NEW_TEXT: Record<string, string> = {
  index: "Combine price, levels, indicators and candle patterns. Test it on a day, then backtest and paper trade it.",
  options: "Buy or sell calls and puts in one or more legs: straddles, condors, BTST 9:20. Backtest and paper trade it.",
};
const EMPTY_TEXT: Record<string, [string, string]> = {
  equity: ["No equity strategies yet", "Strategies that buy and sell NSE stocks in paper and backtest are planned. The builder page is a preview."],
  futures: ["No futures strategies yet", "Index futures strategies are planned. The builder page is a preview."],
};

const SEARCH_ICON = (
  <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="6.5" /><path d="M20 20l-4.2-4.2" /></svg>
);

export function Strategies() {
  const cat = useApi<StrategyCatalogue>("/strategies");
  const [params, setParams] = useSearchParams();
  const market: Market = params.get("market") === "equity" ? "equity" : "derivatives";
  const dtype: DerivType = (["options", "futures"] as const).find((x) => x === params.get("type")) ?? "index";
  const place = market === "equity" ? "equity" : dtype;
  const go = (m: Market, t?: DerivType) => setParams(m === "equity" ? { market: "equity" } : t && t !== "index" ? { type: t } : {});
  const inPlace = (s: StrategyInfo, m: Market = market, t: DerivType = dtype) => {
    const [sm, st] = placeOf(s);
    return sm === m && (m === "equity" || st === t);
  };
  const [side, setSide] = useState<Side>("all");
  const [family, setFamily] = useState<Fam | "all">("all");
  const nav = useNavigate();
  const [onlyOn, setOnlyOn] = useState(false);
  const [q, setQ] = useState("");
  // A link from the Backtest page names the strategy (?sel=ID); otherwise the last one looked at.
  const [sel, setSelState] = useState<string>(() => params.get("sel") ?? localStorage.getItem("qe.strategies.sel") ?? "S01");
  const setSel = (id: string) => { setSelState(id); localStorage.setItem("qe.strategies.sel", id); };
  const [tab, setTabState] = useState<Tab>(() => (localStorage.getItem("qe.strategies.tab") as Tab) || "overview");
  const setTab = (t: Tab) => { setTabState(t); localStorage.setItem("qe.strategies.tab", t); };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const confirm = useConfirm();
  const toast = useToast();
  const settings = useApi<SettingsOut>("/settings");
  const accounts = accountsOf(settings.data);
  const [ask, setAsk] = useState<{ s: StrategyInfo; enabling: boolean } | null>(null);

  const label = (s: StrategyInfo) => `${s.name}${s.custom ? `, version ${s.custom.version}` : ""}`;

  async function saveAccount(s: StrategyInfo, enabling: boolean, a: StrategyAccount) {
    if (!cat.data) return;
    const enabled = cat.data.strategies.filter((x) => x.enabled).map((x) => x.strategy_id);
    const next = enabling ? [...enabled, s.strategy_id] : enabled;
    setBusy(true);
    try {
      await api("/settings/strategies", { method: "PUT", body: { values: { enabled: next, accounts: { ...accounts, [s.strategy_id]: a } }, confirm: true } });
      setError(null);
      cat.reload();
      settings.reload();
      toast("success", enabling ? `${s.name} enabled for paper trading` : "Paper account saved", accountText(a));
    } catch (e) { setError(errorText(e)); toast("error", "Could not save", errorText(e)); } finally { setBusy(false); }
  }

  const accountRow = (s: StrategyInfo) => (
    <AccountRow account={accounts[s.strategy_id] ?? DEFAULT_ACCOUNT} saved={!!accounts[s.strategy_id]} busy={busy}
                onEdit={() => setAsk({ s, enabling: false })} />
  );

  const list = useMemo(() => (cat.data?.strategies ?? []).filter((s) => {
    const g = GUIDE[s.strategy_id];
    if (!inPlace(s)) return false;
    if (side !== "all" && s.direction !== side) return false;
    if (family !== "all" && famOf(s) !== family) return false;
    if (onlyOn && !s.enabled) return false;
    const text = `${s.strategy_id} ${s.name} ${g?.idea ?? ""} ${s.custom ? `${s.custom.description} ${s.custom.summary.join(" ")}` : ""}`.toLowerCase();
    return !q || text.includes(q.toLowerCase());
  }), [cat.data, side, family, onlyOn, q, market, dtype]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function toggle(s: StrategyInfo) {
    if (!cat.data) return;
    if (!s.enabled) { setAsk({ s, enabling: true }); return; }  // switching on asks for its paper account
    const next = cat.data.strategies.filter((x) => x.enabled && x.strategy_id !== s.strategy_id).map((x) => x.strategy_id);
    const ok = await confirm({
      title: `Disable ${label(s)}?`,
      message: "It stops paper trading. Its backtest switch is separate and stays as it is. Its paper account and history are kept.",
      confirmLabel: "Disable", tone: "warning",
    });
    if (!ok) return;
    setBusy(true);
    try {
      await api("/settings/strategies", { method: "PUT", body: { values: { enabled: next }, confirm: true } });
      setError(null);
      cat.reload();
      toast("success", `${s.name} disabled`);
    } catch (e) { setError(errorText(e)); toast("error", "Could not change the strategy", errorText(e)); } finally { setBusy(false); }
  }

  async function toggleBacktest(s: StrategyInfo) {
    if (!cat.data) return;
    const off = new Set(cat.data.strategies.filter((x) => !backtestOn(x)).map((x) => x.strategy_id));
    if (backtestOn(s)) off.add(s.strategy_id); else off.delete(s.strategy_id);
    setBusy(true);
    try {
      await api("/settings/strategies", { method: "PUT", body: { values: { backtest_disabled: [...off].sort() }, confirm: true } });
      setError(null);
      cat.reload();
      toast("success", backtestOn(s) ? `${s.name} off for backtest` : `${s.name} on for backtest`,
            backtestOn(s) ? "It no longer shows on the Backtest page." : "It now shows on the Backtest page.");
    } catch (e) { setError(errorText(e)); toast("error", "Could not change the strategy", errorText(e)); } finally { setBusy(false); }
  }

  async function remove(s: StrategyInfo) {
    const ok = await confirm({
      title: `Delete ${s.name}, version ${s.custom?.version ?? 1}?`,
      message: "This version is switched off and removed from the list. Its other versions stay, and its past signals, trades and backtests are kept.",
      confirmLabel: "Delete version", tone: "danger",
    });
    if (!ok) return;
    setBusy(true);
    try {
      await api(`/custom-strategies/${s.strategy_id}`, { method: "DELETE" });
      setError(null);
      cat.reload();
      toast("success", `${s.name} version ${s.custom?.version ?? 1} deleted`);
    } catch (e) { setError(errorText(e)); toast("error", "Could not delete the strategy", errorText(e)); } finally { setBusy(false); }
  }

  const d = cat.data;
  // The right panel always describes a strategy: the chosen one if it is still shown, else the first shown.
  const selected = list.find((s) => s.strategy_id === sel) ?? list[0] ?? null;
  const here = (d?.strategies ?? []).filter((s) => inPlace(s));  // this tab's strategies, before the filters
  const total = here.length;
  const onCount = here.filter((s) => s.enabled).length;
  const bt = d?.latest_backtest;
  const conf = here.reduce((a, s) => a + s.signals.confirmed, 0);
  const best = here.filter((s) => (s.backtest?.trades ?? 0) >= 10)
    .sort((a, b) => (pfNum(b.backtest) ?? 0) - (pfNum(a.backtest) ?? 0))[0];
  const famCount = (f: Fam) => here.filter((s) => famOf(s) === f).length;
  const tabCount = (m: Market, t?: DerivType) => (d?.strategies ?? []).filter((s) => inPlace(s, m, t ?? "index")).length;
  const fams = FAMILY_ORDER.filter((f) => famCount(f) > 0 || (f === "custom" && place !== "equity" && place !== "futures"));
  const empty = EMPTY_TEXT[place];

  return (
    <div className="sg">
      <div className="sg-hero">
        <div>
          <h1>Strategies</h1>
          <p className="lead">
            {place === "index" ? <>The 15 approved pattern strategies from the strategy rulebook{d && ` v${d.rulebook_version}`}, plus the index strategies you build. Each strategy has two switches: Backtest (listed on the Backtest page) and Paper (paper trades in its own account).</>
              : place === "options" ? "Option strategies you build: contracts picked by strike or premium, bought or sold in one or more legs. Each trades in its own paper account."
                : place === "futures" ? "Index futures strategies." : "Strategies that trade NSE stocks."}
          </p>
        </div>
        <button type="button" className="primary sg-new" onClick={() => nav(NEW_URL[place])}><span aria-hidden>＋</span> New strategy</button>
      </div>

      <div className="nb-tabs" role="tablist" aria-label="Market">
        <button type="button" role="tab" aria-selected={market === "equity"} className={market === "equity" ? "on" : ""} onClick={() => go("equity")}>
          <b>Equity <em className="sg-tab-n">{tabCount("equity")}</em></b><span>NSE stocks · coming later</span>
        </button>
        <button type="button" role="tab" aria-selected={market === "derivatives"} className={market === "derivatives" ? "on" : ""} onClick={() => go("derivatives")}>
          <b>Derivatives <em className="sg-tab-n">{tabCount("derivatives", "index") + tabCount("derivatives", "options") + tabCount("derivatives", "futures")}</em></b>
          <span>Index, options and futures · paper and backtest</span>
        </button>
      </div>
      {market === "derivatives" && (
        <div className="nb-kinds three" role="tablist" aria-label="Derivatives type">
          {DERIV_TABS.map(([t, title, text]) => (
            <button type="button" role="tab" key={t} aria-selected={dtype === t} className={dtype === t ? "on" : ""} onClick={() => go("derivatives", t)}>
              <b>{title} <em className="sg-tab-n">{tabCount("derivatives", t)}</em></b><span>{text}</span>
            </button>
          ))}
        </div>
      )}

      <div className="sg-kpis">
        <div className="sg-kpi">
          <span>Enabled</span>
          <b>{onCount}<small> / {total}</small></b>
          <i className="sg-kpi-bar"><i style={{ width: `${total ? (onCount / total) * 100 : 0}%` }} /></i>
        </div>
        <div className="sg-kpi">
          <span>Confirmed signals</span>
          <b>{conf}</b>
          <small>last {d?.signal_stats_days ?? 90} days</small>
        </div>
        <div className="sg-kpi">
          <span>Best in backtest</span>
          <b className="sg-kpi-name" title={best?.name}>{best ? best.name : "—"}</b>
          <small>{best ? `PF ${best.backtest?.profit_factor ?? "∞"} · ${best.backtest?.trades} trades` : "needs 10+ trades"}</small>
        </div>
        <div className="sg-kpi">
          <span>Latest backtest</span>
          <b className="sg-kpi-name">{bt ? `${bt.start_date} → ${bt.end_date}` : "none"}</b>
          <small>{bt ? (bt.underlyings ?? []).join(", ") : "run one from Backtest"}</small>
        </div>
      </div>

      {empty ? (
        <div className="sg-empty sg-empty-tab">
          <b>{empty[0]}</b>
          <p className="muted small">{empty[1]}</p>
          <Link to={NEW_URL[place]}>Open the {place === "equity" ? "equity" : "futures"} builder preview →</Link>
        </div>
      ) : <>
      <div className="sg-toolbar">
        <div className="sg-fams" role="group" aria-label="Family">
          <button className={family === "all" ? "on" : ""} onClick={() => setFamily("all")}>All <em>{total}</em></button>
          {fams.length > 1 && fams.map((f) => (
            <button key={f} className={family === f ? "on" : ""} style={{ "--fam": FAMILY_INFO[f].color } as CSSProperties} onClick={() => setFamily(f)}>
              <i />{FAM_LABEL[f]} <em>{famCount(f)}</em>
            </button>
          ))}
        </div>
        <div className="sg-tools">
          <div className="sg-seg" role="group" aria-label="Direction">
            {(["all", "LONG", "SHORT", "BOTH"] as Side[]).map((x) => (
              <button key={x} className={side === x ? "on" : ""} onClick={() => setSide(x)}>{x === "all" ? "Any side" : SIDE_LABEL[x]}</button>
            ))}
          </div>
          <label className="sg-only"><input type="checkbox" checked={onlyOn} onChange={(e) => setOnlyOn(e.target.checked)} /> Enabled only</label>
          <div className="sg-search">
            {SEARCH_ICON}
            <input type="search" placeholder="Search strategies…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search strategies" />
          </div>
          <span className="muted small">{list.length} shown</span>
        </div>
      </div>

      {cat.error && <p className="error">{cat.error}</p>}
      {error && <p className="error">{error}</p>}
      {!d && !cat.error && <p className="muted">Loading…</p>}

      <div className="sg-body">
        <div className="sg-groups">
          {d && list.length === 0 && <div className="sg-empty">No strategy matches these filters.</div>}
          {FAMILY_ORDER.map((f) => {
            const items = list.filter((s) => famOf(s) === f);
            const showNew = f === "custom" && (family === "all" || family === "custom") && !onlyOn && !q && side === "all";
            if (!fams.includes(f)) return null;
            if (!items.length && !showNew) return null;
            const info = FAMILY_INFO[f];
            return (
              <section key={f} className="sg-group" style={{ "--fam": info.color } as CSSProperties}>
                <header className="sg-group-head">
                  <span className="sg-fam-icon" aria-hidden>{info.icon}</span>
                  <div>
                    <h2>{f === "custom" && place === "options" ? "My option strategies" : FAM_LABEL[f]} <span className="sg-count">{items.length}</span></h2>
                    <p>{info.blurb}</p>
                  </div>
                </header>
                <div className="sg-grid">
                  {items.map((s) => {
                    const g = GUIDE[s.strategy_id];
                    const cu = s.custom;
                    if (!g && !cu) return null;
                    const pd = premiumOf(s);
                    const ld = legsOf(s);
                    const edge = edgeOf(s.backtest);
                    const isSel = selected?.strategy_id === s.strategy_id;
                    return (
                      <article key={s.strategy_id}
                               className={`sg-card${isSel ? " sel" : ""}${s.enabled ? " enabled" : ""}`}
                               onClick={() => setSel(s.strategy_id)} tabIndex={0} aria-current={isSel}
                               onKeyDown={(e) => { if (e.key === "Enter") setSel(s.strategy_id); }}>
                        <div className="sg-card-head">
                          <div className="sg-card-title">
                            <h3>{s.name}</h3>
                            {cu && <div className="sg-version">Version {cu.version}</div>}
                            <div className="sg-card-tags">
                              <SideBadge d={s.direction} />
                              <span className="sg-time">
                                {ld ? legsTime(ld) : pd ? `${pd.selection_time.slice(0, 5)} pick · ${holdingText(pd)}` : cu?.window ? `${cu.window.start.slice(0, 5)}–${cu.window.end.slice(0, 5)}` : s.allowed_sessions ? s.allowed_sessions.map((x) => SESSION_LABEL[x] ?? x).join(" + ") : "Until 15:00"}
                              </span>
                            </div>
                          </div>
                          <div className="sg-switches">
                            <span title="On: listed on the Backtest page"><em>Backtest</em><Toggle on={backtestOn(s)} busy={busy} label={`Backtest ${s.name}`} onChange={() => void toggleBacktest(s)} /></span>
                            <span title="On: paper trades in its own account"><em>Paper</em><Toggle on={s.enabled} busy={busy} label={`Paper trade ${s.name}`} onChange={() => void toggle(s)} locked={lockedText(s)} /></span>
                          </div>
                        </div>
                        {cu ? (
                          <div className="sb-rules">
                            <span className="sb-rules-h">{ld ? `${ld.legs.length} leg${ld.legs.length > 1 ? "s" : ""} · ${ld.underlying}` : pd ? "Premium breakout" : `${s.direction === "LONG" ? "Buy" : "Sell"} when`}</span>
                            <ul>{cu.summary.slice(0, 3).map((x, i) => <li key={i}>{x}</li>)}</ul>
                            {cu.summary.length > 3 && <span className="muted small">+{cu.summary.length - 3} more</span>}
                            <span className="sb-rules-stop">{ld ? `${ld.legs.some((l) => l.position === "SELL") ? "Sells options · " : ""}${accounts[s.strategy_id] ? `${accounts[s.strategy_id].max_trades_per_day} trades/day` : "own paper account"}` : pd ? `Size: ${pd.policy.sizing === "FIXED_LOTS" ? `${pd.policy.lots} lot${pd.policy.lots > 1 ? "s" : ""}` : `₹${pd.policy.risk_budget_inr?.toLocaleString("en-IN")} risk`}${accounts[s.strategy_id] ? ` · ${accounts[s.strategy_id].max_trades_per_day} trades/day` : ""}` : `Trade: ${cu.option_trade}`}</span>
                          </div>
                        ) : <div className="sg-sketch-wrap"><PatternSketch s={g.sketch} title={s.name} /></div>}
                        <p className="sg-idea">{cu ? cu.description || "Your own strategy." : g.idea}</p>
                        <div className="sg-card-foot">
                          <span className={`sg-edge ${edge.tone}`} title={edge.title}>{edge.label}</span>
                          {s.enabled ? <span className="sg-state on">● Active</span> : <span className="sg-state">○ Off</span>}
                        </div>
                        <StatLine bt={s.backtest} merged={s.backtest_merged_trades} units={bt?.units} />
                      </article>
                    );
                  })}
                  {showNew && (
                    <button type="button" className="sg-card sb-newcard" onClick={() => nav(NEW_URL[place])}>
                      <span className="sb-plus">＋</span>
                      <b>{place === "options" ? "Build an option strategy" : "Build a strategy"}</b>
                      <span className="muted small">{NEW_TEXT[place]}</span>
                    </button>
                  )}
                </div>
              </section>
            );
          })}
        </div>
        <div className="sg-side-col">
          <div className="sg-side-inner">
            <div className="sg-side-label"><span>Selected strategy</span>{selected && <em>{list.indexOf(selected) + 1} of {list.length}</em>}</div>
            {selected && d && selected.custom && (
              <CustomDetail s={selected} cat={d} busy={busy} tab={tab} setTab={setTab} account={accountRow(selected)}
                            onToggle={() => void toggle(selected)} onBacktest={() => void toggleBacktest(selected)} onDelete={() => void remove(selected)} />
            )}
            {selected && d && !selected.custom && GUIDE[selected.strategy_id] && (
              <Detail s={selected} g={GUIDE[selected.strategy_id]} cat={d} busy={busy} tab={tab} setTab={setTab} account={accountRow(selected)}
                      onToggle={() => void toggle(selected)} onBacktest={() => void toggleBacktest(selected)} />
            )}
            {!selected && d && <div className="sg-empty">Select a strategy to see its details.</div>}
          </div>
        </div>
      </div>
      </>}
      <p className="muted small sg-foot">
        Schematics are illustrations of each rule, not market data. Full rules: docs/STRATEGY_RULEBOOK.md §4.
      </p>
      {ask && (
        <AccountDialog sid={ask.s.strategy_id} name={label(ask.s)}
                       title={ask.enabling ? `Paper trade ${ask.s.name}?` : "Paper account"}
                       message={ask.enabling
                         ? "It starts paper trading from the next final 5-minute candle, with this capital and these limits."
                         : "Changes apply from the next trading day's start capital; today's trade limit and gap buffer change now."}
                       confirmLabel={ask.enabling ? "Enable" : "Save account"}
                       initial={accounts[ask.s.strategy_id] ?? DEFAULT_ACCOUNT}
                       onClose={(a) => { const x = ask; setAsk(null); if (a) void saveAccount(x.s, x.enabling, a); }} />
      )}
    </div>
  );
}

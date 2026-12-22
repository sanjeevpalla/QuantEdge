import { type CSSProperties, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, type BacktestStats, type StrategyCatalogue, type StrategyInfo } from "../lib/api";
import { useApi } from "../lib/useApi";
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
  return <span className={`sg-side ${d.toLowerCase()}`}>{SIDE_LABEL[d] ?? d}</span>;
}

function Toggle({ on, label, onChange, busy }: { on: boolean; label: string; onChange: () => void; busy: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={busy}
            className={`sg-switch${on ? " on" : ""}`} onClick={(e) => { e.stopPropagation(); onChange(); }}>
      <span />
    </button>
  );
}

function StatLine({ bt, merged, units }: { bt: BacktestStats | null; merged: number; units: string | null | undefined }) {
  if (!bt) {
    return <p className="muted small sg-stat-empty">{merged ? `Backtest: only in ${merged} merged trade${merged === 1 ? "" : "s"}` : "Backtest: no trades"}</p>;
  }
  const net = Number(bt.net_pnl ?? 0);
  return (
    <div className="sg-stats">
      <div><span>Trades</span><b>{bt.trades}</b></div>
      <div><span>Win rate</span><b>{bt.win_rate_pct != null ? `${Number(bt.win_rate_pct).toFixed(0)}%` : "—"}</b></div>
      <div><span>Net</span><b className={net > 0 ? "pos" : net < 0 ? "neg" : ""}>{money(bt.net_pnl, units)}</b></div>
      <div><span>PF</span><b>{bt.profit_factor ?? "—"}</b></div>
    </div>
  );
}

function fmtParam(v: unknown): string {
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}

function Results({ s, cat }: { s: StrategyInfo; cat: StrategyCatalogue }) {
  const bt = cat.latest_backtest;
  return (
    <>
      <h3>Latest backtest {bt && <span className="muted small">{bt.start_date} → {bt.end_date} · {(bt.underlyings ?? []).join(", ")}</span>}</h3>
      {bt ? (
        <>
          <StatLine bt={s.backtest} merged={s.backtest_merged_trades} units={bt.units} />
          {s.backtest && (
            <p className="small muted">Avg win {money(s.backtest.avg_win, bt.units)} · avg loss {money(s.backtest.avg_loss, bt.units)} · expectancy {money(s.backtest.expectancy, bt.units)} · avg {s.backtest.avg_r ?? "—"}R
              {s.backtest_merged_trades > 0 && ` · plus ${s.backtest_merged_trades} merged with other strategies`}</p>
          )}
          <Link className="small" to="/backtests">Open Backtests →</Link>
        </>
      ) : <p className="muted small">No finished backtest yet.</p>}

      <h3>Signals <span className="muted small">last {cat.signal_stats_days} days</span></h3>
      <p className="small">
        {s.signals.confirmed} confirmed · {s.signals.rejected} rejected · {s.signals.research} research
        {s.signals.last_date && <span className="muted"> · last {s.signals.last_date}</span>}
      </p>
      <Link className="small" to="/signals">Open Signals →</Link>
    </>
  );
}

function CustomDetail({ s, cat, onToggle, busy, onDelete }: {
  s: StrategyInfo; cat: StrategyCatalogue; onToggle: () => void; busy: boolean; onDelete: () => void;
}) {
  const c = s.custom!;
  const w = c.window;
  return (
    <aside className="card sg-detail" aria-label={`${s.name} details`} style={{ "--fam": FAMILY_INFO.custom.color } as CSSProperties}>
      <div className="sg-detail-head">
        <div>
          <div className="sg-id">Version {s.version.split(".").pop()} · saved {s.approved_at}</div>
          <h2>{s.name}</h2>
          <div className="sg-chips"><SideBadge d={s.direction} /><span className="sg-chip">{FAM_LABEL.custom}</span></div>
        </div>
      </div>
      {c.description && <p className="sg-idea">{c.description}</p>}
      <div className="sg-onrow">
        <Toggle on={s.enabled} busy={busy} label={`Enable ${s.name}`} onChange={onToggle} />
        <span>{s.emits_signals ? "Enabled: emits paper signals" : "Disabled: replay / research only"}</span>
      </div>
      <div className="sb-detail-actions">
        <Link className="sb-btn" to={`/strategies/${s.strategy_id}/edit`}>Edit</Link>
        <button type="button" className="sb-btn danger" onClick={onDelete} disabled={busy}>Delete</button>
      </div>
      <h3>{s.direction === "LONG" ? "Buy" : "Sell"} when all of these hold at a candle close</h3>
      <ul>{c.summary.map((x, i) => <li key={i}>{x}</li>)}</ul>
      <dl className="sg-dl">
        <dt>Entry</dt><dd>Close of the first candle where every condition holds.</dd>
        <dt>Stop</dt><dd>{c.stop}, plus the 0.03% buffer (at most 0.60% from entry).</dd>
        <dt>Exit</dt><dd>{SHARED_EXIT}</dd>
        <dt>Option trade</dt><dd>{c.option_trade === "Settings defaults" ? "Settings defaults (Settings → Options)" : c.option_trade.charAt(0).toUpperCase() + c.option_trade.slice(1)}</dd>
        <dt>When</dt><dd>{w ? `Candle closes ${w.start.slice(0, 5)}–${w.end.slice(0, 5)}` : "Until 15:00"}; up to {c.max_signals_per_day ?? 1} signal{(c.max_signals_per_day ?? 1) > 1 ? "s" : ""} a day.</dd>
        <dt>Cross-index</dt><dd>{s.cross_index === "OFF" ? "off" : s.cross_index.replaceAll("_", " ").toLowerCase()}</dd>
      </dl>
      <Results s={s} cat={cat} />
    </aside>
  );
}

function Detail({ s, g, cat, onToggle, busy }: {
  s: StrategyInfo; g: Guide; cat: StrategyCatalogue; onToggle: () => void; busy: boolean;
}) {
  return (
    <aside className="card sg-detail" aria-label={`${s.name} details`} style={{ "--fam": FAMILY_INFO[g.family].color } as CSSProperties}>
      <div className="sg-detail-head">
        <div>
          <div className="sg-id">Rule v{s.version}</div>
          <h2>{s.name}</h2>
          <div className="sg-chips"><SideBadge d={s.direction} /><span className="sg-chip">{FAM_LABEL[g.family]}</span><span className="sg-chip">book p. {s.source_pages}</span></div>
        </div>
      </div>
      <PatternSketch s={g.sketch} title={s.name} />
      <p className="sg-idea">{g.idea}</p>

      <div className="sg-onrow">
        <Toggle on={s.enabled} busy={busy} label={`Enable ${s.name}`} onChange={onToggle} />
        <span>{s.emits_signals ? "Enabled: emits paper signals" : "Disabled: replay / research only"}</span>
      </div>

      <h3>Setup</h3>
      <ul>{g.setup.map((x) => <li key={x}>{x}</li>)}</ul>
      <dl className="sg-dl">
        <dt>Entry</dt><dd>{g.trigger}</dd>
        <dt>Stop</dt><dd>{g.stop}</dd>
        <dt>Exit</dt><dd>{SHARED_EXIT}</dd>
        <dt>When</dt><dd>{g.window}{s.allowed_sessions ? ` Sessions: ${s.allowed_sessions.map((x) => SESSION_LABEL[x] ?? x).join(", ")}.` : ""}</dd>
        <dt>Cross-index</dt><dd>{s.cross_index.replaceAll("_", " ").toLowerCase()}</dd>
        <dt>Levels</dt><dd>{s.required_levels.map((l) => l.replaceAll("_", " ").toLowerCase()).join(", ")}</dd>
      </dl>
      {g.notes && <><h3>Notes</h3><ul>{g.notes.map((x) => <li key={x}>{x}</li>)}</ul></>}

      <h3>Parameters <span className="muted small">approved {s.approved_at}</span></h3>
      <table className="compact">
        <tbody>
          {Object.entries(s.params).map(([k, v]) => (
            <tr key={k}><td className="small">{k.replaceAll("_", " ")}</td><td className="small"><code>{fmtParam(v)}</code></td></tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">Plus the shared rulebook values (stop buffer 0.03%, max stop 0.60%, 2R target, pivot trailing). Change them in Settings.</p>

      <Results s={s} cat={cat} />
    </aside>
  );
}

export function Strategies() {
  const cat = useApi<StrategyCatalogue>("/strategies");
  const [side, setSide] = useState<Side>("all");
  const [family, setFamily] = useState<Fam | "all">("all");
  const nav = useNavigate();
  const [onlyOn, setOnlyOn] = useState(false);
  const [q, setQ] = useState("");
  const [sel, setSelState] = useState<string>(() => localStorage.getItem("qe.strategies.sel") ?? "S01");
  const setSel = (id: string) => { setSelState(id); localStorage.setItem("qe.strategies.sel", id); };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const list = useMemo(() => (cat.data?.strategies ?? []).filter((s) => {
    const g = GUIDE[s.strategy_id];
    if (side !== "all" && s.direction !== side) return false;
    if (family !== "all" && famOf(s) !== family) return false;
    if (onlyOn && !s.enabled) return false;
    const text = `${s.strategy_id} ${s.name} ${g?.idea ?? ""} ${s.custom ? `${s.custom.description} ${s.custom.summary.join(" ")}` : ""}`.toLowerCase();
    return !q || text.includes(q.toLowerCase());
  }), [cat.data, side, family, onlyOn, q]);

  async function toggle(s: StrategyInfo) {
    if (!cat.data) return;
    const enabled = cat.data.strategies.filter((x) => x.enabled).map((x) => x.strategy_id);
    const next = s.enabled ? enabled.filter((x) => x !== s.strategy_id) : [...enabled, s.strategy_id];
    if (!window.confirm(`${s.enabled ? "Disable" : "Enable"} ${s.name}? ${s.enabled ? "It stops emitting signals." : "It starts emitting paper signals from the next final candle."}`)) return;
    setBusy(true);
    try {
      await api("/settings/strategies", { method: "PUT", body: { values: { enabled: next }, confirm: true } });
      setError(null);
      cat.reload();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  async function remove(s: StrategyInfo) {
    if (!window.confirm(`Delete ${s.name}? It is switched off and removed from the list; its past signals and backtests are kept.`)) return;
    setBusy(true);
    try {
      await api(`/custom-strategies/${s.strategy_id}`, { method: "DELETE" });
      setError(null);
      cat.reload();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }

  const d = cat.data;
  // The right panel always describes a strategy: the chosen one if it is still shown, else the first shown.
  const selected = list.find((s) => s.strategy_id === sel) ?? list[0] ?? null;
  const onCount = d?.strategies.filter((s) => s.enabled).length ?? 0;
  const bt = d?.latest_backtest;
  const conf = d?.strategies.reduce((a, s) => a + s.signals.confirmed, 0) ?? 0;

  return (
    <div className="sg">
      <div className="sg-head">
        <div>
          <h1>Strategies</h1>
          <p className="muted small">
            The 15 approved pattern strategies from the strategy rulebook{d && ` v${d.rulebook_version}`}, plus the ones you build.
            Every trade is paper-only; disabled strategies still run in replays and backtests as research.
          </p>
        </div>
        <div className="sg-tiles">
          <button type="button" className="sb-new" onClick={() => nav("/strategies/new")}>+ New strategy</button>
          <div className="sg-tile"><span>Enabled</span><b>{onCount}<small> / {d?.strategies.length ?? 15}</small></b></div>
          <div className="sg-tile"><span>Confirmed signals</span><b>{conf}<small> {d ? `${d.signal_stats_days}d` : ""}</small></b></div>
          <div className="sg-tile"><span>Latest backtest</span><b className="sg-tile-sm">{bt ? `${bt.start_date} → ${bt.end_date}` : "none"}</b></div>
        </div>
      </div>

      <div className="sg-filters">
        <div className="sg-seg" role="group" aria-label="Direction">
          {(["all", "LONG", "SHORT", "BOTH"] as Side[]).map((x) => (
            <button key={x} className={side === x ? "on" : ""} onClick={() => setSide(x)}>{x === "all" ? "All" : SIDE_LABEL[x]}</button>
          ))}
        </div>
        <select value={family} onChange={(e) => setFamily(e.target.value as Fam | "all")} aria-label="Family">
          <option value="all">All families</option>
          {FAMILY_ORDER.map((f) => <option key={f} value={f}>{FAM_LABEL[f]}</option>)}
        </select>
        <label className="small"><input type="checkbox" checked={onlyOn} onChange={(e) => setOnlyOn(e.target.checked)} /> Enabled only</label>
        <input className="sg-search" type="search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search strategies" />
        <span className="muted small">{list.length} shown</span>
      </div>

      {cat.error && <p className="error">{cat.error}</p>}
      {error && <p className="error">{error}</p>}
      {!d && !cat.error && <p className="muted">Loading…</p>}

      <div className="sg-body">
        <div className="sg-groups">
          {FAMILY_ORDER.map((f) => {
            const items = list.filter((s) => famOf(s) === f);
            const showNew = f === "custom" && (family === "all" || family === "custom") && !onlyOn && !q && side === "all";
            if (!items.length && !showNew) return null;
            const info = FAMILY_INFO[f];
            return (
              <section key={f} className="sg-group" style={{ "--fam": info.color } as CSSProperties}>
                <header className="sg-group-head">
                  <span className="sg-fam-icon" aria-hidden>{info.icon}</span>
                  <div>
                    <h2>{FAM_LABEL[f]} <span className="muted small">{items.length}</span></h2>
                    <p className="muted small">{info.blurb}</p>
                  </div>
                </header>
                <div className="sg-grid">
                  {items.map((s) => {
                    const g = GUIDE[s.strategy_id];
                    const cu = s.custom;
                    if (!g && !cu) return null;
                    const edge = edgeOf(s.backtest);
                    return (
                      <article key={s.strategy_id}
                               className={`card sg-card side-${s.direction.toLowerCase()}${selected?.strategy_id === s.strategy_id ? " sel" : ""}${s.enabled ? " enabled" : ""}`}
                               onClick={() => setSel(s.strategy_id)} tabIndex={0}
                               onKeyDown={(e) => { if (e.key === "Enter") setSel(s.strategy_id); }}>
                        <div className="sg-card-head">
                          <div>
                            <div className="sg-id">
                              <SideBadge d={s.direction} />
                              {s.enabled && <span className="sg-live">ON</span>}
                            </div>
                            <h3>{s.name}</h3>
                          </div>
                          <Toggle on={s.enabled} busy={busy} label={`Enable ${s.name}`} onChange={() => void toggle(s)} />
                        </div>
                        {cu ? (
                          <div className="sb-rules">
                            <span className="sb-rules-h">{s.direction === "LONG" ? "Buy" : "Sell"} when</span>
                            <ul>{cu.summary.slice(0, 4).map((x, i) => <li key={i}>{x}</li>)}</ul>
                            {cu.summary.length > 4 && <span className="muted small">+{cu.summary.length - 4} more</span>}
                            <span className="sb-rules-stop">Stop: {cu.stop.toLowerCase()}</span>
                            <span className="sb-rules-stop">Trade: {cu.option_trade}</span>
                          </div>
                        ) : <PatternSketch s={g.sketch} title={s.name} />}
                        <p className="sg-idea">{cu ? cu.description || "Your own strategy." : g.idea}</p>
                        <div className="sg-meta small">
                          <span className={`sg-edge ${edge.tone}`} title={edge.title}>{edge.label}</span>
                          <span className="muted">⏱ {cu?.window ? `${cu.window.start.slice(0, 5)}–${cu.window.end.slice(0, 5)}` : s.allowed_sessions ? s.allowed_sessions.map((x) => SESSION_LABEL[x] ?? x).join(" + ") : "Until 15:00"}</span>
                        </div>
                        <StatLine bt={s.backtest} merged={s.backtest_merged_trades} units={bt?.units} />
                      </article>
                    );
                  })}
                  {showNew && (
                    <button type="button" className="card sg-card sb-newcard" onClick={() => nav("/strategies/new")}>
                      <span className="sb-plus">+</span>
                      <b>Build a strategy</b>
                      <span className="muted small">Combine price, levels, indicators and candle patterns. Test it on a day, then backtest and paper trade it.</span>
                    </button>
                  )}
                </div>
              </section>
            );
          })}
        </div>
        {selected && d && selected.custom && (
          <CustomDetail s={selected} cat={d} busy={busy} onToggle={() => void toggle(selected)} onDelete={() => void remove(selected)} />
        )}
        {selected && d && !selected.custom && GUIDE[selected.strategy_id] && (
          <Detail s={selected} g={GUIDE[selected.strategy_id]} cat={d} busy={busy}
                  onToggle={() => void toggle(selected)} />
        )}
      </div>
      <p className="muted small sg-foot">
        Schematics are illustrations of each rule, not market data. Full rules: docs/STRATEGY_RULEBOOK.md §4.
      </p>
    </div>
  );
}

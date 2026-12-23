import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  api, ApiError, type BuilderCatalog, type Condition, type CustomStrategyOut, type Operand, type OptionMode,
  type OptionPlan, type PreviewOut, type SettingsOut, type StrategyDefinition,
} from "../lib/api";
import { useApi } from "../lib/useApi";
import { useToast } from "../components/Dialogs";
import { EquityBuilder } from "./EquityBuilder";
import { FuturesBuilder } from "./FuturesBuilder";
import { OptionLegsBuilder } from "./OptionLegsBuilder";
import { PremiumBuilder } from "./PremiumBuilder";

const istToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const CLOSE: Operand = { type: "candle", field: "close", ago: 0 };
const lvl = (name: string): Operand => ({ type: "level", name });
const ind = (name: "ema" | "sma" | "rsi", period: number): Operand => ({ type: "indicator", name, period });
const num = (value: string): Operand => ({ type: "number", value });

const BLANK: StrategyDefinition = {
  direction: "LONG",
  conditions: [{ kind: "compare", left: CLOSE, op: ">", right: lvl("pdh") }],
  window: { start: "09:20", end: "15:00" },
  max_signals_per_day: 1,
  stop: { type: "candle" },
  cross_index: "OFF",
};

const TEMPLATES: { name: string; description: string; def: StrategyDefinition }[] = [
  { name: "Previous-day high breakout", description: "Buy the first 5-minute close above yesterday's high, on a strong green candle.",
    def: { ...BLANK, conditions: [{ kind: "compare", left: CLOSE, op: "crosses_above", right: lvl("pdh") }, { kind: "pattern", pattern: "strong_green", ago: 0 }] } },
  { name: "EMA 9 / 21 crossover", description: "Buy when EMA 9 crosses above EMA 21 while price is above the CPR.",
    def: { ...BLANK, window: { start: "09:45", end: "14:30" }, max_signals_per_day: 2,
      conditions: [{ kind: "compare", left: ind("ema", 9), op: "crosses_above", right: ind("ema", 21) }, { kind: "compare", left: CLOSE, op: ">", right: lvl("cpr_top") }] } },
  { name: "RSI oversold bounce", description: "Buy when RSI 14 climbs back above 30 on a green candle.",
    def: { ...BLANK, stop: { type: "percent", value: "0.25" },
      conditions: [{ kind: "compare", left: ind("rsi", 14), op: "crosses_above", right: num("30") }, { kind: "pattern", pattern: "green", ago: 0 }] } },
  { name: "First-candle low breakdown", description: "Sell the first close below the first candle's low after 09:30.",
    def: { ...BLANK, direction: "SHORT", window: { start: "09:30", end: "15:00" },
      conditions: [{ kind: "compare", left: CLOSE, op: "crosses_below", right: lvl("candle1_low") }] } },
];

function errorText(e: unknown): string {
  if (e instanceof ApiError && Array.isArray(e.details)) {
    return (e.details as { loc?: (string | number)[]; msg?: string }[])
      .map((d) => `${(d.loc ?? []).filter((x) => x !== "body" && x !== "definition").join(" › ")}: ${d.msg}`).join("; ");
  }
  return e instanceof Error ? e.message : String(e);
}

function OperandEditor({ value, onChange, cat, label }: { value: Operand; onChange: (o: Operand) => void; cat: BuilderCatalog; label: string }) {
  const setType = (t: Operand["type"]) => {
    const fresh: Record<Operand["type"], Operand> = {
      candle: CLOSE, level: lvl("pdh"), indicator: ind("ema", 20), metric: { type: "metric", name: "gap_pct" }, number: num("0"),
    };
    onChange(fresh[t]);
  };
  return (
    <span className="sb-operand" aria-label={label}>
      <select value={value.type} onChange={(e) => setType(e.target.value as Operand["type"])} aria-label={`${label} type`}>
        <option value="candle">Price</option>
        <option value="level">Level</option>
        <option value="indicator">Indicator</option>
        <option value="metric">Metric</option>
        <option value="number">Number</option>
      </select>
      {value.type === "candle" && (
        <>
          <select value={value.field} onChange={(e) => onChange({ ...value, field: e.target.value as "close" })} aria-label={`${label} field`}>
            {cat.candle_fields.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
          <select value={value.ago} onChange={(e) => onChange({ ...value, ago: Number(e.target.value) })} aria-label={`${label} candle`}>
            <option value={0}>this candle</option>
            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} candle{n > 1 ? "s" : ""} ago</option>)}
          </select>
        </>
      )}
      {value.type === "level" && (
        <select value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value })} aria-label={`${label} level`}>
          {cat.levels.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
        </select>
      )}
      {value.type === "indicator" && (
        <>
          <select value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value as "ema" })} aria-label={`${label} indicator`}>
            {cat.indicators.map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
          </select>
          <input type="number" min={2} max={200} value={value.period} className="sb-num"
                 onChange={(e) => onChange({ ...value, period: Number(e.target.value) })} aria-label={`${label} period`} />
        </>
      )}
      {value.type === "metric" && (
        <select value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value })} aria-label={`${label} metric`}>
          {cat.metrics.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
      )}
      {value.type === "number" && (
        <input type="number" step="any" value={value.value} className="sb-num sb-num-wide"
               onChange={(e) => onChange({ ...value, value: e.target.value })} aria-label={`${label} value`} />
      )}
    </span>
  );
}

function ConditionRow({ c, i, cat, onChange, onRemove, canRemove }: {
  c: Condition; i: number; cat: BuilderCatalog; onChange: (c: Condition) => void; onRemove: () => void; canRemove: boolean;
}) {
  return (
    <div className="sb-cond">
      <span className="sb-cond-n">{i === 0 ? "When" : "and"}</span>
      <div className="sb-cond-body">
        <select value={c.kind} aria-label="Condition type"
                onChange={(e) => onChange(e.target.value === "pattern"
                  ? { kind: "pattern", pattern: "green", ago: 0 }
                  : { kind: "compare", left: CLOSE, op: ">", right: lvl("pdh") })}>
          <option value="compare">Compare</option>
          <option value="pattern">Candle pattern</option>
        </select>
        {c.kind === "compare" ? (
          <>
            <OperandEditor value={c.left} cat={cat} label="Left" onChange={(left) => onChange({ ...c, left })} />
            <select value={c.op} onChange={(e) => onChange({ ...c, op: e.target.value })} aria-label="Operator" className="sb-op">
              {cat.ops.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            {c.op === "near" && (
              <span className="sb-inline">
                <input type="number" step="0.01" min={0.01} className="sb-num" value={c.tolerance_pct ?? "0.10"}
                       onChange={(e) => onChange({ ...c, tolerance_pct: e.target.value })} aria-label="Tolerance percent" />% of
              </span>
            )}
            <OperandEditor value={c.right} cat={cat} label="Right" onChange={(right) => onChange({ ...c, right })} />
          </>
        ) : (
          <>
            <select value={c.pattern} onChange={(e) => onChange({ ...c, pattern: e.target.value })} aria-label="Pattern">
              {cat.patterns.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
            </select>
            <select value={c.ago} onChange={(e) => onChange({ ...c, ago: Number(e.target.value) })} aria-label="Which candle">
              <option value={0}>on this candle</option>
              {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} candle{n > 1 ? "s" : ""} ago</option>)}
            </select>
          </>
        )}
      </div>
      <button type="button" className="link sb-remove" onClick={onRemove} disabled={!canRemove} aria-label="Remove condition">✕</button>
    </div>
  );
}

const ORDERS: { label: string; modes: OptionMode[] }[] = [
  { label: "Buy an option", modes: ["BUY_OPTIONS"] },
  { label: "Sell a credit spread", modes: ["DEFINED_RISK_SELLING"] },
  { label: "Buy an option; if not tradable, sell a credit spread", modes: ["BUY_OPTIONS", "DEFINED_RISK_SELLING"] },
  { label: "Sell a credit spread; if not tradable, buy an option", modes: ["DEFINED_RISK_SELLING", "BUY_OPTIONS"] },
];

function planFromSettings(o: Record<string, unknown> | undefined): OptionPlan {
  return {
    modes: ((o?.modes as OptionMode[]) ?? ["BUY_OPTIONS"]).slice(),
    strike_selection: (o?.default_strike_selection as OptionPlan["strike_selection"]) ?? "ATM",
    spread_short_strike: (o?.spread_short_strike as OptionPlan["spread_short_strike"]) ?? "ATM",
    spread_width_strikes: Number(o?.spread_width_strikes ?? 1),
    min_days_to_expiry: Number(o?.min_days_to_expiry ?? 0),
  };
}

function describePlan(p: OptionPlan, long: boolean): string {
  const leg = (m: OptionMode) => m === "BUY_OPTIONS"
    ? `buy ${p.strike_selection} ${long ? "call (CE)" : "put (PE)"}`
    : `${long ? "bull put" : "bear call"} spread, short ${p.spread_short_strike}, ${p.spread_width_strikes} strike${p.spread_width_strikes > 1 ? "s" : ""} wide`;
  const exp = p.min_days_to_expiry === 0 ? "nearest expiry" : `expiry ≥ ${p.min_days_to_expiry} day${p.min_days_to_expiry > 1 ? "s" : ""} away`;
  return `${p.modes.map(leg).join("; else ")} · ${exp}`;
}

function OptionTrade({ def, set, settingsPlan }: {
  def: StrategyDefinition; set: (patch: Partial<StrategyDefinition>) => void; settingsPlan: OptionPlan;
}) {
  const long = def.direction === "LONG";
  const own = def.options ?? null;
  const p = own ?? settingsPlan;
  const upd = (patch: Partial<OptionPlan>) => set({ options: { ...p, ...patch } });
  const order = ORDERS.findIndex((o) => o.modes.join() === p.modes.join());
  const buys = p.modes.includes("BUY_OPTIONS");
  const sells = p.modes.includes("DEFINED_RISK_SELLING");
  const side = long ? "call (CE)" : "put (PE)";
  return (
    <section className="card">
      <h2>Option trade</h2>
      <div className="sb-choice">
        <label className="check"><input type="radio" checked={!own} onChange={() => set({ options: null })} />
          Use the Settings defaults <span className="muted small">({describePlan(settingsPlan, long)})</span></label>
        <label className="check"><input type="radio" checked={!!own} onChange={() => set({ options: { ...settingsPlan } })} />
          This strategy's own option trade</label>
      </div>
      {own && (
        <>
          <div className="sb-row">
            <label>Trade
              <select value={order < 0 ? 0 : order} onChange={(e) => upd({ modes: ORDERS[Number(e.target.value)].modes })}>
                {ORDERS.map((o, i) => <option key={o.label} value={i}>{o.label}</option>)}
              </select>
            </label>
            {buys && (
              <label>Option to buy
                <select value={p.strike_selection} onChange={(e) => upd({ strike_selection: e.target.value as OptionPlan["strike_selection"] })}>
                  <option value="ATM">At the money {side}</option>
                  <option value="ITM1">One strike in the money {side}</option>
                  <option value="OTM1">One strike out of the money {side}</option>
                </select>
              </label>
            )}
            {sells && (
              <>
                <label>Spread short strike
                  <select value={p.spread_short_strike} onChange={(e) => upd({ spread_short_strike: e.target.value as OptionPlan["spread_short_strike"] })}>
                    <option value="ATM">At the money</option>
                    <option value="OTM1">One strike out of the money</option>
                  </select>
                </label>
                <label>Spread width
                  <select value={p.spread_width_strikes} onChange={(e) => upd({ spread_width_strikes: Number(e.target.value) })}>
                    {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => <option key={n} value={n}>{n} strike{n > 1 ? "s" : ""}</option>)}
                  </select>
                </label>
              </>
            )}
            <label>Expiry
              <select value={p.min_days_to_expiry} onChange={(e) => upd({ min_days_to_expiry: Number(e.target.value) })}>
                <option value={0}>Nearest (incl. expiry day)</option>
                {[1, 2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>At least {n} day{n > 1 ? "s" : ""} away</option>)}
              </select>
            </label>
          </div>
          <p className="small"><b>{long ? "Bullish" : "Bearish"} signal →</b> {describePlan(p, long)}</p>
        </>
      )}
      <p className="muted small">
        Liquidity, spread, open-interest and premium limits, one lot per trade and the daily trade limit still come from Settings.
        Spreads are always hedged (no naked selling). A strategy's own option trade also applies in Backtest, ahead of the run's option choices.
      </p>
    </section>
  );
}

function Preview({ def }: { def: StrategyDefinition }) {
  const [und, setUnd] = useState<"NIFTY" | "BANKNIFTY">("NIFTY");
  const [day, setDay] = useState(istToday());
  const [res, setRes] = useState<PreviewOut | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true); setErr(null);
    try { setRes(await api<PreviewOut>("/custom-strategies/preview", { method: "POST", body: { definition: def, underlying: und, date: day } })); }
    catch (e) { setErr(errorText(e)); setRes(null); } finally { setBusy(false); }
  }
  const time = (ts: string) => new Date(ts).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });

  return (
    <section className="card sb-preview">
      <h2>Test on a day</h2>
      <p className="muted small">Runs this draft over one stored session without saving it. Use Backtest for longer periods once saved.</p>
      <div className="sb-row">
        <select value={und} onChange={(e) => setUnd(e.target.value as "NIFTY")} aria-label="Index">
          <option>NIFTY</option><option>BANKNIFTY</option>
        </select>
        <input type="date" value={day} max={istToday()} onChange={(e) => setDay(e.target.value)} aria-label="Date" />
        <button type="button" onClick={() => void run()} disabled={busy}>{busy ? "Running…" : "Run"}</button>
      </div>
      {err && <p className="error small">{err}</p>}
      {res && (
        <>
          <p className="small muted">{res.candles} candles{res.notes.length ? ` · ${res.notes.join(", ").replaceAll("_", " ").toLowerCase()}` : ""}</p>
          {res.signals.length === 0 ? <p className="small">No signal on this day.</p> : (
            <table className="compact">
              <thead><tr><th>Time</th><th>Side</th><th>Result</th><th>Entry</th><th>Stop</th><th>2R</th></tr></thead>
              <tbody>
                {res.signals.map((s) => (
                  <tr key={s.candle_ts}>
                    <td>{time(s.candle_ts)}</td>
                    <td>{s.direction === "LONG" ? "Buy" : "Sell"}</td>
                    <td className={s.status === "CONFIRMED" ? "notice" : "error"} title={s.reason_codes.join(", ")}>
                      {s.status === "CONFIRMED" ? "Signal" : `Rejected: ${s.reason_codes.join(", ").replaceAll("_", " ").toLowerCase()}`}
                    </td>
                    <td>{s.entry ?? "—"}</td><td>{s.stop ?? "—"}</td><td>{s.targets[0]?.price ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}

/** Routes to the editor of the strategy's kind: index conditions, multi-leg options, or (older) premium breakout. */
export function StrategyBuilder() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const [savedKind, setSavedKind] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!id) return;
    setSavedKind(null);
    api<CustomStrategyOut>(`/custom-strategies/${id}`).then((s) => setSavedKind(s.definition.kind ?? "signal"))
      .catch((e) => setErr(errorText(e)));
  }, [id]);
  const asked = params.get("kind");
  const kind = id ? savedKind : asked === "legs" ? "option_legs" : asked === "premium" ? "premium_breakout" : "signal";
  if (err) return <p className="error">{err}</p>;
  if (!kind) return <p className="muted">Loading…</p>;
  const form = kind === "option_legs" ? <OptionLegsBuilder key={id ?? "new-legs"} />
    : kind === "premium_breakout" ? <PremiumBuilder key={id ?? "new-premium"} /> : <SignalBuilder key={id ?? "new"} />;
  if (id) return form;  // editing keeps its own kind
  const sub = params.get("market") === "futures" ? "futures" : kind === "signal" ? "index" : "options";
  return <NewStrategy equity={params.get("market") === "equity"} sub={sub}>{form}</NewStrategy>;
}

const DERIVATIVE_TABS: [string, string, string, string][] = [
  ["index", "Index", "Rules on the index's 5-minute candles; each signal is traded as an option", "/strategies/new"],
  ["options", "Options", "Buy or sell calls and puts, one or more legs (straddles, condors, BTST 9:20)", "/strategies/new?kind=legs"],
  ["futures", "Futures", "Index futures · coming later", "/strategies/new?market=futures"],
];

/** New strategy: an Equity tab (stocks, planned) and a Derivatives tab with Index, Options and Futures. */
function NewStrategy({ equity, sub, children }: { equity: boolean; sub: string; children: React.ReactNode }) {
  const nav = useNavigate();
  return (
    <div className="nb">
      <p className="small"><Link to="/strategies">← Strategies</Link></p>
      <div className="nb-tabs" role="tablist" aria-label="Strategy type">
        <button type="button" role="tab" aria-selected={equity} className={equity ? "on" : ""} onClick={() => nav("/strategies/new?market=equity")}>
          <b>Equity Strategy</b><span>NSE stocks · coming later</span>
        </button>
        <button type="button" role="tab" aria-selected={!equity} className={!equity ? "on" : ""} onClick={() => nav("/strategies/new")}>
          <b>Derivatives Strategy</b><span>Index, options and futures · paper and backtest</span>
        </button>
      </div>
      {equity ? <EquityBuilder /> : (
        <>
          <div className="nb-kinds three" role="tablist" aria-label="Derivatives strategy type">
            {DERIVATIVE_TABS.map(([k, title, text, to]) => (
              <button type="button" role="tab" key={k} aria-selected={sub === k} className={sub === k ? "on" : ""} onClick={() => nav(to)}>
                <b>{title}</b><span>{text}</span>
              </button>
            ))}
          </div>
          {sub === "futures" ? <FuturesBuilder /> : children}
        </>
      )}
    </div>
  );
}

function SignalBuilder() {
  const { id } = useParams();
  const editing = Boolean(id);
  const nav = useNavigate();
  const cat = useApi<BuilderCatalog>("/custom-strategies/catalog");
  const settings = useApi<SettingsOut>("/settings");
  const settingsPlan = planFromSettings(settings.data?.config.options as Record<string, unknown> | undefined);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [def, setDef] = useState<StrategyDefinition>(BLANK);
  const [loaded, setLoaded] = useState(!editing);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [version, setVersion] = useState(0);
  const [snap, setSnap] = useState("");
  const toast = useToast();

  useEffect(() => {
    if (!id) return;
    api<CustomStrategyOut>(`/custom-strategies/${id}`).then((s) => {
      setName(s.name); setDescription(s.description); setVersion(s.version);
      const d = s.definition as StrategyDefinition;
      const loadedDef = { ...BLANK, ...d, options: d.options ?? null, window: { start: d.window.start.slice(0, 5), end: d.window.end.slice(0, 5) } };
      setDef(loadedDef);
      setSnap(JSON.stringify({ name: s.name, description: s.description, definition: loadedDef }));
      setLoaded(true);
    }).catch((e) => setError(errorText(e)));
  }, [id]);

  const set = (patch: Partial<StrategyDefinition>) => setDef((d) => ({ ...d, ...patch }));
  const setCond = (i: number, c: Condition) => set({ conditions: def.conditions.map((x, j) => (j === i ? c : x)) });

  async function save() {
    setSaving(true); setError(null);
    try {
      const body = { name, description, definition: def };
      const s = id
        ? await api<CustomStrategyOut>(`/custom-strategies/${id}`, { method: "PUT", body })
        : await api<CustomStrategyOut>("/custom-strategies", { method: "POST", body });
      localStorage.setItem("qe.strategies.sel", s.id);
      if (id) toast("success", `Saved as version ${s.version}`, `Version ${version} is kept as it was. The new version starts switched off.`);
      nav("/strategies");
    } catch (e) { setError(errorText(e)); } finally { setSaving(false); }
  }

  const c = cat.data;
  const long = def.direction === "LONG";
  const dirty = !editing || JSON.stringify({ name, description, definition: def }) !== snap;
  return (
    <div className="sb">
      <div className="sb-head">
        <div>
          {editing && <p className="small"><Link to="/strategies">← Strategies</Link></p>}
          <h1>{editing ? `Edit ${name || "strategy"}` : "New index-signal strategy"}</h1>
          {editing && version > 0 && <div className="sg-version">Version {version} · saving makes a new version and keeps this one</div>}
          <p className="muted small">
            A signal fires on the first 5-minute candle close where every condition holds. Saved strategies join the
            strategy list: switch them on there for paper trading, or pick them in Backtest.
          </p>
        </div>
        <div className="sb-actions">
          <Link to="/strategies" className="sb-cancel">Cancel</Link>
          <button type="button" onClick={() => void save()} disabled={saving || !loaded || !c || !dirty}
                  title={dirty ? undefined : "Change a setting to save a new version"}>{saving ? "Saving…" : editing ? "Save as new version" : "Save strategy"}</button>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {cat.error && <p className="error">{cat.error}</p>}
      {c && loaded && (
        <div className="sb-body">
          <div className="sb-form">
            {!editing && (
              <section className="card">
                <h2>Start from a template <span className="muted small">optional</span></h2>
                <div className="sb-templates">
                  {TEMPLATES.map((t) => (
                    <button type="button" key={t.name} className="sb-template" title={t.description}
                            onClick={() => { setDef(t.def); if (!name) setName(t.name); if (!description) setDescription(t.description); }}>
                      <b>{t.name}</b><span>{t.description}</span>
                    </button>
                  ))}
                </div>
              </section>
            )}

            <section className="card">
              <h2>About</h2>
              <label>Name <input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="e.g. PDH breakout with EMA filter" /></label>
              <label>Description <textarea rows={2} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What the idea is and when it should work" /></label>
              <div className="sb-field">
                <span>Direction</span>
                <div className="sg-seg" role="group" aria-label="Direction">
                  <button type="button" className={long ? "on" : ""} onClick={() => set({ direction: "LONG" })}>Bullish (buy)</button>
                  <button type="button" className={!long ? "on" : ""} onClick={() => set({ direction: "SHORT" })}>Bearish (sell)</button>
                </div>
              </div>
            </section>

            <section className="card">
              <h2>Entry conditions <span className="muted small">all must be true at a candle close</span></h2>
              {def.conditions.map((cond, i) => (
                <ConditionRow key={i} c={cond} i={i} cat={c} onChange={(x) => setCond(i, x)} canRemove={def.conditions.length > 1}
                              onRemove={() => set({ conditions: def.conditions.filter((_, j) => j !== i) })} />
              ))}
              <button type="button" className="link" disabled={def.conditions.length >= c.max_conditions}
                      onClick={() => set({ conditions: [...def.conditions, { kind: "compare", left: CLOSE, op: ">", right: lvl("cpr_top") }] })}>
                + Add condition
              </button>
              <p className="muted small">"Crosses above/below" compares with the previous candle. A value that cannot be computed (no history yet) makes the condition false.</p>
            </section>

            <section className="card">
              <h2>Timing</h2>
              <div className="sb-row">
                <label>Earliest candle close <input type="time" min="09:20" max="15:30" value={def.window.start} onChange={(e) => set({ window: { ...def.window, start: e.target.value } })} /></label>
                <label>Latest candle close <input type="time" min="09:20" max="15:30" value={def.window.end} onChange={(e) => set({ window: { ...def.window, end: e.target.value } })} /></label>
                <label>Signals per day
                  <select value={def.max_signals_per_day} onChange={(e) => set({ max_signals_per_day: Number(e.target.value) })}>
                    {[1, 2, 3, 4, 5].map((n) => <option key={n}>{n}</option>)}
                  </select>
                </label>
              </div>
              <p className="muted small">New paper entries also stop at the platform's last entry time (15:00) and the daily trade limit in Settings.</p>
            </section>

            <section className="card">
              <h2>Risk</h2>
              <div className="sb-row">
                <label>Stop loss
                  <select value={def.stop.type} onChange={(e) => {
                    const t = e.target.value as StrategyDefinition["stop"]["type"];
                    set({ stop: t === "level" ? { type: t, level: long ? "pdl" : "pdh" } : t === "percent" ? { type: t, value: "0.25" } : t === "points" ? { type: t, value: "40" } : { type: t } });
                  }}>
                    <option value="candle">{long ? "Below the signal candle's low" : "Above the signal candle's high"}</option>
                    <option value="level">{long ? "Below a level" : "Above a level"}</option>
                    <option value="percent">Percent from entry</option>
                    <option value="points">Points from entry</option>
                  </select>
                </label>
                {def.stop.type === "level" && (
                  <label>Level
                    <select value={def.stop.level ?? ""} onChange={(e) => set({ stop: { ...def.stop, level: e.target.value } })}>
                      {c.levels.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
                    </select>
                  </label>
                )}
                {(def.stop.type === "percent" || def.stop.type === "points") && (
                  <label>{def.stop.type === "percent" ? "Percent" : "Points"}
                    <input type="number" step="any" min={0} value={def.stop.value ?? ""} onChange={(e) => set({ stop: { ...def.stop, value: e.target.value } })} />
                  </label>
                )}
                <label>Other index check
                  <select value={def.cross_index} onChange={(e) => set({ cross_index: e.target.value as StrategyDefinition["cross_index"] })}>
                    <option value="OFF">Off</option>
                    <option value="NEUTRAL_ALLOWED">Skip if the other index points the opposite way</option>
                    <option value="CONFIRM">Require the other index to agree</option>
                    <option value="BLOCK_ON_OPPOSING_MAJOR_LEVEL">Skip if the other index sits at a major level against the trade</option>
                  </select>
                </label>
              </div>
              <p className="muted small">
                The stop gets the shared 0.03% buffer and must be within 0.60% of entry, or the signal is rejected. Exit is the shared rule:
                2R reference, with the stop trailing behind each pivot a candle closes beyond, square-off at the end of the day.
              </p>
            </section>

            <OptionTrade def={def} set={set} settingsPlan={settingsPlan} />
          </div>
          <Preview def={def} />
        </div>
      )}
    </div>
  );
}

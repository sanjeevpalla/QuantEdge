import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  api, ApiError, type CustomStrategyOut, type LegExit, type LegsIndex, type Momentum, type OptionLeg,
  type OptionLegsDefinition, type OverallExit, type StrikeCriteria,
} from "../lib/api";
import { useToast } from "../components/Dialogs";

/** Multi-leg option strategy builder (spec §10.7). Every setting is this strategy's own. */

const MAX_LEGS = 10;
const STRIKE_TYPES = ["ATM", ...Array.from({ length: 10 }, (_, i) => `ITM${i + 1}`), ...Array.from({ length: 10 }, (_, i) => `OTM${i + 1}`)];
const EXPIRY_TEXT: Record<OptionLeg["expiry"], string> = {
  WEEKLY: "Weekly", NEXT_WEEKLY: "Next weekly", MONTHLY: "Monthly", NEXT_MONTHLY: "Next monthly",
};
const MOVE_TEXT: Record<Momentum["move"], string> = {
  POINTS_UP: "Points ↑", POINTS_DOWN: "Points ↓", PCT_UP: "Percentage (%) ↑", PCT_DOWN: "Percentage (%) ↓",
};
const TYPE_TEXT: Record<OptionLegsDefinition["strategy_type"], string> = {
  INTRADAY: "Intraday", BTST: "BTST (buy today, sell tomorrow)", STBT: "STBT (sell today, buy tomorrow)",
};

const leg = (patch: Partial<OptionLeg> = {}): OptionLeg => ({
  lots: 1, position: "BUY", option_type: "CE", expiry: "WEEKLY", strike: { mode: "STRIKE_TYPE", strike_type: "ATM" },
  target: null, stop_loss: null, momentum: null, ...patch,
});

const BLANK: OptionLegsDefinition = {
  kind: "option_legs", underlying: "NIFTY", strategy_type: "INTRADAY", entry_time: "09:20", exit_time: "15:15",
  legs: [leg()], overall_stop_loss: null, overall_target: null, overall_momentum: null, stop_cancels_waiting: false,
};

type Template = { key: string; title: string; text: string; name: string; description: string; def: OptionLegsDefinition };
const TEMPLATES: Template[] = [
  { key: "blank", title: "Blank", text: "One ATM call, set the rest yourself", name: "", description: "", def: BLANK },
  {
    key: "btst920", title: "BTST 9:20", text: "Buy CE and PE at ₹50–75 on a 50% rise, hold overnight",
    name: "BTST 9:20 option buying", description: "09:20 pick by premium, buy each side when its premium rises 50%, exit 09:25 next day.",
    def: {
      ...BLANK, strategy_type: "BTST", entry_time: "09:20", exit_time: "09:25",
      legs: (["CE", "PE"] as const).map((ot) => leg({
        option_type: ot, strike: { mode: "PREMIUM_RANGE", premium_low: "50", premium_high: "75" },
        stop_loss: { unit: "PCT", value: "50" }, momentum: { move: "PCT_UP", value: "50" },
      })),
      stop_cancels_waiting: true,
    },
  },
  {
    key: "straddle", title: "Short straddle", text: "Sell ATM CE and PE, overall stop and target",
    name: "Short straddle 9:20", description: "Sell the ATM call and put at 09:20, out by 15:15.",
    def: {
      ...BLANK, legs: [leg({ position: "SELL", stop_loss: { unit: "PCT", value: "30" } }),
        leg({ position: "SELL", option_type: "PE", stop_loss: { unit: "PCT", value: "30" } })],
      overall_target: { mode: "PREMIUM_PCT", value: "40" },
    },
  },
  {
    key: "condor", title: "Iron condor", text: "Sell OTM2, buy OTM5 wings on both sides",
    name: "Iron condor 9:20", description: "Sell OTM2 call and put, buy OTM5 wings; overall stop on the combined loss.",
    def: {
      ...BLANK,
      legs: [
        leg({ position: "SELL", strike: { mode: "STRIKE_TYPE", strike_type: "OTM2" } }),
        leg({ position: "BUY", strike: { mode: "STRIKE_TYPE", strike_type: "OTM5" } }),
        leg({ position: "SELL", option_type: "PE", strike: { mode: "STRIKE_TYPE", strike_type: "OTM2" } }),
        leg({ position: "BUY", option_type: "PE", strike: { mode: "STRIKE_TYPE", strike_type: "OTM5" } }),
      ],
      overall_stop_loss: { mode: "MAX_AMOUNT", value: "3000" },
    },
  },
];

const hhmm = (t: string) => t.slice(0, 5);
const num = (v: string | null | undefined) => (v == null || v === "" ? "?" : String(Number(v)));

function normalise(d: OptionLegsDefinition): OptionLegsDefinition {
  return {
    ...BLANK, ...d, entry_time: hhmm(d.entry_time), exit_time: hhmm(d.exit_time),
    legs: d.legs.map((l) => leg({ ...l, strike: { ...l.strike } })),
  };
}

/** Only the fields of the chosen strike mode are sent; the server would drop the rest anyway. */
function cleanStrike(s: StrikeCriteria): StrikeCriteria {
  if (s.mode === "STRIKE_TYPE") return { mode: s.mode, strike_type: s.strike_type ?? "ATM" };
  if (s.mode === "PREMIUM_RANGE") return { mode: s.mode, premium_low: s.premium_low ?? null, premium_high: s.premium_high ?? null };
  return { mode: s.mode, premium: s.premium ?? null };
}

function bodyOf(name: string, description: string, d: OptionLegsDefinition) {
  return { name, description, definition: { ...d, legs: d.legs.map((l) => ({ ...l, strike: cleanStrike(l.strike) })) } };
}

function errorText(e: unknown): string {
  if (e instanceof ApiError && Array.isArray(e.details)) {
    return (e.details as { loc?: (string | number)[]; msg?: string }[])
      .map((x) => {
        const loc = (x.loc ?? []).filter((p) => p !== "body" && p !== "definition" && p !== "option_legs")
          .map((p) => (typeof p === "number" ? `leg ${p + 1}` : String(p).replaceAll("_", " "))).join(" › ");
        return `${loc}: ${x.msg}`;
      }).join("; ");
  }
  return e instanceof Error ? e.message : String(e);
}

// ---- "How it trades": the same sentences the server stores (app/strategies/option_legs.py)
function strikeText(s: StrikeCriteria): string {
  if (s.mode === "STRIKE_TYPE") return `${s.strike_type ?? "ATM"} strike`;
  if (s.mode === "PREMIUM_RANGE") return `premium ₹${num(s.premium_low)}-₹${num(s.premium_high)} (nearest the middle)`;
  if (s.mode === "PREMIUM_GTE") return `premium ≥ ₹${num(s.premium)} (the lowest that is)`;
  return `premium ≤ ₹${num(s.premium)} (the highest that is)`;
}
const exitText = (e: LegExit) => (e.unit === "PCT" ? `${num(e.value)}%` : `${num(e.value)} points`);
function momentumText(m: Momentum): string {
  const v = m.move.startsWith("PCT") ? `${num(m.value)}%` : `${num(m.value)} points`;
  return `${m.move.endsWith("UP") ? "rises" : "falls"} ${v}`;
}
function overallText(o: OverallExit, what: string): string {
  return o.mode === "MAX_AMOUNT"
    ? `a combined ${what} of ₹${Number(o.value || 0).toLocaleString("en-IN")}`
    : `a combined ${what} of ${num(o.value)}% of the total premium`;
}

function sentences(d: OptionLegsDefinition): string[] {
  const over = d.strategy_type !== "INTRADAY";
  const out = [
    over
      ? `${TYPE_TEXT[d.strategy_type]} on ${d.underlying}: enter at ${d.entry_time}, exit at ${d.exit_time} on the next trading day. On an expiry day the next expiry is used, as the trade is held overnight`
      : `Intraday on ${d.underlying}: enter at ${d.entry_time}, exit at ${d.exit_time} the same day`,
  ];
  d.legs.forEach((l, i) => {
    const parts = [`Leg ${i + 1}: ${l.position === "BUY" ? "Buy" : "Sell"} ${l.lots} lot${l.lots > 1 ? "s" : ""} ${EXPIRY_TEXT[l.expiry].toLowerCase()} ${l.option_type === "CE" ? "call" : "put"}, ${strikeText(l.strike)}`];
    if (l.momentum) parts.push(`enter when its premium ${momentumText(l.momentum)}`);
    if (l.target) parts.push(`target ${exitText(l.target)}`);
    if (l.stop_loss) parts.push(`stop loss ${exitText(l.stop_loss)}`);
    out.push(parts.join("; "));
  });
  if (d.overall_momentum) out.push(`Enter all legs when their combined premium ${momentumText(d.overall_momentum)}`);
  if (d.overall_stop_loss) out.push(`Overall stop loss: exit every leg at ${overallText(d.overall_stop_loss, "loss")}`);
  if (d.overall_target) out.push(`Overall target: exit every leg at ${overallText(d.overall_target, "profit")}`);
  if (d.stop_cancels_waiting) out.push("After a stop loss, legs still waiting to enter are cancelled for the day");
  return out;
}

// ---- small controls
function OnOff({ on, onChange, label }: { on: boolean; onChange: (on: boolean) => void; label: string }) {
  return (
    <div className="sg-seg" role="group" aria-label={label}>
      <button type="button" className={on ? "" : "on"} onClick={() => onChange(false)}>Off</button>
      <button type="button" className={on ? "on" : ""} onClick={() => onChange(true)}>On</button>
    </div>
  );
}

function ExitField({ label, value, onChange }: { label: string; value: LegExit | null; onChange: (v: LegExit | null) => void }) {
  return (
    <div className="ol-opt">
      <span className="ol-opt-h">{label}</span>
      <OnOff label={label} on={value !== null} onChange={(on) => onChange(on ? { unit: "PCT", value: "" } : null)} />
      {value && (
        <>
          <select aria-label={`${label} unit`} value={value.unit} onChange={(e) => onChange({ ...value, unit: e.target.value as LegExit["unit"] })}>
            <option value="POINTS">Points (Pts)</option><option value="PCT">Percentage (%)</option>
          </select>
          <input aria-label={`${label} value`} type="number" min={0} step="0.05" value={value.value} onChange={(e) => onChange({ ...value, value: e.target.value })} />
        </>
      )}
    </div>
  );
}

function MomentumField({ label, value, onChange, disabled, note }: {
  label: string; value: Momentum | null; onChange: (v: Momentum | null) => void; disabled?: boolean; note?: string;
}) {
  return (
    <div className="ol-opt" title={disabled ? note : undefined}>
      <span className="ol-opt-h">{label}</span>
      {disabled ? <span className="muted small">{note}</span> : (
        <>
          <OnOff label={label} on={value !== null} onChange={(on) => onChange(on ? { move: "PCT_UP", value: "" } : null)} />
          {value && (
            <>
              <select aria-label={`${label} move`} value={value.move} onChange={(e) => onChange({ ...value, move: e.target.value as Momentum["move"] })}>
                {(Object.keys(MOVE_TEXT) as Momentum["move"][]).map((m) => <option key={m} value={m}>{MOVE_TEXT[m]}</option>)}
              </select>
              <input aria-label={`${label} value`} type="number" min={0} step="0.05" value={value.value} onChange={(e) => onChange({ ...value, value: e.target.value })} />
            </>
          )}
        </>
      )}
    </div>
  );
}

function OverallField({ label, value, onChange, amountText }: {
  label: string; value: OverallExit | null; onChange: (v: OverallExit | null) => void; amountText: string;
}) {
  return (
    <div className="ol-opt">
      <span className="ol-opt-h">{label}</span>
      <OnOff label={label} on={value !== null} onChange={(on) => onChange(on ? { mode: "MAX_AMOUNT", value: "" } : null)} />
      {value && (
        <>
          <select aria-label={`${label} type`} value={value.mode} onChange={(e) => onChange({ ...value, mode: e.target.value as OverallExit["mode"] })}>
            <option value="MAX_AMOUNT">{amountText}</option><option value="PREMIUM_PCT">Total premium %</option>
          </select>
          <input aria-label={`${label} value`} type="number" min={0} step={value.mode === "MAX_AMOUNT" ? 100 : 1} value={value.value}
                 placeholder={value.mode === "MAX_AMOUNT" ? "₹" : "%"} onChange={(e) => onChange({ ...value, value: e.target.value })} />
        </>
      )}
    </div>
  );
}

function LegCard({ l, i, count, set, remove, copy, overallMomentum }: {
  l: OptionLeg; i: number; count: number; set: (patch: Partial<OptionLeg>) => void; remove: () => void; copy: () => void; overallMomentum: boolean;
}) {
  const st = l.strike;
  const strike = (patch: Partial<StrikeCriteria>) => set({ strike: { ...st, ...patch } });
  return (
    <div className="ol-leg">
      <div className="ol-leg-head">
        <b>Leg {i + 1}</b>
        <span className={`ol-pos ${l.position === "BUY" ? "buy" : "sell"}`}>{l.position === "BUY" ? "Buy" : "Sell"} {l.option_type}</span>
        <span className="ol-leg-acts">
          <button type="button" className="sb-link" onClick={copy} disabled={count >= MAX_LEGS}>Copy</button>
          <button type="button" className="sb-link" onClick={remove} disabled={count <= 1}>Remove</button>
        </span>
      </div>
      <div className="sb-row">
        <label>Lots <input type="number" min={1} max={50} value={l.lots} onChange={(e) => set({ lots: Number(e.target.value) })} /></label>
        <div className="sb-field"><span>Position</span>
          <div className="sg-seg" role="group" aria-label="Position">
            <button type="button" className={l.position === "BUY" ? "on" : ""} onClick={() => set({ position: "BUY" })}>Buy</button>
            <button type="button" className={l.position === "SELL" ? "on" : ""} onClick={() => set({ position: "SELL" })}>Sell</button>
          </div>
        </div>
        <div className="sb-field"><span>Option type</span>
          <div className="sg-seg" role="group" aria-label="Option type">
            <button type="button" className={l.option_type === "CE" ? "on" : ""} onClick={() => set({ option_type: "CE" })}>Call</button>
            <button type="button" className={l.option_type === "PE" ? "on" : ""} onClick={() => set({ option_type: "PE" })}>Put</button>
          </div>
        </div>
        <label>Expiry
          <select value={l.expiry} onChange={(e) => set({ expiry: e.target.value as OptionLeg["expiry"] })}>
            {(Object.keys(EXPIRY_TEXT) as OptionLeg["expiry"][]).map((x) => <option key={x} value={x}>{EXPIRY_TEXT[x]}</option>)}
          </select>
        </label>
      </div>
      <div className="sb-row">
        <label>Strike criteria
          <select value={st.mode} onChange={(e) => strike({ mode: e.target.value as StrikeCriteria["mode"] })}>
            <option value="STRIKE_TYPE">Strike type</option>
            <option value="PREMIUM_RANGE">Premium range</option>
            <option value="PREMIUM_GTE">Premium ≥</option>
            <option value="PREMIUM_LTE">Premium ≤</option>
          </select>
        </label>
        {st.mode === "STRIKE_TYPE" && (
          <label>Strike type
            <select value={st.strike_type ?? "ATM"} onChange={(e) => strike({ strike_type: e.target.value })}>
              {STRIKE_TYPES.map((x) => <option key={x}>{x}</option>)}
            </select>
          </label>
        )}
        {st.mode === "PREMIUM_RANGE" && (
          <>
            <label>Lower range (₹) <input type="number" min={0} step="0.05" value={st.premium_low ?? ""} onChange={(e) => strike({ premium_low: e.target.value })} /></label>
            <label>Upper range (₹) <input type="number" min={0} step="0.05" value={st.premium_high ?? ""} onChange={(e) => strike({ premium_high: e.target.value })} /></label>
          </>
        )}
        {(st.mode === "PREMIUM_GTE" || st.mode === "PREMIUM_LTE") && (
          <label>Premium (₹) <input type="number" min={0} step="0.05" value={st.premium ?? ""} onChange={(e) => strike({ premium: e.target.value })} /></label>
        )}
      </div>
      <div className="ol-opts">
        <ExitField label="Target profit" value={l.target} onChange={(target) => set({ target })} />
        <ExitField label="Stop loss" value={l.stop_loss} onChange={(stop_loss) => set({ stop_loss })} />
        <MomentumField label="Simple momentum" value={l.momentum} onChange={(momentum) => set({ momentum })}
                       disabled={overallMomentum} note="Off while Overall momentum is on" />
      </div>
    </div>
  );
}

export function OptionLegsBuilder() {
  const { id } = useParams();
  const editing = Boolean(id);
  const nav = useNavigate();
  const toast = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [d, setD] = useState<OptionLegsDefinition>(BLANK);
  const [template, setTemplate] = useState("blank");
  const [loaded, setLoaded] = useState(!editing);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [version, setVersion] = useState(0);
  const [snap, setSnap] = useState("");

  useEffect(() => {
    if (!id) return;
    api<CustomStrategyOut>(`/custom-strategies/${id}`).then((s) => {
      const def = normalise(s.definition as OptionLegsDefinition);
      setName(s.name); setDescription(s.description); setVersion(s.version); setD(def);
      setSnap(JSON.stringify(bodyOf(s.name, s.description, def)));
      setLoaded(true);
    }).catch((e) => setError(errorText(e)));
  }, [id]);

  const set = (patch: Partial<OptionLegsDefinition>) => setD((x) => ({ ...x, ...patch }));
  const setLeg = (i: number, patch: Partial<OptionLeg>) => setD((x) => ({ ...x, legs: x.legs.map((l, j) => (j === i ? { ...l, ...patch } : l)) }));
  const applyTemplate = (t: Template) => { setTemplate(t.key); setD(t.def); setName(t.name); setDescription(t.description); setError(null); };
  const overnight = d.strategy_type !== "INTRADAY";
  const legMomentum = d.legs.some((l) => l.momentum);

  async function save() {
    setSaving(true); setError(null);
    try {
      const body = bodyOf(name, description, d);
      const s = id
        ? await api<CustomStrategyOut>(`/custom-strategies/${id}`, { method: "PUT", body })
        : await api<CustomStrategyOut>("/custom-strategies", { method: "POST", body });
      localStorage.setItem("qe.strategies.sel", s.id);
      if (id) toast("success", `Saved as version ${s.version}`, `Version ${version} is kept as it was.`);
      nav("/strategies?type=options");
    } catch (e) { setError(errorText(e)); } finally { setSaving(false); }
  }

  const dirty = !editing || JSON.stringify(bodyOf(name, description, d)) !== snap;
  return (
    <div className="sb">
      <div className="sb-head">
        <div>
          {editing && <p className="small"><Link to="/strategies?type=options">← Strategies</Link></p>}
          <h1>{editing ? `Edit ${name || "strategy"}` : "New option strategy"}</h1>
          {editing && version > 0 && <div className="sg-version">Version {version} · saving makes a new version and keeps this one</div>}
          <p className="muted small">
            Buy or sell any mix of calls and puts, one leg at a time. Every setting below is this strategy's own. Switch it
            on in Strategies to paper trade it in its own account, or pick it in Backtests.
          </p>
        </div>
        <div className="sb-actions">
          <Link to="/strategies?type=options" className="sb-cancel">Cancel</Link>
          <button type="button" onClick={() => void save()} disabled={saving || !loaded || !dirty || !name.trim()}
                  title={!name.trim() ? "Give the strategy a name" : dirty ? undefined : "Change a setting to save a new version"}>
            {saving ? "Saving…" : editing ? "Save as new version" : "Save strategy"}
          </button>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {loaded && (
        <div className="sb-body">
          <div className="sb-form">
            {!editing && (
              <section className="card">
                <h2>Start from</h2>
                <div className="sb-templates">
                  {TEMPLATES.map((t) => (
                    <button type="button" key={t.key} className={`sb-template${template === t.key ? " on" : ""}`} onClick={() => applyTemplate(t)}>
                      <b>{t.title}</b><span>{t.text}</span>
                    </button>
                  ))}
                </div>
              </section>
            )}

            <section className="card">
              <h2>Strategy</h2>
              <div className="sb-row">
                <label className="grow">Name <input value={name} maxLength={80} placeholder="e.g. Short straddle 9:20" onChange={(e) => setName(e.target.value)} /></label>
                <label>Index
                  <select value={d.underlying} onChange={(e) => set({ underlying: e.target.value as LegsIndex })}>
                    <option>NIFTY</option><option>BANKNIFTY</option><option>FINNIFTY</option><option>MIDCPNIFTY</option>
                  </select>
                </label>
              </div>
              <div className="sb-row">
                <label>Strategy type
                  <select value={d.strategy_type} onChange={(e) => set({ strategy_type: e.target.value as OptionLegsDefinition["strategy_type"] })}>
                    {(Object.keys(TYPE_TEXT) as OptionLegsDefinition["strategy_type"][]).map((t) => <option key={t} value={t}>{TYPE_TEXT[t]}</option>)}
                  </select>
                </label>
                <label>Entry time <input type="time" min="09:15" max="15:29" step={60} value={d.entry_time} onChange={(e) => set({ entry_time: e.target.value })} /></label>
                <label>{overnight ? "Exit time (next trading day)" : "Exit time"}
                  <input type="time" min="09:15" max="15:30" step={60} value={d.exit_time} onChange={(e) => set({ exit_time: e.target.value })} />
                </label>
              </div>
              <label>Description <textarea rows={2} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
              {overnight && <p className="muted small">Held overnight: on an expiry day each leg uses the next expiry. An overnight stop is not guaranteed; a gap past it fills at the next price.</p>}
            </section>

            <section className="card">
              <div className="ol-legs-head">
                <h2>Legs <span className="muted small">{d.legs.length} of {MAX_LEGS}</span></h2>
                <button type="button" onClick={() => set({ legs: [...d.legs, leg()] })} disabled={d.legs.length >= MAX_LEGS}>+ Add leg</button>
              </div>
              {d.legs.map((l, i) => (
                <LegCard key={i} l={l} i={i} count={d.legs.length} overallMomentum={d.overall_momentum !== null}
                         set={(patch) => setLeg(i, patch)}
                         remove={() => set({ legs: d.legs.filter((_, j) => j !== i) })}
                         copy={() => set({ legs: [...d.legs.slice(0, i + 1), { ...l, strike: { ...l.strike } }, ...d.legs.slice(i + 1)] })} />
              ))}
              <p className="muted small">
                Premium range picks the strike nearest the middle of the range; Premium ≥ the lowest premium at or above it; Premium ≤ the
                highest at or below it. Simple momentum waits after the entry time for the leg's premium to move by the set amount before taking it.
              </p>
            </section>

            <section className="card">
              <h2>Strategy settings</h2>
              <div className="ol-opts">
                <OverallField label="Overall stop loss" amountText="Max loss (₹)" value={d.overall_stop_loss} onChange={(overall_stop_loss) => set({ overall_stop_loss })} />
                <OverallField label="Overall target" amountText="Max profit (₹)" value={d.overall_target} onChange={(overall_target) => set({ overall_target })} />
                <MomentumField label="Overall momentum" value={d.overall_momentum} onChange={(overall_momentum) => set({ overall_momentum })}
                               disabled={legMomentum} note="Off while a leg has Simple momentum on" />
                <label className="check"><input type="checkbox" checked={Boolean(d.stop_cancels_waiting)}
                  onChange={(e) => set({ stop_cancels_waiting: e.target.checked })} />
                  After a stop loss, cancel legs still waiting to enter (e.g. BTST 9:20: one stop a day ends the other side)</label>
              </div>
              <p className="muted small">Overall momentum enters every leg together when their combined premium moves by the set amount. Capital and the daily trade limit belong to the strategy's own paper account.</p>
            </section>
          </div>
          <section className="card sb-preview">
            <h2>How it trades</h2>
            <ol className="sg-list">{sentences(d).map((x, i) => <li key={i}>{x}</li>)}</ol>
            <p className="muted small">Paper only: nothing is sent to a broker. A sold leg ties up margin: the strike width when a bought leg further out hedges it, otherwise 15% of the index value (an approximation).</p>
          </section>
        </div>
      )}
    </div>
  );
}

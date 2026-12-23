import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, type CustomStrategyOut, type PremiumDefinition, type TradePolicy } from "../lib/api";
import { useToast } from "../components/Dialogs";

/** The baseline of "BTST 9-20 Option Buying Strategy" (v1.0): every value is this strategy's own. */
export const PREMIUM_DEFAULT: PremiumDefinition = {
  kind: "premium_breakout",
  underlying: "NIFTY",
  sides: ["CE", "PE"],
  selection_time: "09:20",
  premium_min: "50", premium_max: "75", premium_target: "62.5",
  skip_expiry_day: true,
  min_days_to_expiry: 0,
  entry_multiplier: "1.5",
  entry_validity: "SESSION",
  entry_until: "15:30",
  stop_multiplier: "0.5",
  max_stops_per_day: 1,
  stop_scope: "STRATEGY",
  policy: { holding: "OVERNIGHT", square_off: null, exit_next_day_at: "09:25", max_trades_per_day: 2, sizing: "FIXED_LOTS", lots: 1, risk_budget_inr: null },
};

const hhmm = (t: string | null | undefined) => (t ? t.slice(0, 5) : t ?? null);
const SELECTION_TIMES = Array.from({ length: (15 * 60 - (9 * 60 + 20)) / 5 + 1 }, (_, i) => {
  const m = 9 * 60 + 20 + i * 5;
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
});

function normalise(d: PremiumDefinition): PremiumDefinition {
  return {
    ...PREMIUM_DEFAULT, ...d,
    selection_time: hhmm(d.selection_time)!, entry_until: hhmm(d.entry_until)!,
    policy: { ...PREMIUM_DEFAULT.policy, ...d.policy, square_off: hhmm(d.policy?.square_off), exit_next_day_at: hhmm(d.policy?.exit_next_day_at) ?? "09:25" },
  };
}

function errorText(e: unknown): string {
  if (e instanceof ApiError && Array.isArray(e.details)) {
    return (e.details as { loc?: (string | number)[]; msg?: string }[])
      .map((d) => `${(d.loc ?? []).filter((x) => x !== "body" && x !== "definition").join(" › ")}: ${d.msg}`).join("; ");
  }
  return e instanceof Error ? e.message : String(e);
}

function sentences(d: PremiumDefinition): string[] {
  const sides = d.sides.map((s) => (s === "CE" ? "call (CE)" : "put (PE)")).join(" and ");
  const x = (v: string) => `${Number(v)}×`;
  const sel = `At ${d.selection_time}, pick the ${d.underlying} ${sides} whose last price is ₹${d.premium_min}–${d.premium_max}, nearest ₹${d.premium_target}` +
    `${d.skip_expiry_day ? ", from the next expiry if one expires that day" : ""}${d.min_days_to_expiry ? ` (at least ${d.min_days_to_expiry} days to expiry)` : ""}. The contract is then fixed for the day.`;
  const entry = `Buy when its last price reaches ${x(d.entry_multiplier)} the ${d.selection_time} price, filled at the ask. ` +
    (d.entry_validity === "UNTIL_EXIT" ? "An untriggered entry stays live into the next session until the exit time." : `Untriggered by ${d.entry_until}, it is cancelled.`);
  const stop = `Stop at ${x(d.stop_multiplier)} the entry fill (sold at the bid). After ${d.max_stops_per_day} stop${d.max_stops_per_day > 1 ? "s" : ""} ${d.stop_scope === "STRATEGY" ? "on either side" : "on a side"}, no new entries that day${d.stop_scope === "PER_SIDE" ? " on that side" : ""}.`;
  const p = d.policy;
  const exit = p.holding === "OVERNIGHT"
    ? `Held overnight, closed at ${p.exit_next_day_at} on the next trading day. No profit target.`
    : `Closed the same day at ${p.square_off ?? "the Settings square-off"}. No profit target.`;
  const size = p.sizing === "FIXED_LOTS" ? `${p.lots} lot${p.lots > 1 ? "s" : ""} per trade` : `Lots sized so the loss at the stop is at most ₹${(p.risk_budget_inr ?? 0).toLocaleString("en-IN")} (up to ${p.lots} lot${p.lots > 1 ? "s" : ""})`;
  return [sel, entry, stop, exit, `${size}; at most ${p.max_trades_per_day ?? "the Settings number of"} trade${p.max_trades_per_day === 1 ? "" : "s"} a day.`];
}

/** What a save sends; also the snapshot that tells whether anything was edited. */
function bodyOf(name: string, description: string, d: PremiumDefinition) {
  const definition = { ...d, policy: { ...d.policy, square_off: d.policy.holding === "INTRADAY" ? d.policy.square_off : null,
    risk_budget_inr: d.policy.sizing === "RISK_BUDGET" ? d.policy.risk_budget_inr : null } };
  return { name, description, definition };
}

export function PremiumBuilder() {
  const { id } = useParams();
  const editing = Boolean(id);
  const nav = useNavigate();
  const [name, setName] = useState(editing ? "" : "BTST 9:20 premium breakout");
  const [description, setDescription] = useState(editing ? "" : "Momentum option buying: 09:20 pick, buy on a 50% premium rise, hold overnight.");
  const [d, setD] = useState<PremiumDefinition>(PREMIUM_DEFAULT);
  const [loaded, setLoaded] = useState(!editing);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [version, setVersion] = useState(0);
  const [snap, setSnap] = useState("");
  const toast = useToast();

  useEffect(() => {
    if (!id) return;
    api<CustomStrategyOut>(`/custom-strategies/${id}`).then((s) => {
      const def = normalise(s.definition as PremiumDefinition);
      setName(s.name); setDescription(s.description); setVersion(s.version);
      setD(def);
      setSnap(JSON.stringify(bodyOf(s.name, s.description, def)));
      setLoaded(true);
    }).catch((e) => setError(errorText(e)));
  }, [id]);

  const set = (patch: Partial<PremiumDefinition>) => setD((x) => ({ ...x, ...patch }));
  const pol = (patch: Partial<TradePolicy>) => setD((x) => ({ ...x, policy: { ...x.policy, ...patch } }));
  const toggleSide = (s: "CE" | "PE") => {
    const has = d.sides.includes(s);
    if (has && d.sides.length === 1) return;
    set({ sides: has ? d.sides.filter((x) => x !== s) : ([...d.sides, s].sort() as ("CE" | "PE")[]) });
  };

  async function save() {
    setSaving(true); setError(null);
    try {
      const body = bodyOf(name, description, d);
      const s = id
        ? await api<CustomStrategyOut>(`/custom-strategies/${id}`, { method: "PUT", body })
        : await api<CustomStrategyOut>("/custom-strategies", { method: "POST", body });
      localStorage.setItem("qe.strategies.sel", s.id);
      if (id) toast("success", `Saved as version ${s.version}`, `Version ${version} is kept as it was. The new version starts switched off.`);
      nav("/strategies");
    } catch (e) { setError(errorText(e)); } finally { setSaving(false); }
  }

  const dirty = !editing || JSON.stringify(bodyOf(name, description, d)) !== snap;
  const p = d.policy;
  const overnight = p.holding === "OVERNIGHT";
  return (
    <div className="sb">
      <div className="sb-head">
        <div>
          <p className="small"><Link to="/strategies">← Strategies</Link></p>
          <h1>{editing ? `Edit ${name || "strategy"}` : "New premium breakout strategy"}</h1>
          {editing && version > 0 && <div className="sg-version">Version {version} · saving makes a new version and keeps this one</div>}
          <p className="muted small">
            Picks option contracts by premium at a fixed time and buys the ones whose premium breaks out. Every setting below is this
            strategy's own; Settings only supply paper-trading slippage and brokerage. Switch it on in Strategies to paper trade it.
          </p>
        </div>
        <div className="sb-actions">
          <Link to="/strategies" className="sb-cancel">Cancel</Link>
          <button type="button" onClick={() => void save()} disabled={saving || !loaded || !dirty}
                  title={dirty ? undefined : "Change a setting to save a new version"}>{saving ? "Saving…" : editing ? "Save as new version" : "Save strategy"}</button>
        </div>
      </div>
      {error && <p className="error">{error}</p>}
      {loaded && (
        <div className="sb-body">
          <div className="sb-form">
            <section className="card">
              <h2>About</h2>
              <label>Name <input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></label>
              <label>Description <textarea rows={2} maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
            </section>

            <section className="card">
              <h2>Contract selection</h2>
              <div className="sb-row">
                <label>Index
                  <select value={d.underlying} onChange={(e) => set({ underlying: e.target.value as PremiumDefinition["underlying"] })}>
                    <option>NIFTY</option><option>BANKNIFTY</option><option>FINNIFTY</option><option>MIDCPNIFTY</option>
                  </select>
                </label>
                <div className="sb-field">
                  <span>Sides</span>
                  <div className="sg-seg" role="group" aria-label="Sides">
                    <button type="button" className={d.sides.includes("CE") ? "on" : ""} onClick={() => toggleSide("CE")}>Call (CE)</button>
                    <button type="button" className={d.sides.includes("PE") ? "on" : ""} onClick={() => toggleSide("PE")}>Put (PE)</button>
                  </div>
                </div>
                <label>Selection time
                  <select value={d.selection_time} onChange={(e) => set({ selection_time: e.target.value })}>
                    {SELECTION_TIMES.map((t) => <option key={t}>{t}</option>)}
                  </select>
                </label>
              </div>
              <div className="sb-row">
                <label>Premium from (₹) <input type="number" step="0.05" min={0} value={d.premium_min} onChange={(e) => set({ premium_min: e.target.value })} /></label>
                <label>to (₹) <input type="number" step="0.05" min={0} value={d.premium_max} onChange={(e) => set({ premium_max: e.target.value })} /></label>
                <label>Nearest to (₹) <input type="number" step="0.05" min={0} value={d.premium_target} onChange={(e) => set({ premium_target: e.target.value })} /></label>
              </div>
              <div className="sb-row">
                <label className="check"><input type="checkbox" checked={d.skip_expiry_day} onChange={(e) => set({ skip_expiry_day: e.target.checked })} />
                  On an expiry day, use the next expiry</label>
                <label>Minimum days to expiry
                  <select value={d.min_days_to_expiry} onChange={(e) => set({ min_days_to_expiry: Number(e.target.value) })}>
                    {[0, 1, 2, 3, 4, 5, 6, 7, 14, 21, 30].map((n) => <option key={n} value={n}>{n === 0 ? "None" : `${n} day${n > 1 ? "s" : ""}`}</option>)}
                  </select>
                </label>
              </div>
              <p className="muted small">The price used is each contract's last traded price at the selection time. A worker that is more than two minutes late records the day as missed rather than using a later price.</p>
            </section>

            <section className="card">
              <h2>Entry and stop</h2>
              <div className="sb-row">
                <label>Buy at × selection price <input type="number" step="0.05" min={1.05} value={d.entry_multiplier} onChange={(e) => set({ entry_multiplier: e.target.value })} /></label>
                <label>Stop at × entry fill <input type="number" step="0.05" min={0.05} max={0.95} value={d.stop_multiplier} onChange={(e) => set({ stop_multiplier: e.target.value })} /></label>
              </div>
              <div className="sb-row">
                <label>Untriggered entry
                  <select value={d.entry_validity} onChange={(e) => set({ entry_validity: e.target.value as PremiumDefinition["entry_validity"] })}>
                    <option value="SESSION">Cancel at a set time that day</option>
                    <option value="UNTIL_EXIT" disabled={!overnight}>Keep live into the next session (overnight only)</option>
                  </select>
                </label>
                {d.entry_validity === "SESSION" && (
                  <label>Last entry time <input type="time" min="09:25" max="15:30" value={d.entry_until} onChange={(e) => set({ entry_until: e.target.value })} /></label>
                )}
              </div>
              <div className="sb-row">
                <label>Stops a day before entries stop
                  <select value={d.max_stops_per_day} onChange={(e) => set({ max_stops_per_day: Number(e.target.value) })}>
                    {[1, 2, 3, 4, 5].map((n) => <option key={n}>{n}</option>)}
                  </select>
                </label>
                <label>Counted
                  <select value={d.stop_scope} onChange={(e) => set({ stop_scope: e.target.value as PremiumDefinition["stop_scope"] })}>
                    <option value="STRATEGY">Across both sides</option>
                    <option value="PER_SIDE">For each side separately</option>
                  </select>
                </label>
              </div>
            </section>

            <section className="card">
              <h2>Holding, size and limits</h2>
              <div className="sb-row">
                <div className="sb-field">
                  <span>Holding</span>
                  <div className="sg-seg" role="group" aria-label="Holding">
                    <button type="button" className={overnight ? "on" : ""} onClick={() => pol({ holding: "OVERNIGHT" })}>Overnight (BTST)</button>
                    <button type="button" className={!overnight ? "on" : ""} onClick={() => { pol({ holding: "INTRADAY" }); if (d.entry_validity === "UNTIL_EXIT") set({ entry_validity: "SESSION" }); }}>Intraday</button>
                  </div>
                </div>
                {overnight
                  ? <label>Exit next trading day at <input type="time" min="09:15" max="15:30" value={p.exit_next_day_at} onChange={(e) => pol({ exit_next_day_at: e.target.value })} /></label>
                  : <label>Square-off <input type="time" min="09:25" max="15:30" value={p.square_off ?? ""} placeholder="Settings" onChange={(e) => pol({ square_off: e.target.value || null })} /></label>}
              </div>
              <div className="sb-row">
                <label>Size
                  <select value={p.sizing} onChange={(e) => pol({ sizing: e.target.value as TradePolicy["sizing"], risk_budget_inr: e.target.value === "RISK_BUDGET" ? p.risk_budget_inr ?? 2500 : p.risk_budget_inr })}>
                    <option value="FIXED_LOTS">Fixed lots</option>
                    <option value="RISK_BUDGET">From a rupee risk budget</option>
                  </select>
                </label>
                <label>{p.sizing === "FIXED_LOTS" ? "Lots" : "At most lots"} <input type="number" min={1} max={50} value={p.lots} onChange={(e) => pol({ lots: Number(e.target.value) })} /></label>
                {p.sizing === "RISK_BUDGET" && (
                  <label>Risk budget (₹) <input type="number" min={100} step={100} value={p.risk_budget_inr ?? ""} onChange={(e) => pol({ risk_budget_inr: Number(e.target.value) })} /></label>
                )}
                <label>Trades a day
                  <select value={p.max_trades_per_day ?? 0} onChange={(e) => pol({ max_trades_per_day: Number(e.target.value) || null })}>
                    <option value={0}>Settings limit</option>
                    {[1, 2, 3, 4, 5, 6, 8, 10].map((n) => <option key={n} value={n}>{n}</option>)}
                  </select>
                </label>
              </div>
              <p className="muted small">
                These trades have their own daily limit: they do not use up the trade limit of the other strategies. The premium must fit the paper
                capital still free. An overnight stop is not guaranteed: a gap below it fills at the next bid.
              </p>
            </section>
          </div>
          <section className="card sb-preview">
            <h2>How it trades</h2>
            <ol className="sg-list">{sentences(d).map((x) => <li key={x}>{x}</li>)}</ol>
            <p className="muted small">Paper only: nothing is sent to a broker. Today's selection and triggers show on Paper Trading.</p>
          </section>
        </div>
      )}
    </div>
  );
}

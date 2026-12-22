import { useEffect, useState } from "react";
import { useConfirm, useToast } from "../components/Dialogs";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, type FyersStatus, type SettingsOut, type StrategyCatalogue, type TelegramStatus } from "../lib/api";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

const FYERS_MESSAGES: Record<string, string> = {
  connected: "FYERS connected.",
  expired_state: "The FYERS login took too long or was not started here. Try Connect again.",
  exchange_failed: "FYERS rejected the login code. Check the app ID, secret and redirect URI.",
  missing_code: "FYERS did not return a login code.",
};

type Num = Record<string, number>;

function errorText(e: unknown): string {
  if (e instanceof ApiError && Array.isArray(e.details)) {
    return (e.details as { loc: unknown[]; msg: string }[]).map((d) => `${d.loc.slice(-1)}: ${d.msg}`).join("; ");
  }
  return (e as Error).message;
}

export function Settings() {
  const settings = useApi<SettingsOut>("/settings");
  const fyers = useApi<FyersStatus>("/integrations/fyers/status");
  const [params, setParams] = useSearchParams();
  const fyersMsg = params.get("fyers");

  return (
    <>
      <h1>Settings {settings.data && <span className="muted small">version {settings.data.version}</span>}</h1>
      {fyersMsg && (
        <p className={fyersMsg === "connected" ? "notice" : "error"}>
          {FYERS_MESSAGES[fyersMsg] ?? fyersMsg} <button className="link" onClick={() => setParams({})}>Dismiss</button>
        </p>
      )}
      {settings.error && <p className="error">{settings.error}</p>}
      {settings.data && (
        <div className="grid">
          <RiskCard data={settings.data} onSaved={settings.setData} />
          <CapitalCard data={settings.data} onSaved={settings.setData} />
          <AlertsCard data={settings.data} onSaved={settings.setData} />
          <FixedCard />
          <ContextCard data={settings.data} onSaved={settings.setData} />
          <OptionsCard data={settings.data} onSaved={settings.setData} />
          <StrategiesCard data={settings.data} onSaved={settings.setData} />
        </div>
      )}
      <FyersCard status={fyers.data} error={fyers.error} />
    </>
  );
}

function RiskCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const risk = data.config.risk as Num;
  const [form, setForm] = useState<Num>(risk);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setForm(risk), [risk]);
  const capital = (data.config.capital as Num).initial_capital_inr;
  const fields: [string, string, number, number, number][] = [
    ["max_trades_per_day", "Trades per day (max 2)", 1, 2, 1],
    ["slippage_gap_buffer_pct_of_stop", "Gap buffer, % of stop distance (min 20)", 20, 100, 5],
  ];
  const changed = fields.some(([k]) => form[k] !== risk[k]);

  async function save() {
    const diff = fields.filter(([k]) => form[k] !== risk[k]).map(([k, label]) => `${label}: ${risk[k]} → ${form[k]}`);
    if (!(await confirm({ title: "Change risk limits?", details: diff, confirmLabel: "Save changes" }))) return;
    try {
      const values = Object.fromEntries(fields.map(([k]) => [k, form[k]]));
      onSaved(await api<SettingsOut>("/settings/risk", { method: "PUT", body: { values, confirm: true } }));
      toast("success", "Settings saved");
      setError(null);
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card">
      <h2>Risk limits</h2>
      <p className="muted small">Limits can be made stricter than the approved spec values, never looser.</p>
      {fields.map(([k, label, min, max, step]) => (
        <label key={k}>{label}
          <input type="number" min={min} max={max} step={step} value={form[k]}
                 onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })} />
        </label>
      ))}
      <p className="muted small">
        Always 1 lot per trade; no rupee loss cap per trade or per day. The lot must fit in the ₹{capital.toLocaleString("en-IN")} paper capital.
        Target is a 2R reference; the stop trails behind crossed pivots.
      </p>
      {error && <p className="error">{error}</p>}
      <button disabled={!changed} onClick={() => void save()}>Save risk limits</button>
    </section>
  );
}

function CapitalCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const current = (data.config.capital as Num).initial_capital_inr;
  const [value, setValue] = useState(current);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setValue(current), [current]);

  async function save() {
    if (!(await confirm({ title: "Change paper capital?", message: "One lot must fit in the capital.",
      details: [`Capital: ₹${current.toLocaleString("en-IN")} → ₹${value.toLocaleString("en-IN")}`], confirmLabel: "Save capital" }))) return;
    try {
      onSaved(await api<SettingsOut>("/settings/capital", { method: "PUT", body: { values: { initial_capital_inr: value }, confirm: true } }));
      toast("success", "Settings saved");
      setError(null);
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card">
      <h2>Capital</h2>
      <label>Paper capital (₹)
        <input type="number" min={10000} step={10000} value={value} onChange={(e) => setValue(Number(e.target.value))} />
      </label>
      {error && <p className="error">{error}</p>}
      <button disabled={value === current} onClick={() => void save()}>Save capital</button>
    </section>
  );
}

function AlertsCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const alerts = data.config.alerts as Record<string, boolean>;
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const toast = useToast();
  const tg = useApi<TelegramStatus>("/integrations/telegram/status");

  async function test() {
    try {
      await api("/integrations/telegram/test", { method: "POST" });
      setNote("Test message sent."); setError(null); tg.reload();
      toast("success", "Test message sent");
    } catch (e) { setError(errorText(e)); toast("error", "Test message failed", errorText(e)); }
  }

  async function toggle(key: string) {
    try {
      onSaved(await api<SettingsOut>("/settings/alerts", { method: "PUT", body: { values: { [key]: !alerts[key] } } }));
      setError(null);
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card">
      <h2>Alerts</h2>
      <label className="check"><input type="checkbox" checked={alerts.telegram_enabled} onChange={() => void toggle("telegram_enabled")} /> Telegram alerts</label>
      <p className="small muted">
        {tg.data?.configured
          ? <>Bot configured{tg.data.last_sent_at ? ` · last sent ${new Date(tg.data.last_sent_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}` : ""}. <button className="link" onClick={() => void test()}>Send a test message</button></>
          : <>Not configured: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env and restart. Alerts are still stored and shown on the Paper page.</>}
      </p>
      {note && <p className="notice small">{note}</p>}
      <label className="check"><input type="checkbox" checked={alerts.dashboard_enabled} onChange={() => void toggle("dashboard_enabled")} /> Dashboard alerts</label>
      {error && <p className="error">{error}</p>}
    </section>
  );
}

function FixedCard() {
  return (
    <section className="card">
      <h2>Fixed in V1</h2>
      <ul className="plain">
        <li>Paper trading only; live orders cannot be enabled</li>
        <li>No naked option selling; credit spreads only, sized by strike width</li>
        <li>Long options sized by loss at the stop; a stop is required</li>
        <li>Unrealised P&amp;L and estimated charges count toward risk</li>
      </ul>
    </section>
  );
}

function FyersCard({ status, error }: { status: FyersStatus | null; error: string | null }) {
  const [busy, setBusy] = useState(false);
  const [connectError, setConnectError] = useState<string | null>(null);

  async function connect() {
    setBusy(true);
    try {
      const { login_url } = await api<{ login_url: string }>("/integrations/fyers/connect", { method: "POST" });
      window.location.assign(login_url);
    } catch (e) {
      setConnectError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <section className="card wide">
      <h2>FYERS connection</h2>
      {error && <p className="error">{error}</p>}
      {status && (
        <>
          <p>
            Status: <Status value={status.authenticated ? "connected" : "not connected"} />
            {status.expires_at && <span className="muted"> · valid until {new Date(status.expires_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })} IST</span>}
          </p>
          <p className="muted small">FYERS tokens expire every day at 06:30 IST. Register this redirect URI on your FYERS app: <code>{status.redirect_uri}</code></p>
          {!status.configured && <p className="error">Set FYERS_CLIENT_ID and FYERS_SECRET_KEY in .env, then restart the stack.</p>}
          {connectError && <p className="error">{connectError}</p>}
          <button disabled={!status.configured || busy} onClick={() => void connect()}>{status.authenticated ? "Reconnect FYERS" : "Connect FYERS"}</button>
        </>
      )}
    </section>
  );
}

const CONTEXT_FIELDS: [string, string, number][] = [
  ["cpr_class_lookback_days", "CPR width lookback (sessions)", 1],
  ["cpr_narrow_below_percentile", "Narrow CPR below percentile", 1],
  ["cpr_wide_above_percentile", "Wide CPR above percentile", 1],
  ["cpr_very_wide_above_percentile", "Very wide CPR above percentile", 1],
  ["virgin_max_wick_entries", "Virgin CPR: max wick entries", 1],
  ["virgin_max_age_days", "Virgin CPR: max age (sessions)", 1],
  ["gap_min_size_pct", "Gap: minimum size %", 0.05],
  ["gap_big_size_pct", "Gap: big gap %", 0.05],
  ["gap_max_days_open", "Gap: max days open", 1],
  ["swing_daily_bars", "Swing bars each side (daily)", 1],
  ["swing_intraday_bars", "Swing bars each side (5m)", 1],
  ["near_level_tolerance_pct", "\"Near a level\" tolerance %", 0.01],
  ["candle_finalization_grace_seconds", "Candle finalisation grace (s)", 1],
  ["feed_stale_seconds", "Feed stale after (s)", 1],
];

function ContextCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const current = data.config.context as Num;
  const [form, setForm] = useState<Num>(current);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setForm(current), [current]);
  const diff = CONTEXT_FIELDS.filter(([k]) => form[k] !== current[k]);

  async function save() {
    const lines = diff.map(([k, label]) => `${label}: ${current[k]} → ${form[k]}`);
    if (!(await confirm({ title: "Change strategy-rule parameters?", message: "These are approved rulebook values (§2). Every strategy uses them.",
      details: lines, confirmLabel: "Save changes", tone: "warning" }))) return;
    try {
      const values = Object.fromEntries(diff.map(([k]) => [k, form[k]]));
      onSaved(await api<SettingsOut>("/settings/context", { method: "PUT", body: { values, confirm: true } }));
      toast("success", "Settings saved");
      setError(null);
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card wide">
      <h2>Market context parameters</h2>
      <p className="muted small">Approved 2026-12-20 (strategy rulebook §2). Pivot and CPR formulas are fixed (floor pivots). Changes are versioned and audited.</p>
      <div className="form-grid">
        {CONTEXT_FIELDS.map(([k, label, step]) => (
          <label key={k}>{label}
            <input type="number" step={step} value={form[k]} onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })} />
          </label>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      <button disabled={diff.length === 0} onClick={() => void save()}>Save context parameters</button>
    </section>
  );
}

function StrategiesCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const catalogue = useApi<StrategyCatalogue>("/strategies");
  const enabled = (data.config.strategies?.enabled as string[] | undefined) ?? [];
  const [error, setError] = useState<string | null>(null);

  async function toggle(id: string, name: string) {
    const on = enabled.includes(id);
    const next = on ? enabled.filter((x) => x !== id) : [...enabled, id];
    if (!(await confirm({ title: `${on ? "Disable" : "Enable"} ${name}?`,
      message: on ? "It stops emitting signals." : "It starts emitting paper signals from the next final 5-minute candle.",
      confirmLabel: on ? "Disable" : "Enable", tone: on ? "warning" : "success" }))) return;
    try {
      onSaved(await api<SettingsOut>("/settings/strategies", { method: "PUT", body: { values: { enabled: next }, confirm: true } }));
      toast("success", "Settings saved");
      setError(null);
      catalogue.reload();
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card wide">
      <h2>Strategies {catalogue.data && <span className="muted small">rulebook v{catalogue.data.rulebook_version}</span>}</h2>
      <p className="muted small">
        All strategies start disabled. Enabled strategies emit paper signals only; disabled ones can still be replayed as research.
        Changes are versioned and audited.
      </p>
      {catalogue.error && <p className="error">{catalogue.error}</p>}
      {catalogue.data && (
        <table>
          <thead><tr><th>On</th><th>ID</th><th>Strategy</th><th>Side</th><th>Rule</th><th>Status</th><th>Cross-index</th></tr></thead>
          <tbody>
            {catalogue.data.strategies.map((s) => (
              <tr key={s.strategy_id}>
                <td><input type="checkbox" aria-label={`Enable ${s.name}`} checked={enabled.includes(s.strategy_id)}
                           onChange={() => void toggle(s.strategy_id, s.name)} /></td>
                <td>{s.strategy_id}</td>
                <td>{s.name} <span className="muted small">p. {s.source_pages}</span></td>
                <td>{s.direction}</td>
                <td>{s.version}</td>
                <td><Status value={s.status === "READY" ? (s.emits_signals ? "enabled" : "disabled") : s.status.toLowerCase()} /></td>
                <td className="small">{s.cross_index.replaceAll("_", " ").toLowerCase()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}

const OPTION_NUM_FIELDS: [string, string, number][] = [
  ["max_lots", "Max lots per trade", 1],
  ["min_days_to_expiry", "Min days to expiry (0 = nearest, incl. expiry day)", 1],
  ["max_bid_ask_spread_pct", "Max bid-ask spread, % of mid", 0.1],
  ["min_open_interest", "Min open interest (units)", 1000],
  ["min_volume", "Min volume today (units)", 1000],
  ["min_premium_inr", "Min premium (₹)", 1],
  ["max_premium_inr", "Max premium (₹)", 10],
  ["max_quote_age_seconds", "Max quote age (s)", 1],
  ["entry_slippage_ticks", "Entry slippage (ticks)", 1],
  ["min_stop_to_spread_multiple", "Stop must be ≥ N × bid-ask spread", 0.5],
  ["spread_width_strikes", "Credit spread width (strikes)", 1],
  ["brokerage_per_order_inr", "Brokerage per order (₹)", 1],
  ["risk_free_rate_pct", "Risk-free rate for repricing (%)", 0.25],
  ["max_signal_age_seconds", "Max signal age (s)", 30],
];

function OptionsCard({ data, onSaved }: { data: SettingsOut; onSaved: (s: SettingsOut) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  const current = data.config.options as Record<string, unknown>;
  const [form, setForm] = useState<Record<string, unknown>>(current);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setForm(current), [current]);
  const keys = [...OPTION_NUM_FIELDS.map(([k]) => k), "default_strike_selection", "spread_short_strike", "modes",
    "reprice_stop_at_square_off"];
  const diff = keys.filter((k) => JSON.stringify(form[k]) !== JSON.stringify(current[k]));
  const modes = (form.modes as string[]) ?? [];

  function toggleMode(m: string) {
    setForm({ ...form, modes: modes.includes(m) ? modes.filter((x) => x !== m) : [...modes, m] });
  }

  async function save() {
    const lines = diff.map((k) => `${k}: ${JSON.stringify(current[k])} → ${JSON.stringify(form[k])}`);
    if (!(await confirm({ title: "Change option selection?", message: "This changes which option setups the risk engine sees.",
      details: lines, confirmLabel: "Save changes" }))) return;
    try {
      const values = Object.fromEntries(diff.map((k) => [k, form[k]]));
      onSaved(await api<SettingsOut>("/settings/options", { method: "PUT", body: { values, confirm: true } }));
      toast("success", "Settings saved");
      setError(null);
    } catch (e) { setError(errorText(e)); toast("error", "Not saved", errorText(e)); }
  }

  return (
    <section className="card wide">
      <h2>Option selection</h2>
      <p className="muted small">
        Spec §10.3. Modes are tried in order; the first setup the risk engine allows is selected. The long-option stop is
        the option repriced (Black-Scholes, bid-implied volatility) at the strategy's spot stop, plus the {String((data.config.risk as Num).slippage_gap_buffer_pct_of_stop)}% gap buffer.
      </p>
      <div className="form-grid">
        <label className="check"><input type="checkbox" checked={modes.includes("BUY_OPTIONS")} onChange={() => toggleMode("BUY_OPTIONS")} /> Buy options (CE/PE)</label>
        <label className="check"><input type="checkbox" checked={modes.includes("DEFINED_RISK_SELLING")} onChange={() => toggleMode("DEFINED_RISK_SELLING")} /> Credit spreads</label>
        <label>Strike (long options)
          <select value={String(form.default_strike_selection)} onChange={(e) => setForm({ ...form, default_strike_selection: e.target.value })}>
            <option>ATM</option><option>ITM1</option><option>OTM1</option>
          </select>
        </label>
        <label>Short strike (spreads)
          <select value={String(form.spread_short_strike)} onChange={(e) => setForm({ ...form, spread_short_strike: e.target.value })}>
            <option>ATM</option><option>OTM1</option>
          </select>
        </label>
        <label className="check"><input type="checkbox" checked={Boolean(form.reprice_stop_at_square_off)}
               onChange={() => setForm({ ...form, reprice_stop_at_square_off: !form.reprice_stop_at_square_off })} /> Reprice stop with time value left at square-off (conservative)</label>
        {OPTION_NUM_FIELDS.map(([k, label, step]) => (
          <label key={k}>{label}
            <input type="number" step={step} value={Number(form[k])} onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })} />
          </label>
        ))}
      </div>
      {error && <p className="error">{error}</p>}
      <button disabled={diff.length === 0 || modes.length === 0} onClick={() => void save()}>Save option settings</button>
    </section>
  );
}

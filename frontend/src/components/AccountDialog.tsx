// A strategy's own paper account and limits (spec v1.11): asked when a strategy is switched on for paper trading,
// editable later, and given per strategy when a backtest is started.
import { useEffect, useRef, useState } from "react";
import { maxTradesFor, type StrategyAccount } from "../lib/api";

export function accountProblem(a: StrategyAccount, sid: string): string | null {
  if (!Number.isFinite(a.capital_inr) || a.capital_inr < 10_000 || a.capital_inr > 100_000_000) return "Capital must be ₹10,000 to ₹10,00,00,000.";
  const max = maxTradesFor(sid);
  if (!Number.isInteger(a.max_trades_per_day) || a.max_trades_per_day < 1 || a.max_trades_per_day > max) return `Trades a day must be 1 to ${max}.`;
  if (!Number.isInteger(a.gap_buffer_pct_of_stop) || a.gap_buffer_pct_of_stop < 20 || a.gap_buffer_pct_of_stop > 100) return "Gap buffer must be 20% to 100%.";
  return null;
}

export const accountText = (a: StrategyAccount) =>
  `₹${a.capital_inr.toLocaleString("en-IN")} · ${a.max_trades_per_day} trade${a.max_trades_per_day > 1 ? "s" : ""}/day · gap buffer ${a.gap_buffer_pct_of_stop}%`;

/** The three inputs, laid out in a row (compact) or stacked. */
export function AccountFields({ sid, value, onChange, compact = false }: {
  sid: string; value: StrategyAccount; onChange: (a: StrategyAccount) => void; compact?: boolean;
}) {
  const max = maxTradesFor(sid);
  const set = (patch: Partial<StrategyAccount>) => onChange({ ...value, ...patch });
  return (
    <div className={compact ? "acct-fields compact" : "acct-fields"}>
      <label>Capital (₹)
        <input type="number" min={10000} step={10000} value={value.capital_inr} onChange={(e) => set({ capital_inr: Number(e.target.value) })} />
      </label>
      <label>Trades a day
        <select value={value.max_trades_per_day} onChange={(e) => set({ max_trades_per_day: Number(e.target.value) })}>
          {Array.from({ length: max }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <label>Gap buffer (% of stop)
        <input type="number" min={20} max={100} step={5} value={value.gap_buffer_pct_of_stop} onChange={(e) => set({ gap_buffer_pct_of_stop: Number(e.target.value) })} />
      </label>
    </div>
  );
}

export function AccountDialog({ sid, name, title, message, confirmLabel, initial, onClose }: {
  sid: string; name: string; title: string; message: string; confirmLabel: string; initial: StrategyAccount;
  onClose: (a: StrategyAccount | null) => void;
}) {
  const [a, setA] = useState<StrategyAccount>(initial);
  const first = useRef<HTMLDivElement>(null);
  const problem = accountProblem(a, sid);
  useEffect(() => {
    first.current?.querySelector("input")?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="dlg-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(null); }}>
      <form className="dlg acct-dlg" role="dialog" aria-modal="true" aria-labelledby="acct-title"
            onSubmit={(e) => { e.preventDefault(); if (!problem) onClose(a); }}>
        <h2 id="acct-title">{title}</h2>
        <div className="dlg-msg">{message}</div>
        <div className="acct-name">{name} <span>{sid}</span></div>
        <div ref={first}><AccountFields sid={sid} value={a} onChange={setA} /></div>
        <p className="muted small">
          Each strategy trades from its own paper capital, carried day to day with its own net P&amp;L. Every trade is one lot, which
          must fit the capital still free. The gap buffer adds this share of the stop distance to the planned loss of a long option.
        </p>
        {problem && <p className="error">{problem}</p>}
        <div className="dlg-actions">
          <button type="button" className="secondary" onClick={() => onClose(null)}>Cancel</button>
          <button type="submit" className="dlg-ok success" disabled={!!problem}>{confirmLabel}</button>
        </div>
      </form>
    </div>
  );
}

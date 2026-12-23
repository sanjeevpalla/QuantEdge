// Index futures strategy builder: planned, not built (owner request 2026-12-23). The page shows the shape the form
// will take; nothing can be saved, backtested or paper traded yet, and no futures data is fetched.
import { Link } from "react-router-dom";

export function FuturesBuilder() {
  return (
    <div className="sb eq">
      <div className="sb-head">
        <div>
          <h1>New futures strategy</h1>
          <p className="muted small">
            Strategies that buy and sell index futures (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY) in paper and in backtests. This is planned
            for a later version: QuantEdge does not yet store futures prices, stream futures quotes or model futures margin, so this form
            cannot be saved.
          </p>
        </div>
        <div className="sb-actions">
          <Link to="/strategies" className="sb-cancel">Cancel</Link>
          <button type="button" disabled title="Futures strategies are not available yet">Save strategy</button>
        </div>
      </div>
      <div className="eq-banner" role="note">
        <b>Coming later</b>
        <span>The fields below show what a futures strategy will set. They are a preview and are switched off.</span>
      </div>
      <div className="sb-body">
        <fieldset className="sb-form eq-form" disabled aria-disabled="true">
          <section className="card">
            <h2>About</h2>
            <div className="sb-row">
              <label>Name <input placeholder="e.g. NIFTY futures CPR breakout" /></label>
              <label style={{ flex: 1 }}>Description <input placeholder="What the strategy does" style={{ width: "100%" }} /></label>
            </div>
          </section>
          <section className="card">
            <h2>Contract</h2>
            <div className="sb-row">
              <label>Index <select><option>NIFTY</option><option>BANKNIFTY</option><option>FINNIFTY</option><option>MIDCPNIFTY</option></select></label>
              <label>Expiry <select><option>Current month</option><option>Next month</option></select></label>
              <label>Roll <select><option>Before expiry day</option><option>On expiry day</option></select></label>
            </div>
          </section>
          <section className="card">
            <h2>Entry</h2>
            <p className="muted small">Conditions on the index or the futures chart: candles, previous-day levels, CPR and pivots, moving averages, RSI.</p>
            <div className="sb-row">
              <label>When <select><option>candle close</option></select></label>
              <label>is <select><option>above</option><option>below</option></select></label>
              <label>than <select><option>previous day high</option><option>CPR top</option><option>EMA 20</option></select></label>
              <label>Side <select><option>Long</option><option>Short</option><option>Both</option></select></label>
            </div>
          </section>
          <section className="card">
            <h2>Exit and size</h2>
            <div className="sb-row">
              <label>Stop <select><option>points from entry</option><option>signal candle low/high</option><option>ATR multiple</option></select></label>
              <label>Target <select><option>2R</option><option>none</option></select></label>
              <label>Holding <select><option>Intraday</option><option>Overnight</option></select></label>
              <label>Lots <input type="number" defaultValue={1} /></label>
            </div>
            <p className="muted small">Capital and daily limits will be set per strategy when it is backtested or switched on, as for options strategies.</p>
          </section>
        </fieldset>
        <section className="card sb-preview">
          <h2>What it will need</h2>
          <ul className="sg-list">
            <li>Futures contracts in the instrument master and stored futures price history, with gaps recorded, never filled.</li>
            <li>Live futures quotes for paper fills at the bid/ask.</li>
            <li>Margin (SPAN and exposure), futures charges and rollover rules.</li>
            <li>A futures paper engine and backtest replay, with its own spec section.</li>
          </ul>
          <p className="muted small">Until then, build index-signal or options strategies on the Index and Options tabs.</p>
        </section>
      </div>
    </div>
  );
}

// Equity (NSE cash) strategy builder: planned, not built (owner decision 2026-12-23). The page shows the shape the
// form will take; nothing can be saved, backtested or paper traded yet, and no stock data is fetched.
import { Link } from "react-router-dom";

const UNIVERSES = ["NIFTY 50", "NIFTY Next 50", "NIFTY 100", "NIFTY 500", "My own list"];

export function EquityBuilder() {
  return (
    <div className="sb eq">
      <div className="sb-head">
        <div>
          <h1>New equity strategy</h1>
          <p className="muted small">
            Strategies that buy and sell NSE stocks (cash segment) in paper and in backtests. This is planned for a later version:
            QuantEdge does not yet store stock prices, stream stock quotes or run an equity paper engine, so this form cannot be saved.
          </p>
        </div>
        <div className="sb-actions">
          <Link to="/strategies" className="sb-cancel">Cancel</Link>
          <button type="button" disabled title="Equity strategies are not available yet">Save strategy</button>
        </div>
      </div>
      <div className="eq-banner" role="note">
        <b>Coming later</b>
        <span>The fields below show what an equity strategy will set. They are a preview and are switched off.</span>
      </div>
      <div className="sb-body">
        <fieldset className="sb-form eq-form" disabled aria-disabled="true">
          <section className="card">
            <h2>About</h2>
            <div className="sb-row">
              <label>Name <input placeholder="e.g. 20-day breakout" /></label>
              <label style={{ flex: 1 }}>Description <input placeholder="What the strategy does" style={{ width: "100%" }} /></label>
            </div>
          </section>
          <section className="card">
            <h2>Stocks to scan</h2>
            <div className="sb-row">
              <label>Universe <select>{UNIVERSES.map((u) => <option key={u}>{u}</option>)}</select></label>
              <label>Timeframe <select><option>5 minutes</option><option>15 minutes</option><option>Daily</option></select></label>
              <label>Side <select><option>Buy only</option><option>Buy and short (intraday)</option></select></label>
            </div>
          </section>
          <section className="card">
            <h2>Entry</h2>
            <p className="muted small">Conditions on each stock's own chart, like the index rules of an options strategy: candles, previous-day levels, moving averages, RSI, volume.</p>
            <div className="sb-row">
              <label>When <select><option>candle close</option></select></label>
              <label>is <select><option>above</option><option>below</option></select></label>
              <label>than <select><option>20-day high</option><option>previous day high</option><option>EMA 20</option></select></label>
            </div>
          </section>
          <section className="card">
            <h2>Exit and size</h2>
            <div className="sb-row">
              <label>Stop <select><option>% below entry</option><option>previous candle low</option><option>ATR multiple</option></select></label>
              <label>Target <select><option>2R</option><option>none</option></select></label>
              <label>Holding <select><option>Intraday (MIS)</option><option>Delivery (CNC)</option></select></label>
              <label>Size <select><option>Rupees at risk per trade</option><option>Fixed shares</option></select></label>
            </div>
            <p className="muted small">Capital and daily limits will be set per strategy when it is backtested or switched on, as for options strategies.</p>
          </section>
        </fieldset>
        <section className="card sb-preview">
          <h2>What it will need</h2>
          <ul className="sg-list">
            <li>Stock contract list and daily/intraday price history for the chosen universe, with gaps recorded, never filled.</li>
            <li>Live stock quotes for paper fills at the bid/ask.</li>
            <li>NSE cash charges (STT, exchange, stamp duty, GST) and intraday square-off times.</li>
            <li>An equity paper engine and backtest replay, with its own spec section.</li>
          </ul>
          <p className="muted small">Until then, build options strategies on the Options tab.</p>
        </section>
      </div>
    </div>
  );
}

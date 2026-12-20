import { useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries, createChart, LineStyle,
  type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp,
} from "lightweight-charts";
import { useApi } from "../lib/useApi";
import { Status } from "../components/Status";

type Underlying = "NIFTY" | "BANKNIFTY";
interface CandlesOut {
  candles: { ts: string; open: number; high: number; low: number; close: number }[];
  sources: Record<string, string>;
  coverage: Record<string, string>;
}
type Ctx = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

const IST_OFFSET = 330 * 60; // the chart library shows UTC; shift so the axis reads IST
const todayIst = () => new Date(Date.now() + IST_OFFSET * 1000).toISOString().slice(0, 10);

const GROUPS = {
  core: { label: "PDH / PDL / CPR", color: "#1f5fbf" },
  pivots: { label: "Daily pivots", color: "#8a5a00" },
  weekly: { label: "Weekly pivots", color: "#7a4cc2" },
  virgin: { label: "Virgin CPRs", color: "#0f7d6e" },
  gaps: { label: "Open gaps", color: "#b42318" },
  day: { label: "Day high / low", color: "#475467" },
} as const;
type Group = keyof typeof GROUPS;

function levelsFrom(ctx: Ctx | null): { group: Group; title: string; price: number; style?: LineStyle }[] {
  if (!ctx) return [];
  const out: { group: Group; title: string; price: number; style?: LineStyle }[] = [];
  const n = (v: string | undefined) => (v === undefined ? NaN : Number(v));
  if (ctx.previous_day) {
    out.push({ group: "core", title: "PDH", price: n(ctx.previous_day.high) });
    out.push({ group: "core", title: "PDL", price: n(ctx.previous_day.low) });
  }
  if (ctx.cpr) {
    out.push({ group: "core", title: "CPR top", price: n(ctx.cpr.top), style: LineStyle.Dashed });
    out.push({ group: "core", title: "Pivot", price: n(ctx.cpr.pivot), style: LineStyle.Dotted });
    out.push({ group: "core", title: "CPR bottom", price: n(ctx.cpr.bottom), style: LineStyle.Dashed });
  }
  for (const [period, group] of [["daily", "pivots"], ["weekly", "weekly"]] as const) {
    const p = ctx.pivots?.[period];
    if (!p) continue;
    for (const k of ["r1", "r2", "r3", "s1", "s2", "s3"]) {
      out.push({ group, title: `${period === "weekly" ? "W " : ""}${k.toUpperCase()}`, price: n(p[k]), style: LineStyle.Dotted });
    }
  }
  for (const v of ctx.virgin_cprs ?? []) {
    if (!v.eligible) continue;
    out.push({ group: "virgin", title: `VCPR ${v.session.slice(5)} top`, price: n(v.top), style: LineStyle.Dashed });
    out.push({ group: "virgin", title: `VCPR ${v.session.slice(5)} bot`, price: n(v.bottom), style: LineStyle.Dashed });
  }
  for (const g of ctx.gaps?.open_prior ?? []) out.push({ group: "gaps", title: `Gap ${g.session.slice(5)}`, price: n(g.border) });
  if (ctx.today) {
    out.push({ group: "day", title: "Day high", price: n(ctx.today.high), style: LineStyle.SparseDotted });
    out.push({ group: "day", title: "Day low", price: n(ctx.today.low), style: LineStyle.SparseDotted });
  }
  return out.filter((l) => Number.isFinite(l.price));
}

export function Chart() {
  const [underlying, setUnderlying] = useState<Underlying>("NIFTY");
  const [day, setDay] = useState(todayIst());
  const [days, setDays] = useState(1);
  const [shown, setShown] = useState<Record<Group, boolean>>({ core: true, pivots: true, weekly: false, virgin: true, gaps: true, day: true });
  const live = day === todayIst();
  const candles = useApi<CandlesOut>(`/market/candles?underlying=${underlying}&date=${day}&days=${days}`, live ? 30_000 : undefined);
  const ctx = useApi<Ctx>(`/market/context?underlying=${underlying}&date=${day}&intraday=true`, live ? 60_000 : undefined);

  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const series = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const lines = useRef<IPriceLine[]>([]);

  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { color: "#ffffff" }, textColor: "#344054", fontSize: 12 },
      grid: { vertLines: { color: "#f2f4f7" }, horzLines: { color: "#f2f4f7" } },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#e4e7ec" },
      rightPriceScale: { borderColor: "#e4e7ec" },
    });
    series.current = c.addSeries(CandlestickSeries, {
      upColor: "#137a3f", downColor: "#b42318", borderVisible: false, wickUpColor: "#137a3f", wickDownColor: "#b42318",
    });
    chart.current = c;
    return () => { c.remove(); chart.current = null; series.current = null; lines.current = []; };
  }, []);

  useEffect(() => {
    if (!series.current || !candles.data) return;
    series.current.setData(candles.data.candles.map((b) => ({
      time: (Date.parse(b.ts) / 1000 + IST_OFFSET) as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close,
    })));
    chart.current?.timeScale().fitContent();
  }, [candles.data]);

  const levels = useMemo(() => levelsFrom(ctx.data), [ctx.data]);
  useEffect(() => {
    const s = series.current;
    if (!s) return;
    lines.current.forEach((l) => s.removePriceLine(l));
    lines.current = levels.filter((l) => shown[l.group]).map((l) => s.createPriceLine({
      price: l.price, title: l.title, color: GROUPS[l.group].color, lineWidth: 1,
      lineStyle: l.style ?? LineStyle.Solid, axisLabelVisible: true,
    }));
  }, [levels, shown]);

  const c = ctx.data;
  const empty = candles.data && candles.data.candles.length === 0;
  return (
    <>
      <h1>Live Chart</h1>
      <div className="toolbar">
        <select value={underlying} onChange={(e) => setUnderlying(e.target.value as Underlying)}>
          <option>NIFTY</option><option>BANKNIFTY</option>
        </select>
        <input type="date" value={day} max={todayIst()} onChange={(e) => setDay(e.target.value)} />
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 2, 3, 5].map((d) => <option key={d} value={d}>{d} day{d > 1 ? "s" : ""}</option>)}
        </select>
        {(Object.keys(GROUPS) as Group[]).map((g) => (
          <label key={g} className="check chip" style={{ borderColor: GROUPS[g].color }}>
            <input type="checkbox" checked={shown[g]} onChange={() => setShown({ ...shown, [g]: !shown[g] })} />
            {GROUPS[g].label}
          </label>
        ))}
        {live && <span className="muted small">refreshing every 30 s</span>}
      </div>
      {(candles.error || ctx.error) && <p className="error">{candles.error ?? ctx.error}</p>}
      <div className="chart-wrap">
        <div ref={box} className="chart" />
        {empty && <div className="chart-empty">No candles stored for this date. Connect FYERS and run a backfill, or pick an earlier date.</div>}
      </div>
      <div className="grid">
        <section className="card">
          <h2>Context for {day}</h2>
          {c?.cpr ? (
            <dl>
              <dt>Previous day</dt><dd>{c.previous_day.date}: H {c.previous_day.high} · L {c.previous_day.low} · C {c.previous_day.close}</dd>
              <dt>CPR</dt><dd>{c.cpr.bottom} – {c.cpr.top} (pivot {c.cpr.pivot})</dd>
              <dt>CPR width</dt><dd>{Number(c.cpr.width_pct).toFixed(3)}% · <b>{c.cpr.class.replace("_", " ").toLowerCase()}</b>{c.cpr.very_wide ? " · very wide" : ""}</dd>
              <dt>Virgin CPRs</dt><dd>{(c.virgin_cprs ?? []).filter((v: Ctx) => v.eligible).map((v: Ctx) => `${v.session} (${v.age_days}d)`).join(", ") || "none eligible"}</dd>
              <dt>Open gaps</dt><dd>{(c.gaps?.open_prior ?? []).map((g: Ctx) => `${g.direction} ${g.session} @ ${g.border}`).join(", ") || "none"}</dd>
              {c.gaps?.today && <><dt>Today's gap</dt><dd>{c.gaps.today.direction} {Number(c.gaps.today.size_pct).toFixed(2)}%{c.gaps.today.filled_at ? " · filled" : " · open"}</dd></>}
              {c.today && <><dt>Today</dt><dd>O {c.today.open} · H {c.today.high} · L {c.today.low} · last {c.today.last} ({c.today.candles} candles)</dd></>}
            </dl>
          ) : <p className="muted">{c ? "Not enough stored history to build context." : "Loading…"}</p>}
        </section>
        <section className="card">
          <h2>Data quality</h2>
          {candles.data && (
            <table className="compact">
              <thead><tr><th>Date</th><th>Candles from</th><th>History coverage</th></tr></thead>
              <tbody>{Object.entries(candles.data.sources).map(([d, src]) => (
                <tr key={d}><td>{d}</td><td>{src === "FYERS" ? "FYERS history" : "Live feed"}</td>
                  <td><Status value={(candles.data!.coverage[d] ?? "not fetched").toLowerCase()} /></td></tr>
              ))}</tbody>
            </table>
          )}
          {c?.data_quality?.length ? <p className="error small">Flags: {c.data_quality.join(", ")}</p> : c && <p className="muted small">No data-quality flags.</p>}
        </section>
      </div>
    </>
  );
}

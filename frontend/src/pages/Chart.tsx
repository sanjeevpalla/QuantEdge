import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  CandlestickSeries, createChart, CrosshairMode, HistogramSeries, LineSeries, LineStyle,
  type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type SeriesType, type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { api } from "../lib/api";
import { useApi } from "../lib/useApi";
import { bollinger, ema, macd, rsi, sma, type Series } from "../lib/indicators";

// ---- constants ---------------------------------------------------------------------------------------------------
const SYMBOLS = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"] as const;
type Sym = (typeof SYMBOLS)[number];
const TFS = ["1m", "3m", "5m", "15m", "30m", "1h", "4h", "1D"] as const;
type Tf = (typeof TFS)[number];
const TF_MINUTES: Record<Tf, number> = { "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1D": 0 };
const TF_DAYS: Record<Tf, number> = { "1m": 2, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 180, "1D": 400 };

const IST_OFFSET = 330 * 60; // the chart library shows UTC; shift so the axis reads IST
const SESSION_OPEN = (9 * 60 + 15) * 60;
const SESSION_CLOSE = (15 * 60 + 30) * 60;
const todayIst = () => new Date(Date.now() + IST_OFFSET * 1000).toISOString().slice(0, 10);

// TradingView light theme
const THEME = {
  bg: "#ffffff", panel: "#f0f3fa", line: "#e0e3eb", text: "#131722", muted: "#787b86",
  up: "#089981", down: "#f23645", blue: "#2962ff", grid: "#f0f3fa", crosshair: "#9598a1", label: "#131722",
};

const INDICATORS = {
  ema9: { label: "EMA 9", color: "#2962ff" },
  ema21: { label: "EMA 21", color: "#ff9800" },
  sma50: { label: "SMA 50", color: "#e91e63" },
  bb: { label: "Bollinger Bands 20, 2", color: "#2196f3" },
  rsi: { label: "RSI 14", color: "#7e57c2" },
  macd: { label: "MACD 12, 26, 9", color: "#2962ff" },
} as const;
type Ind = keyof typeof INDICATORS;

const GROUPS = {
  core: { label: "PDH / PDL / CPR", color: "#1f5fbf" },
  pivots: { label: "Daily pivots", color: "#8a5a00" },
  weekly: { label: "Weekly pivots", color: "#7a4cc2" },
  virgin: { label: "Virgin CPRs", color: "#0f7d6e" },
  gaps: { label: "Open gaps", color: "#b42318" },
  day: { label: "Day high / low", color: "#475467" },
} as const;
type Group = keyof typeof GROUPS;

type Tool = "cursor" | "hline" | "trend";
interface Bar { time: number; open: number; high: number; low: number; close: number }
interface CandlesOut {
  candles: { ts: string; open: number; high: number; low: number; close: number }[];
  first_date: string;
  sources: Record<string, string>;
  coverage: Record<string, string>;
}
interface Quote { last: number; last_ts: string; live: boolean; prev_close: number | null; change: number | null; change_pct: number | null }
interface Drawings { hlines: number[]; trends: { t1: number; p1: number; t2: number; p2: number }[] }
type Ctx = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

// ---- helpers -----------------------------------------------------------------------------------------------------
const toBar = (b: CandlesOut["candles"][number]): Bar =>
  ({ time: Date.parse(b.ts) / 1000 + IST_OFFSET, open: b.open, high: b.high, low: b.low, close: b.close });

/** Chart-time start of the bar a tick at `epoch` (UTC seconds) belongs to; null outside the session. */
function bucketOf(epoch: number, tf: Tf): number | null {
  const local = epoch + IST_OFFSET;
  const midnight = Math.floor(local / 86400) * 86400;
  const sec = local - midnight;
  if (sec < SESSION_OPEN || sec >= SESSION_CLOSE) return null;
  const open = midnight + SESSION_OPEN;
  const n = TF_MINUTES[tf] * 60;
  return n === 0 ? open : open + Math.floor((local - open) / n) * n;
}

/** Older bars kept, `fresh` replaces its own span, live-built bars after it kept. */
function merge(old: Bar[], fresh: Bar[]): Bar[] {
  if (!fresh.length) return old;
  const first = fresh[0].time;
  const last = fresh[fresh.length - 1].time;
  return [...old.filter((b) => b.time < first), ...fresh, ...old.filter((b) => b.time > last)];
}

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

const fmt = (v: number | null | undefined, d = 2) =>
  v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });

const drawingsKey = (s: Sym, tf: Tf) => `qe.drawings.${s}.${tf}`;
function loadDrawings(s: Sym, tf: Tf): Drawings {
  try {
    const d = JSON.parse(localStorage.getItem(drawingsKey(s, tf)) ?? "");
    return { hlines: d.hlines ?? [], trends: d.trends ?? [] };
  } catch { return { hlines: [], trends: [] }; }
}
const lineData = (bars: Bar[], vals: Series) =>
  bars.flatMap((b, i) => (vals[i] === null ? [] : [{ time: b.time as UTCTimestamp, value: vals[i] as number }]));

function useStored<T>(key: string, initial: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try { const s = localStorage.getItem(key); return s ? { ...initial, ...JSON.parse(s) } : initial; } catch { return initial; }
  });
  return [v, (nv: T) => { setV(nv); localStorage.setItem(key, JSON.stringify(nv)); }];
}

// ---- component ---------------------------------------------------------------------------------------------------
const istDate = (t: number) => new Date((t + 19_800) * 1000).toISOString().slice(0, 10);

/** Initial view: the whole latest trading day for intraday timeframes up to 15m; a few sessions or months above. */
function latestView(bars: Bar[], tf: Tf): { from: number; to: number } {
  const n = bars.length;
  const pad = 4;
  if (tf === "1m" || tf === "3m" || tf === "5m" || tf === "15m") {
    const last = istDate(bars[n - 1].time);
    let first = n - 1;
    while (first > 0 && istDate(bars[first - 1].time) === last) first--;
    const full = tf === "1m" ? 375 : tf === "3m" ? 125 : tf === "5m" ? 75 : 25; // a full session, so a partial day keeps its scale
    return { from: Math.min(first, n - 1) - 0.5, to: Math.max(first + full, n + pad) - 0.5 };
  }
  const span = tf === "30m" ? 13 * 5 : tf === "1h" ? 7 * 10 : tf === "4h" ? 2 * 40 : 120;
  return { from: Math.max(0, n - span) - 0.5, to: n + pad - 0.5 };
}

export function Chart() {
  const [symbol, setSymbol] = useState<Sym>(() => (localStorage.getItem("qe.chart.symbol") as Sym) || "NIFTY");
  const [tf, setTf] = useState<Tf>(() => (localStorage.getItem("qe.chart.tf") as Tf) || "5m");
  const [day, setDay] = useState(todayIst());
  const [inds, setInds] = useStored<Record<Ind, boolean>>("qe.chart.indicators",
    { ema9: false, ema21: false, sma50: false, bb: false, rsi: false, macd: false });
  const [shown, setShown] = useStored<Record<Group, boolean>>("qe.chart.levels",
    { core: true, pivots: true, weekly: false, virgin: true, gaps: true, day: true });
  const [menu, setMenu] = useState<"ind" | "lvl" | null>(null);
  const [tool, setTool] = useState<Tool>("cursor");
  const [drawings, setDrawings] = useState<Drawings>(() => loadDrawings(symbol, tf));
  const [bars, setBars] = useState<Bar[]>([]);
  const [meta, setMeta] = useState<{ firstDate: string; sources: Record<string, string>; coverage: Record<string, string> } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [hover, setHover] = useState<Bar | null>(null);
  const [streamOk, setStreamOk] = useState(false);
  const [ticks, setTicks] = useState<Record<string, { p: number; t: number }>>({});

  const live = day === todayIst();
  const quotes = useApi<{ quotes: Record<string, Quote | null> }>("/market/quotes", 60_000);
  const ctx = useApi<Ctx>(`/market/context?underlying=${symbol}&date=${day}&intraday=true`, live ? 60_000 : undefined);

  useEffect(() => { localStorage.setItem("qe.chart.symbol", symbol); localStorage.setItem("qe.chart.tf", tf); }, [symbol, tf]);
  useEffect(() => { setDrawings(loadDrawings(symbol, tf)); }, [symbol, tf]);
  const saveDrawings = (d: Drawings) => { setDrawings(d); localStorage.setItem(drawingsKey(symbol, tf), JSON.stringify(d)); };

  // ---- chart objects
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const indSeries = useRef<ISeriesApi<SeriesType>[]>([]);
  const levelLines = useRef<IPriceLine[]>([]);
  const drawLines = useRef<IPriceLine[]>([]);
  const trendSeries = useRef<ISeriesApi<"Line">[]>([]);
  const barsRef = useRef<Bar[]>([]);
  barsRef.current = bars;
  const fitPending = useRef(true);

  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { color: THEME.bg }, textColor: THEME.text, fontSize: 12, panes: { separatorColor: THEME.line } },
      grid: { vertLines: { color: THEME.grid }, horzLines: { color: THEME.grid } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: THEME.crosshair, labelBackgroundColor: THEME.label },
        horzLine: { color: THEME.crosshair, labelBackgroundColor: THEME.label } },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: THEME.line, rightOffset: 8 },
      rightPriceScale: { borderColor: THEME.line },
    });
    candles.current = c.addSeries(CandlestickSeries, {
      upColor: THEME.up, downColor: THEME.down, borderVisible: false, wickUpColor: THEME.up, wickDownColor: THEME.down,
    });
    c.subscribeCrosshairMove((p: MouseEventParams<Time>) => {
      const d = candles.current && p.seriesData.get(candles.current);
      setHover(d && "open" in d ? { time: p.time as number, open: d.open, high: d.high, low: d.low, close: d.close } : null);
    });
    chart.current = c;
    return () => { c.remove(); chart.current = null; candles.current = null; indSeries.current = []; trendSeries.current = []; };
  }, []);

  // ---- data: initial window, periodic refresh of the newest window, older history on scroll
  const load = useCallback(async (end: string, days: number) =>
    api<CandlesOut>(`/market/candles?underlying=${symbol}&timeframe=${tf}&date=${end}&days=${days}`), [symbol, tf]);

  useEffect(() => {
    let cancelled = false;
    setBars([]); setMeta(null); setError(null); setLoading(true);
    shownFirst.current = null;
    fitPending.current = true;
    setHover(null);
    chart.current?.panes().forEach((_, i) => chart.current?.priceScale("right", i).applyOptions({ autoScale: true }));
    load(day, TF_DAYS[tf]).then((r) => {
      if (cancelled) return;
      setBars(r.candles.map(toBar));
      setMeta({ firstDate: r.first_date, sources: r.sources, coverage: r.coverage });
    }).catch((e: Error) => !cancelled && setError(e.message)).finally(() => !cancelled && setLoading(false));
    if (!live) return () => { cancelled = true; };
    const id = setInterval(() => {
      load(day, tf === "1D" ? 5 : 1).then((r) => !cancelled && setBars((old) => merge(old, r.candles.map(toBar)))).catch(() => undefined);
    }, tf === "1m" || tf === "3m" ? 60_000 : 120_000);
    return () => { cancelled = true; clearInterval(id); };
  }, [symbol, tf, day, live, load]);

  const olderLoading = useRef(false);
  const exhausted = useRef(false);
  useEffect(() => { exhausted.current = false; }, [symbol, tf, day]);
  useEffect(() => {
    const ts = chart.current?.timeScale();
    if (!ts || !meta) return;
    const onRange = (r: { from: number; to: number } | null) => {
      if (!r || r.from > 10 || fitPending.current || olderLoading.current || exhausted.current) return;
      olderLoading.current = true;
      const before = new Date(Date.parse(meta.firstDate) - 86400_000).toISOString().slice(0, 10);
      load(before, TF_DAYS[tf]).then((res) => {
        if (!res.candles.length) { exhausted.current = true; return; }
        const older = res.candles.map(toBar);
        setBars((cur) => [...older.filter((b) => b.time < (cur[0]?.time ?? Infinity)), ...cur]);
        setMeta((m) => m && { ...m, firstDate: res.first_date, sources: { ...res.sources, ...m.sources } });
      }).catch(() => { exhausted.current = true; }).finally(() => { olderLoading.current = false; });
    };
    ts.subscribeVisibleLogicalRangeChange(onRange);
    return () => ts.unsubscribeVisibleLogicalRangeChange(onRange);
  }, [meta, load, tf]);

  // ---- live ticks (server-sent events from the FYERS feed)
  useEffect(() => {
    const es = new EventSource("/api/v1/market/stream");
    es.onopen = () => setStreamOk(true);
    es.onerror = () => setStreamOk(false);
    es.onmessage = (ev) => {
      const k = JSON.parse(ev.data) as { u: string; p: number; t: number };
      setTicks((cur) => ({ ...cur, [k.u]: { p: k.p, t: k.t } }));
    };
    return () => es.close();
  }, []);

  const tick = ticks[symbol];
  const tickOnly = useRef(false);
  useEffect(() => {
    if (!tick || !live) return;
    const t = bucketOf(tick.t, tf);
    if (t === null) return;
    tickOnly.current = true;
    setBars((cur) => {
      const last = cur[cur.length - 1];
      if (!last || t < last.time) return cur;
      if (t === last.time) {
        return [...cur.slice(0, -1), { ...last, high: Math.max(last.high, tick.p), low: Math.min(last.low, tick.p), close: tick.p }];
      }
      return [...cur, { time: t, open: tick.p, high: tick.p, low: tick.p, close: tick.p }];
    });
  }, [tick, tf, live]);

  // ---- render candles
  const shownFirst = useRef<number | null>(null);
  useEffect(() => {
    const s = candles.current;
    const ts = chart.current?.timeScale();
    if (!s || !ts) return;
    const data = bars.map((b) => ({ ...b, time: b.time as UTCTimestamp }));
    if (tickOnly.current && data.length) {
      tickOnly.current = false;
      s.update(data[data.length - 1]); // live tick: touch only the last bar
      return;
    }
    const range = ts.getVisibleLogicalRange();
    s.setData(data);
    if (fitPending.current) {
      // a fresh load (page open, index, timeframe or date change): show the latest trading day in the data
      if (!data.length) return;
      fitPending.current = false;
      shownFirst.current = bars[0].time;
      ts.setVisibleLogicalRange(latestView(bars, tf));
      return;
    }
    // older history was prepended: keep the same bars in view
    const prevFirst = shownFirst.current;
    const added = prevFirst === null ? 0 : bars.findIndex((b) => b.time === prevFirst);
    if (range && added > 0) ts.setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
    shownFirst.current = bars[0]?.time ?? null;
  }, [bars]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- indicators (recomputed at most twice a second while ticks arrive)
  const [indBars, setIndBars] = useState<Bar[]>([]);
  const indShape = useRef("");
  useEffect(() => {
    const shape = `${symbol}|${tf}|${bars[0]?.time ?? ""}`;
    if (shape !== indShape.current) { indShape.current = shape; setIndBars(bars); return; }
    const id = setTimeout(() => setIndBars(bars), 500);
    return () => clearTimeout(id);
  }, [bars]); // eslint-disable-line react-hooks/exhaustive-deps
  const indKey = (Object.keys(inds) as Ind[]).filter((k) => inds[k]).join(",");
  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    indSeries.current.forEach((s) => c.removeSeries(s));
    indSeries.current = [];
    while (c.panes().length > 1) c.removePane(c.panes().length - 1);
    const closes = indBars.map((b) => b.close);
    const line = (vals: Series, color: string, pane = 0, width: 1 | 2 = 1, title = "") => {
      const s = c.addSeries(LineSeries, { color, lineWidth: width, priceLineVisible: false, lastValueVisible: true,
        crosshairMarkerVisible: false, title }, pane);
      s.setData(lineData(indBars, vals));
      indSeries.current.push(s);
      return s;
    };
    if (inds.ema9) line(ema(closes, 9), INDICATORS.ema9.color);
    if (inds.ema21) line(ema(closes, 21), INDICATORS.ema21.color);
    if (inds.sma50) line(sma(closes, 50), INDICATORS.sma50.color);
    if (inds.bb) {
      const b = bollinger(closes);
      line(b.upper, INDICATORS.bb.color); line(b.mid, "#ff6d00"); line(b.lower, INDICATORS.bb.color);
    }
    let pane = 1;
    if (inds.rsi) {
      const s = line(rsi(closes), INDICATORS.rsi.color, pane, 1, "RSI");
      s.createPriceLine({ price: 70, color: THEME.muted, lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      s.createPriceLine({ price: 30, color: THEME.muted, lineStyle: LineStyle.Dashed, lineWidth: 1, axisLabelVisible: false, title: "" });
      pane++;
    }
    if (inds.macd) {
      const m = macd(closes);
      const h = c.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, pane);
      h.setData(indBars.flatMap((b, i) => {
        const v = m.hist[i];
        if (v === null) return [];
        const prev = i > 0 ? m.hist[i - 1] ?? 0 : 0;
        const color = v >= 0 ? (v >= prev ? "#26a69a" : "#b2dfdb") : (v <= prev ? "#ef5350" : "#ffcdd2");
        return [{ time: b.time as UTCTimestamp, value: v, color }];
      }));
      indSeries.current.push(h);
      line(m.macd, "#2962ff", pane, 1, "MACD");
      line(m.signal, "#ff6d00", pane, 1, "Signal");
    }
    c.panes().slice(1).forEach((p) => p.setStretchFactor(0.35));
  }, [indBars, indKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- context price levels
  // only the context of the index and date on screen (the previous index's levels would stretch the price scale)
  const ctxNow = ctx.data && ctx.data.underlying === symbol && ctx.data.trading_date === day ? ctx.data : null;
  const levels = useMemo(() => levelsFrom(ctxNow), [ctxNow]);
  useEffect(() => {
    const s = candles.current;
    if (!s) return;
    levelLines.current.forEach((l) => s.removePriceLine(l));
    levelLines.current = levels.filter((l) => shown[l.group]).map((l) => s.createPriceLine({
      price: l.price, title: l.title, color: GROUPS[l.group].color, lineWidth: 1,
      lineStyle: l.style ?? LineStyle.Solid, axisLabelVisible: true,
    }));
  }, [levels, shown]);

  // ---- drawings
  useEffect(() => {
    const c = chart.current;
    const s = candles.current;
    if (!c || !s) return;
    drawLines.current.forEach((l) => s.removePriceLine(l));
    drawLines.current = drawings.hlines.map((p) => s.createPriceLine({
      price: p, color: THEME.blue, lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: true, title: "",
    }));
    trendSeries.current.forEach((t) => c.removeSeries(t));
    trendSeries.current = drawings.trends.map((d) => {
      const t = c.addSeries(LineSeries, { color: THEME.blue, lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
        crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
      const pts = [{ time: d.t1 as UTCTimestamp, value: d.p1 }, { time: d.t2 as UTCTimestamp, value: d.p2 }]
        .sort((a, b) => a.time - b.time);
      t.setData(pts[0].time === pts[1].time ? [pts[0]] : pts);
      return t;
    });
  }, [drawings, bars.length > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  const [pending, setPending] = useState<{ t: number; p: number } | null>(null);
  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    const onClick = (p: MouseEventParams<Time>) => {
      const s = candles.current;
      if (tool === "cursor" || !s || !p.point || p.time === undefined) return;
      const price = s.coordinateToPrice(p.point.y);
      if (price === null) return;
      if (tool === "hline") {
        saveDrawings({ ...drawings, hlines: [...drawings.hlines, Number(price.toFixed(2))] });
        setTool("cursor");
      } else if (!pending) {
        setPending({ t: p.time as number, p: price });
      } else {
        const a = pending;
        setPending(null);
        saveDrawings({ ...drawings, trends: [...drawings.trends, { t1: a.t, p1: a.p, t2: p.time as number, p2: price }] });
        setTool("cursor");
      }
    };
    c.subscribeClick(onClick);
    return () => c.unsubscribeClick(onClick);
  }, [tool, drawings, pending]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setPending(null); }, [tool]);

  // ---- legend values
  const lastBar = bars[bars.length - 1] ?? null;
  const shownBar = hover ?? lastBar;
  const prevOf = (b: Bar | null) => {
    if (!b) return null;
    const i = bars.findIndex((x) => x.time === b.time);
    return i > 0 ? bars[i - 1].close : null;
  };
  const prevClose = prevOf(shownBar);
  const barChg = shownBar && prevClose !== null ? shownBar.close - prevClose : null;
  const up = (shownBar?.close ?? 0) >= (shownBar?.open ?? 0);

  // ---- watchlist (live tick overrides the stored last price)
  const watch = SYMBOLS.map((s) => {
    const q = quotes.data?.quotes?.[s] ?? null;
    const t = ticks[s];
    const last = t ? t.p : q?.last ?? null;
    const prev = q?.prev_close ?? null;
    const chg = last !== null && prev !== null ? last - prev : null;
    return { s, last, chg, pct: chg !== null && prev ? (chg / prev) * 100 : null, live: Boolean(t) || Boolean(q?.live) };
  });
  const c = ctxNow;
  const empty = !loading && !error && bars.length === 0;

  return (
    <div className="tv">
      <div className="tv-top">
        <select className="tv-symbol" value={symbol} onChange={(e) => setSymbol(e.target.value as Sym)}>
          {SYMBOLS.map((s) => <option key={s}>{s}</option>)}
        </select>
        <span className="tv-sep" />
        {TFS.map((t) => (
          <button key={t} className={`tv-btn${t === tf ? " on" : ""}`} onClick={() => setTf(t)}>{t}</button>
        ))}
        <span className="tv-sep" />
        <div className="tv-menu-wrap">
          <button className={`tv-btn${menu === "ind" ? " on" : ""}`} onClick={() => setMenu(menu === "ind" ? null : "ind")}>ƒx Indicators</button>
          {menu === "ind" && (
            <div className="tv-menu" onMouseLeave={() => setMenu(null)}>
              {(Object.keys(INDICATORS) as Ind[]).map((k) => (
                <label key={k}><input type="checkbox" checked={inds[k]} onChange={() => setInds({ ...inds, [k]: !inds[k] })} />
                  <span className="sw" style={{ background: INDICATORS[k].color }} />{INDICATORS[k].label}</label>
              ))}
            </div>
          )}
        </div>
        <div className="tv-menu-wrap">
          <button className={`tv-btn${menu === "lvl" ? " on" : ""}`} onClick={() => setMenu(menu === "lvl" ? null : "lvl")}>≡ Levels</button>
          {menu === "lvl" && (
            <div className="tv-menu" onMouseLeave={() => setMenu(null)}>
              {(Object.keys(GROUPS) as Group[]).map((g) => (
                <label key={g}><input type="checkbox" checked={shown[g]} onChange={() => setShown({ ...shown, [g]: !shown[g] })} />
                  <span className="sw" style={{ background: GROUPS[g].color }} />{GROUPS[g].label}</label>
              ))}
            </div>
          )}
        </div>
        <span className="tv-sep" />
        <input className="tv-date" type="date" value={day} max={todayIst()} onChange={(e) => setDay(e.target.value || todayIst())} />
        {!live && <button className="tv-btn" onClick={() => setDay(todayIst())}>Today</button>}
        <span className="spacer" />
        <span className={`tv-live${live && streamOk ? " on" : ""}`}>{live ? (streamOk ? "● LIVE" : "○ connecting") : "HISTORY"}</span>
      </div>

      <div className="tv-body">
        <div className="tv-tools">
          <button title="Cursor" className={tool === "cursor" ? "on" : ""} onClick={() => setTool("cursor")}>
            <svg viewBox="0 0 24 24"><path d="M5 3l14 8-6 1.5L10 19z" /></svg></button>
          <button title="Horizontal line: click a price" className={tool === "hline" ? "on" : ""} onClick={() => setTool("hline")}>
            <svg viewBox="0 0 24 24"><path d="M2 12h20" /><circle cx="12" cy="12" r="2" /></svg></button>
          <button title="Trend line: click two points" className={tool === "trend" ? "on" : ""} onClick={() => setTool("trend")}>
            <svg viewBox="0 0 24 24"><path d="M4 19L20 5" /><circle cx="4" cy="19" r="2" /><circle cx="20" cy="5" r="2" /></svg></button>
          <span className="tv-tools-sep" />
          <button title="Remove last drawing" onClick={() => {
            if (drawings.trends.length) saveDrawings({ ...drawings, trends: drawings.trends.slice(0, -1) });
            else saveDrawings({ ...drawings, hlines: drawings.hlines.slice(0, -1) });
          }}><svg viewBox="0 0 24 24"><path d="M9 14L4 9l5-5" /><path d="M4 9h10a6 6 0 010 12h-3" /></svg></button>
          <button title="Remove all drawings" onClick={() => saveDrawings({ hlines: [], trends: [] })}>
            <svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" /></svg></button>
        </div>

        <div className="tv-chart-wrap">
          <div className="tv-legend">
            <span className="tv-legend-sym">{symbol} · {tf} · NSE</span>
            {shownBar && (
              <span className={up ? "up" : "down"}>
                O <b>{fmt(shownBar.open)}</b> H <b>{fmt(shownBar.high)}</b> L <b>{fmt(shownBar.low)}</b> C <b>{fmt(shownBar.close)}</b>{" "}
                {barChg !== null && <b>{barChg >= 0 ? "+" : ""}{fmt(barChg)} ({barChg >= 0 ? "+" : ""}{fmt((barChg / (prevClose as number)) * 100)}%)</b>}
              </span>
            )}
            {(Object.keys(INDICATORS) as Ind[]).filter((k) => inds[k]).map((k) => (
              <span key={k} className="tv-legend-ind" style={{ color: INDICATORS[k].color }}>{INDICATORS[k].label}</span>
            ))}
            {tool !== "cursor" && <span className="tv-hint">{tool === "hline" ? "Click a price to place the line" : pending ? "Click the second point" : "Click the first point"}</span>}
          </div>
          <div ref={box} className={`tv-chart${tool !== "cursor" ? " drawing" : ""}`} />
          {loading && <div className="tv-overlay">Loading…</div>}
          {error && <div className="tv-overlay error">{error}</div>}
          {empty && <div className="tv-overlay">No candles stored for this date and timeframe. Pick an earlier date, or connect FYERS for 1m/3m.</div>}
        </div>

        <SidePanel symbol={symbol} day={day} watch={watch} onPick={setSymbol} c={c} levels={levels}
          price={lastBar?.close ?? watch.find((w) => w.s === symbol)?.last ?? null}
          prevClose={quotes.data?.quotes?.[symbol]?.prev_close ?? null} meta={meta} />
      </div>
    </div>
  );
}

// ---- right panel ---------------------------------------------------------------------------------------------------
const NAMES: Record<Sym, string> = {
  NIFTY: "Nifty 50", BANKNIFTY: "Nifty Bank", FINNIFTY: "Nifty Financial Services", MIDCPNIFTY: "Nifty Midcap Select",
};
type WatchRow = { s: Sym; last: number | null; chg: number | null; pct: number | null; live: boolean };
type Level = ReturnType<typeof levelsFrom>[number];
const LADDER_GROUPS: Group[] = ["core", "pivots", "day", "virgin", "gaps"];
const QUALITY_TONE: Record<string, string> = { complete: "ok", partial: "part", empty: "part", failed: "bad" };

function Section({ title, extra, children, open = true }: { title: string; extra?: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="tvp-sec" open={open}>
      <summary><span>{title}</span>{extra && <span className="tvp-extra">{extra}</span>}</summary>
      <div className="tvp-body">{children}</div>
    </details>
  );
}

function SidePanel({ symbol, day, watch, onPick, c, levels, price, prevClose, meta }: {
  symbol: Sym; day: string; watch: WatchRow[]; onPick: (s: Sym) => void; c: Ctx | null; levels: Level[];
  price: number | null; prevClose: number | null;
  meta: { sources: Record<string, string>; coverage: Record<string, string> } | null;
}) {
  const w = watch.find((x) => x.s === symbol);
  const upDay = (w?.chg ?? 0) >= 0;
  const today = c?.today ? { o: Number(c.today.open), h: Number(c.today.high), l: Number(c.today.low) } : null;
  const rangePos = today && price !== null && today.h > today.l ? Math.min(100, Math.max(0, ((price - today.l) / (today.h - today.l)) * 100)) : null;

  // Ladder: levels sorted high → low, with the reference price slotted in.
  const ladder = levels.filter((l) => LADDER_GROUPS.includes(l.group)).sort((a, b) => b.price - a.price);
  const above = price === null ? -1 : ladder.filter((l) => l.price > price).length;
  const nearestUp = above > 0 ? ladder[above - 1] : null;
  const nearestDn = above >= 0 && above < ladder.length ? ladder[above] : null;
  const dist = (p: number) => (price ? ((p - price) / price) * 100 : null);

  const days = meta ? Object.entries(meta.sources).slice(-10) : [];
  const cprClass = c?.cpr ? String(c.cpr.class).replace("_", " ").toLowerCase() : null;

  return (
    <aside className="tv-side tvp">
      <Section title="Watchlist" extra={<span className="tvp-count">{watch.filter((x) => x.live).length} live</span>}>
        <div className="tvp-watch">
          {watch.map((x) => {
            const up = (x.chg ?? 0) >= 0;
            return (
              <button key={x.s} className={`tvp-row${x.s === symbol ? " sel" : ""}`} onClick={() => onPick(x.s)}>
                <span className="tvp-sym">
                  <b>{x.live && <i className="tvp-live" title="Live" />}{x.s}</b>
                  <small>{NAMES[x.s]}</small>
                </span>
                <span className="tvp-px">
                  <b>{fmt(x.last)}</b>
                  <small className={`tvp-chg ${x.chg === null ? "" : up ? "up" : "down"}`}>
                    {x.chg === null ? "—" : `${up ? "+" : ""}${fmt(x.chg)} · ${up ? "+" : ""}${fmt(x.pct)}%`}
                  </small>
                </span>
              </button>
            );
          })}
        </div>
      </Section>

      <div className="tvp-quote">
        <div className="tvp-q-head">
          <div><b>{symbol}</b><small>{NAMES[symbol]} · NSE</small></div>
          <span className={`tvp-tag ${w?.live ? "on" : ""}`}>{w?.live ? "LIVE" : "CLOSE"}</span>
        </div>
        <div className="tvp-q-px">
          <span className="tvp-big">{fmt(w?.last)}</span>
          {w?.chg !== null && w?.chg !== undefined && (
            <span className={`tvp-badge ${upDay ? "up" : "down"}`}>{upDay ? "▲" : "▼"} {fmt(Math.abs(w.chg))} ({fmt(Math.abs(w.pct ?? 0))}%)</span>
          )}
        </div>
        {today && (
          <div className="tvp-range">
            <div className="tvp-range-bar">
              <span className="tvp-range-fill" style={{ width: `${rangePos ?? 0}%` }} />
              {rangePos !== null && <span className="tvp-range-dot" style={{ left: `${rangePos}%` }} />}
            </div>
            <div className="tvp-range-lbl"><span>L {fmt(today.l)}</span><span>Day range · {day}</span><span>H {fmt(today.h)}</span></div>
          </div>
        )}
        <div className="tvp-stats">
          <div><span>Open</span><b>{fmt(today?.o)}</b></div>
          <div><span>Prev close</span><b>{fmt(prevClose ?? (c?.previous_day ? Number(c.previous_day.close) : null))}</b></div>
          <div><span>PDH</span><b>{fmt(c?.previous_day ? Number(c.previous_day.high) : null)}</b></div>
          <div><span>PDL</span><b>{fmt(c?.previous_day ? Number(c.previous_day.low) : null)}</b></div>
        </div>
      </div>

      <Section title="Key levels" extra={price !== null ? <span>from {fmt(price)}</span> : undefined}>
        {ladder.length === 0 ? <p className="muted small">{c ? "Not enough stored history to build levels." : "Loading…"}</p> : (
          <div className="tvp-ladder">
            {ladder.map((l, i) => {
              const d = dist(l.price);
              const near = l === nearestUp || l === nearestDn;
              return (
                <Fragment key={`${l.title}-${i}`}>
                  {i === above && price !== null && (
                    <div className="tvp-lvl tvp-ltp"><i /><span>Last price</span><b>{fmt(price)}</b><em /></div>
                  )}
                  <div className={`tvp-lvl${near ? " near" : ""}`}>
                    <i style={{ background: GROUPS[l.group].color }} />
                    <span>{l.title}</span>
                    <b>{fmt(l.price)}</b>
                    <em className={d === null ? "" : d >= 0 ? "up" : "down"}>{d === null ? "" : `${d >= 0 ? "+" : ""}${d.toFixed(2)}%`}</em>
                  </div>
                </Fragment>
              );
            })}
            {above === ladder.length && price !== null && (
              <div className="tvp-lvl tvp-ltp"><i /><span>Last price</span><b>{fmt(price)}</b><em /></div>
            )}
          </div>
        )}
      </Section>

      <Section title="CPR & structure">
        {c?.cpr ? (
          <>
            <div className="tvp-cpr">
              <div><span>Width</span><b>{Number(c.cpr.width_pct).toFixed(3)}%</b></div>
              <span className={`tvp-pill ${cprClass?.includes("narrow") ? "narrow" : cprClass?.includes("wide") ? "wide" : ""}`}>
                {cprClass}{c.cpr.very_wide ? " · very wide" : ""}
              </span>
            </div>
            <div className="tvp-kv"><span>Virgin CPRs</span>
              <div className="tvp-chips">{(c.virgin_cprs ?? []).filter((v: Ctx) => v.eligible).map((v: Ctx) => (
                <span key={v.session} className="tvp-chip">{v.session.slice(5)} · {v.age_days}d</span>
              ))}{!(c.virgin_cprs ?? []).some((v: Ctx) => v.eligible) && <span className="muted">none</span>}</div>
            </div>
            <div className="tvp-kv"><span>Open gaps</span>
              <div className="tvp-chips">{(c.gaps?.open_prior ?? []).map((g: Ctx) => (
                <span key={g.session} className={`tvp-chip ${String(g.direction).toLowerCase() === "up" ? "up" : "down"}`}>{g.direction} {g.session.slice(5)} @ {fmt(Number(g.border))}</span>
              ))}{!(c.gaps?.open_prior ?? []).length && <span className="muted">none</span>}</div>
            </div>
            {c.gaps?.today && (
              <div className="tvp-kv"><span>Today's gap</span>
                <div>{c.gaps.today.direction} {Number(c.gaps.today.size_pct).toFixed(2)}% · {c.gaps.today.filled_at ? "filled" : "open"}</div>
              </div>
            )}
          </>
        ) : <p className="muted small">{c ? "Not enough stored history to build context." : "Loading…"}</p>}
      </Section>

      <Section title="Data quality" open={false} extra={c?.data_quality?.length ? <span className="down">{c.data_quality.length} flag(s)</span> : undefined}>
        <div className="tvp-days">
          {days.map(([d, src]) => {
            const cov = (meta?.coverage[d] ?? "not fetched").toLowerCase();
            return (
              <div key={d} className={`tvp-day ${QUALITY_TONE[cov] ?? "none"}`} title={`${d} · ${src === "FYERS" ? "history" : "live"} · ${cov}`}>
                <i /><span>{d.slice(8)}</span>
              </div>
            );
          })}
        </div>
        <div className="tvp-legend"><span><i className="ok" />complete</span><span><i className="part" />partial / empty</span><span><i className="bad" />failed</span><span><i className="none" />not fetched</span></div>
        {c?.data_quality?.length ? <p className="error small">Flags: {c.data_quality.join(", ")}</p> : null}
      </Section>

      <p className="tvp-foot">Index candles carry no volume. Charts by TradingView Lightweight Charts™.</p>
    </aside>
  );
}

import { useEffect, useState, type ReactNode } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../lib/auth";
import type { SystemHealth } from "../lib/api";
import { useApi } from "../lib/useApi";

const I = (d: ReactNode) => (
  <svg viewBox="0 0 24 24" aria-hidden="true">{d}</svg>
);
const ICONS: Record<string, ReactNode> = {
  chart: I(<><path d="M4 19V5" /><path d="M4 19h16" /><path d="M8 15V10M12 15V7M16 15v-4" /></>),
  strategies: I(<><rect x="4" y="4" width="7" height="7" rx="1.5" /><rect x="13" y="4" width="7" height="7" rx="1.5" /><rect x="4" y="13" width="7" height="7" rx="1.5" /><path d="M16.5 13v7M13 16.5h7" /></>),
  backtest: I(<><path d="M3 12a9 9 0 1 0 3-6.7" /><path d="M3 4v4h4" /><path d="M12 8v4l3 2" /></>),
  paper: I(<><path d="M4 17l5-5 4 4 7-8" /><path d="M15 8h5v5" /></>),
  signals: I(<><path d="M5 12h3l2-6 4 12 2-6h3" /></>),
  health: I(<><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" /></>),
  settings: I(<><circle cx="12" cy="12" r="3" /><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8" /></>),
  audit: I(<><path d="M7 3h7l4 4v14H7z" /><path d="M14 3v4h4" /><path d="M10 12h5M10 16h5" /></>),
  collapse: I(<><path d="M15 6l-6 6 6 6" /></>),
  logout: I(<><path d="M15 4h4v16h-4" /><path d="M10 8l-4 4 4 4" /><path d="M6 12h10" /></>),
};

const SECTIONS = [
  { title: "Markets", items: [{ to: "/chart", label: "Live Chart", icon: "chart" }] },
  { title: "Research", items: [
    { to: "/strategies", label: "Strategies", icon: "strategies" },
    { to: "/backtests", label: "Backtest", icon: "backtest" },
  ] },
  { title: "Trading", items: [
    { to: "/paper", label: "Paper Trading", icon: "paper" },
    { to: "/signals", label: "Signals", icon: "signals" },
  ] },
  { title: "System", items: [
    { to: "/health", label: "System Health", icon: "health" },
    { to: "/settings", label: "Settings", icon: "settings" },
    { to: "/audit", label: "Audit Log", icon: "audit" },
  ] },
];
const ALL = SECTIONS.flatMap((s) => s.items);

function useIstClock(): string {
  const fmt = () => new Date().toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  const [now, setNow] = useState(fmt);
  useEffect(() => {
    const id = window.setInterval(() => setNow(fmt()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

type Tone = "good" | "warn" | "bad" | "neutral";
const GOOD = new Set(["ok", "live", "connected", "true"]);
const NEUTRAL = new Set(["market_closed", "outside_market_hours", "not_running", "not_started"]);
const toneOf = (v: string | boolean | undefined): Tone =>
  v === undefined ? "neutral" : GOOD.has(String(v)) ? "good" : NEUTRAL.has(String(v)) ? "neutral" : String(v) === "false" ? "bad" : "warn";

function Pill({ label, value, tone }: { label: string; value: string; tone: Tone }) {
  return (
    <span className={`pill ${tone}`} title={`${label}: ${value}`}>
      <i />{label}<b>{value}</b>
    </span>
  );
}

export function Layout() {
  const { user, logout } = useAuth();
  const { pathname } = useLocation();
  const clock = useIstClock();
  const health = useApi<SystemHealth>("/health", 30_000).data;
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("qe.nav.collapsed") === "1");
  useEffect(() => localStorage.setItem("qe.nav.collapsed", collapsed ? "1" : "0"), [collapsed]);

  const page = ALL.find((n) => pathname.startsWith(n.to));
  const sub = pathname.startsWith("/strategies/") ? (pathname.endsWith("/new") ? "New strategy" : "Edit strategy") : null;
  const words = (s: string) => s.replaceAll("_", " ");

  return (
    <div className={`shell${collapsed ? " collapsed" : ""}`}>
      <nav className="sidenav" aria-label="Main">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M4 17l5-6 4 3 7-9" /><path d="M15 5h5v5" /></svg>
          </span>
          <span className="brand-text">QuantEdge<small>Index options research</small></span>
        </div>
        {SECTIONS.map((s) => (
          <div className="nav-section" key={s.title}>
            <div className="nav-title">{s.title}</div>
            {s.items.map((n) => (
              <NavLink key={n.to} to={n.to} title={collapsed ? n.label : undefined}>
                <span className="nav-icon">{ICONS[n.icon]}</span><span className="nav-label">{n.label}</span>
              </NavLink>
            ))}
          </div>
        ))}
        <div className="nav-foot">
          <div className="nav-user" title={user?.username}>
            <span className="avatar">{(user?.username ?? "?").slice(0, 1).toUpperCase()}</span>
            <span className="nav-label">{user?.username}</span>
          </div>
          <button className="nav-btn" onClick={() => void logout()} title="Log out">
            <span className="nav-icon">{ICONS.logout}</span><span className="nav-label">Log out</span>
          </button>
          <button className="nav-btn collapse-btn" onClick={() => setCollapsed((c) => !c)} title={collapsed ? "Expand menu" : "Collapse menu"}>
            <span className="nav-icon">{ICONS.collapse}</span><span className="nav-label">Collapse</span>
          </button>
        </div>
      </nav>
      <div className="main">
        <header className="topbar">
          <div className="crumbs">
            {page && <span className="crumb-icon">{ICONS[page.icon]}</span>}
            <span className="crumb">{page?.label ?? "QuantEdge"}</span>
            {sub && <><span className="crumb-sep">/</span><span className="crumb sub">{sub}</span></>}
          </div>
          <span className="spacer" />
          {health && (
            <div className="pills">
              <Pill label="FYERS" value={health.fyers.authenticated ? "connected" : "not connected"} tone={toneOf(health.fyers.authenticated)} />
              <Pill label="Feed" value={words(health.market_feed.status)} tone={toneOf(health.market_feed.status)} />
              <Pill label="Worker" value={words(health.worker.status)} tone={toneOf(health.worker.status)} />
            </div>
          )}
          <span className="clock" title="India Standard Time">{clock}<small>IST</small></span>
        </header>
        <main className="content"><Outlet /></main>
      </div>
    </div>
  );
}

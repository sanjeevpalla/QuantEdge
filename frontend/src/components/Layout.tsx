import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../lib/auth";

const NAV = [
  { to: "/", label: "Control Center", end: true },
  { to: "/chart", label: "Live Chart" },
  { to: "/strategies", label: "Strategies" },
  { to: "/signals", label: "Signals" },
  { to: "/paper", label: "Paper Positions" },
  { to: "/backtests", label: "Backtests" },
  { to: "/health", label: "System Health" },
  { to: "/settings", label: "Settings" },
  { to: "/audit", label: "Audit Log" },
];

export function Layout() {
  const { user, logout } = useAuth();
  return (
    <div className="shell">
      <header className="topbar">
        <span className="brand">QuantEdge</span>
        <span className="mode-badge" title="V1 never places real orders">PAPER MODE — NO REAL ORDERS ARE SENT</span>
        <span className="spacer" />
        <span className="muted">{user?.username}</span>
        <button className="link" onClick={() => void logout()}>Log out</button>
      </header>
      <nav className="sidenav">
        {NAV.map((n) => (
          <NavLink key={n.to} to={n.to} end={n.end}>{n.label}</NavLink>
        ))}
        <p className="nav-note">V1 is paper-only: every trade here is simulated.</p>
      </nav>
      <main className="content"><Outlet /></main>
    </div>
  );
}

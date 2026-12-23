import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./lib/auth";
import { Layout } from "./components/Layout";
import { DialogProvider } from "./components/Dialogs";
import { Login } from "./pages/Login";
import { Health } from "./pages/Health";
import { Settings } from "./pages/Settings";
import { Audit } from "./pages/Audit";
import { Chart } from "./pages/Chart";
import { Signals } from "./pages/Signals";
import { Strategies } from "./pages/Strategies";
import { StrategyBuilder } from "./pages/StrategyBuilder";
import { Backtests } from "./pages/Backtests";
import { Paper } from "./pages/Paper";
import "@fontsource-variable/inter";
import "./styles.css";

function App() {
  const { user, loading } = useAuth();
  if (loading) return <p className="center muted">Loading…</p>;
  if (!user) return <Login />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/chart" replace />} />
        <Route path="chart" element={<Chart />} />
        <Route path="strategies" element={<Strategies />} />
        <Route path="strategies/new" element={<StrategyBuilder />} />
        <Route path="strategies/:id/edit" element={<StrategyBuilder />} />
        <Route path="signals" element={<Signals />} />
        <Route path="backtests" element={<Backtests />} />
        <Route path="paper" element={<Paper />} />
        <Route path="health" element={<Health />} />
        <Route path="settings" element={<Settings />} />
        <Route path="audit" element={<Audit />} />
        <Route path="*" element={<Navigate to="/chart" replace />} />
      </Route>
    </Routes>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider><DialogProvider><App /></DialogProvider></AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);

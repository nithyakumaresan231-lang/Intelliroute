import { useCallback, useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  Activity,
  Boxes,
  Gauge,
  GitBranch,
  HeartPulse,
  History,
  LayoutDashboard,
  Menu,
  MessageSquareCode,
  RefreshCw,
  X,
} from "lucide-react";
import { fetchHealth } from "../services/api";
import type { HealthReport } from "../types/api";
import { StatusBadge } from "../components/StatusBadge";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/playground", label: "Playground", icon: MessageSquareCode, end: false },
  { to: "/models", label: "Model Registry", icon: Boxes, end: false },
  { to: "/routing", label: "Routing Analytics", icon: GitBranch, end: false },
  { to: "/requests", label: "Request History", icon: History, end: false },
  { to: "/resources", label: "Resource Monitoring", icon: Activity, end: false },
  { to: "/benchmarks", label: "Benchmarks", icon: Gauge, end: false },
  { to: "/health", label: "System Health", icon: HeartPulse, end: false },
] as const;

function resolvePageTitle(pathname: string): string {
  if (pathname === "/") return "Overview";
  if (pathname.startsWith("/playground")) return "LLM Playground";
  if (pathname.startsWith("/models")) return "Model Registry";
  if (pathname.startsWith("/routing")) return "Routing Analytics";
  if (pathname.startsWith("/requests/")) return "Request Detail";
  if (pathname.startsWith("/requests")) return "Request History";
  if (pathname.startsWith("/resources")) return "Resource Monitoring";
  if (pathname.startsWith("/benchmarks")) return "Benchmarks & Evaluation";
  if (pathname.startsWith("/health")) return "System Health";
  return "IntelliRoute";
}

export function AppLayout() {
  const location = useLocation();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [health, setHealth] = useState<HealthReport | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState(false);

  const loadConnectivity = useCallback(async () => {
    setHealthLoading(true);
    try {
      const report = await fetchHealth();
      setHealth(report);
      setHealthError(false);
    } catch {
      setHealthError(true);
    } finally {
      setHealthLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadConnectivity();
    const timer = window.setInterval(() => {
      void loadConnectivity();
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [loadConnectivity]);

  useEffect(() => {
    setSidebarOpen(false);
  }, [location.pathname]);

  const gatewayStatus = healthError
    ? "unavailable"
    : healthLoading && !health
      ? "loading"
      : health?.status ?? "unknown";

  const pageTitle = resolvePageTitle(location.pathname);

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between">
      <div>
        <div className="flex h-16 items-center justify-between border-b border-[#1f2433] px-5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/20 text-indigo-300 ring-1 ring-indigo-500/40">
              <GitBranch className="h-4 w-4" />
            </div>
            <div>
              <span className="text-sm font-semibold tracking-tight text-slate-100">
                IntelliRoute
              </span>
              <span className="block text-[10px] font-mono uppercase tracking-wider text-slate-400">
                LLM Gateway
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close navigation menu"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-[#1a1f2e] hover:text-slate-100 lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <nav className="space-y-1 p-3" aria-label="Primary navigation">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-indigo-500/15 text-indigo-200 ring-1 ring-indigo-500/30"
                    : "text-slate-400 hover:bg-[#171b27] hover:text-slate-100"
                }`
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
      </div>

      <div className="border-t border-[#1f2433] p-4 text-xs text-slate-400">
        <div className="flex items-center justify-between">
          <span>Environment</span>
          <span className="font-mono text-slate-300">
            {health?.environment ?? "unknown"}
          </span>
        </div>
        <div className="mt-1.5 flex items-center justify-between">
          <span>API Base</span>
          <span className="font-mono text-slate-300">
            {import.meta.env.VITE_API_BASE_URL || "/api/v1"}
          </span>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#0b0d13] text-slate-100">
      {/* Mobile backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/60 backdrop-blur-xs lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Mobile slide-over sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 border-r border-[#1f2433] bg-[#11141d] transition-transform duration-200 lg:hidden ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        {sidebarContent}
      </aside>

      {/* Desktop persistent sidebar */}
      <aside className="fixed inset-y-0 left-0 hidden w-64 border-r border-[#1f2433] bg-[#11141d] lg:block">
        {sidebarContent}
      </aside>

      {/* Main shell */}
      <div className="flex min-h-screen flex-col lg:pl-64">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-[#1f2433] bg-[#0b0d13]/90 px-4 backdrop-blur-md sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-lg border border-[#1f2433] bg-[#11141d] p-2 text-slate-300 hover:bg-[#1a1f2e] lg:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>
            <h1 className="text-base font-semibold tracking-tight text-slate-100 sm:text-lg">
              {pageTitle}
            </h1>
          </div>

          <div className="flex items-center gap-2.5">
            <StatusBadge
              status={gatewayStatus}
              label={
                gatewayStatus === "ok"
                  ? "Gateway Online"
                  : gatewayStatus === "degraded"
                    ? "Gateway Degraded"
                    : gatewayStatus === "unavailable"
                      ? "API Unreachable"
                      : "Checking API"
              }
            />
            <button
              type="button"
              onClick={() => void loadConnectivity()}
              aria-label="Refresh gateway connectivity"
              className="rounded-lg border border-[#1f2433] bg-[#11141d] p-1.5 text-slate-400 transition hover:border-[#2d354a] hover:text-slate-100"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${healthLoading ? "animate-spin" : ""}`}
              />
            </button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 p-4 sm:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}

import { Link } from "react-router-dom";
import {
  Activity,
  ArrowRight,
  Boxes,
  Clock,
  Cpu,
  MessageSquareCode,
  RefreshCw,
  Server,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useAsyncData } from "../hooks/useAsyncData";
import {
  fetchCurrentResources,
  fetchHealth,
  fetchModels,
  fetchRequests,
} from "../services/api";
import { StatCard } from "../components/StatCard";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";

export function OverviewPage() {
  const { data, loading, refreshing, error, refresh } = useAsyncData(async () => {
    const [health, models, requests, resources] = await Promise.all([
      fetchHealth(),
      fetchModels({ includeDisabled: true }),
      fetchRequests({ limit: 100, offset: 0 }),
      fetchCurrentResources(false),
    ]);
    return { health, models, requests, resources };
  }, []);

  if (loading) {
    return <LoadingSkeleton rows={6} />;
  }

  if (error || !data) {
    return (
      <ErrorBanner
        error={
          error ?? {
            code: "overview_load_failed",
            message: "Unable to load overview metrics.",
          }
        }
        onRetry={() => void refresh()}
      />
    );
  }

  const { health, models, requests, resources } = data;
  const items = requests.items;
  const totalRequests = requests.total;
  const sampleCount = items.length;
  const isTruncatedAggregate = totalRequests > sampleCount;

  const succeededCount = items.filter((r) => r.status === "succeeded").length;
  const failedCount = items.filter(
    (r) => r.status === "failed" || r.status === "timed_out",
  ).length;
  const successRate =
    sampleCount > 0 ? `${((succeededCount / sampleCount) * 100).toFixed(1)}%` : "—";

  const latencies = items
    .map((r) => r.latency_ms)
    .filter((v): v is number => typeof v === "number" && v >= 0);
  const avgLatency =
    latencies.length > 0
      ? `${Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length)} ms`
      : "—";

  const enabledModels = models.models.filter((m) => m.enabled).length;

  const latencyChartData = [...items]
    .filter((r) => typeof r.latency_ms === "number")
    .slice(0, 20)
    .reverse()
    .map((r) => ({
      id: r.id.slice(0, 6),
      latencyMs: r.latency_ms ?? 0,
      model: r.selected_model ?? r.requested_model,
      status: r.status,
    }));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm text-slate-400">
            Live gateway telemetry, request outcomes, and registered model inventory.
          </p>
          {isTruncatedAggregate && (
            <p className="mt-1 text-xs text-amber-300/90">
              Note: Success/failure counts and average latency reflect the latest {sampleCount} of{" "}
              {totalRequests} requests (no dedicated backend aggregate endpoint yet).
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={refreshing}
          className="inline-flex items-center gap-2 rounded-lg border border-[#252c3f] bg-[#11141d] px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-indigo-500/40 hover:text-white disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* KPI cards */}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="Total Requests"
          value={totalRequests}
          subtitle={`${succeededCount} succeeded · ${failedCount} failed${isTruncatedAggregate ? ` (last ${sampleCount})` : ""}`}
          icon={<Activity className="h-4 w-4" />}
          accent="indigo"
        />
        <StatCard
          label="Success Rate"
          value={successRate}
          subtitle={
            sampleCount > 0
              ? `${succeededCount} of ${sampleCount} sampled requests`
              : "No requests recorded yet"
          }
          icon={<Server className="h-4 w-4" />}
          accent={
            sampleCount === 0 ? "default" : failedCount === 0 ? "emerald" : "amber"
          }
        />
        <StatCard
          label="Average Latency"
          value={avgLatency}
          subtitle={
            latencies.length > 0
              ? `Across ${latencies.length} measured responses`
              : "No latency samples yet"
          }
          icon={<Clock className="h-4 w-4" />}
        />
        <StatCard
          label="Registered Models"
          value={`${enabledModels} / ${models.total}`}
          subtitle={`${enabledModels} enabled · gateway ${health.status}`}
          icon={<Boxes className="h-4 w-4" />}
          accent={health.status === "ok" ? "emerald" : "amber"}
        />
      </div>

      {/* Charts & System Summary */}
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4 lg:col-span-2">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100">
              Recent Request Latency (ms)
            </h2>
            <span className="font-mono text-xs text-slate-400">
              Latest {latencyChartData.length} measured
            </span>
          </div>

          {latencyChartData.length === 0 ? (
            <div className="mt-4">
              <EmptyState
                title="No request latency data yet"
                description="Send a request through the Playground to observe real model latency and routing decisions."
                action={
                  <Link
                    to="/playground"
                    className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white transition hover:bg-indigo-500"
                  >
                    <MessageSquareCode className="h-3.5 w-3.5" />
                    Open Playground
                  </Link>
                }
              />
            </div>
          ) : (
            <div className="mt-4 h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={latencyChartData}
                  margin={{ top: 8, right: 12, left: 0, bottom: 4 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1f2433" />
                  <XAxis dataKey="id" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} unit="ms" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#161a26",
                      borderColor: "#2a3145",
                      borderRadius: "8px",
                      color: "#f1f5f9",
                      fontSize: "12px",
                    }}
                  />
                  <Bar
                    dataKey="latencyMs"
                    name="Latency (ms)"
                    fill="#6366f1"
                    radius={[4, 4, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>

        <div className="space-y-4">
          <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-100">Gateway & Providers</h2>
              <StatusBadge status={health.status} />
            </div>
            <div className="mt-3 space-y-2.5 text-xs">
              {Object.entries(health.checks).map(([name, chk]) => (
                <div
                  key={name}
                  className="flex items-center justify-between rounded-lg border border-[#1f2433] bg-[#0e1118] px-3 py-2"
                >
                  <span className="font-medium capitalize text-slate-200">{name}</span>
                  <div className="flex items-center gap-2">
                    {chk.latency_ms !== null && (
                      <span className="font-mono text-slate-400">
                        {chk.latency_ms} ms
                      </span>
                    )}
                    <StatusBadge status={chk.status} />
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-indigo-400" />
                <h2 className="text-sm font-semibold text-slate-100">Current Resources</h2>
              </div>
              <Link
                to="/resources"
                className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
              >
                Details
              </Link>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">CPU</span>
                <p className="mt-0.5 font-mono text-sm font-semibold text-slate-100">
                  {resources.cpu_percent !== null ? `${resources.cpu_percent}%` : "Unavailable"}
                </p>
              </div>
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">Available RAM</span>
                <p className="mt-0.5 font-mono text-sm font-semibold text-slate-100">
                  {resources.memory_available_mb !== null
                    ? `${resources.memory_available_mb} MB`
                    : "Unavailable"}
                </p>
              </div>
              <div className="col-span-2 rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">GPU Telemetry</span>
                <p className="mt-0.5 font-mono text-xs text-slate-200">
                  {resources.gpu_available
                    ? `${resources.gpu_utilization_percent ?? 0}% · VRAM ${resources.gpu_memory_used_mb ?? "?"}/${resources.gpu_memory_total_mb ?? "?"} MB`
                    : "Unavailable (CPU/RAM telemetry active)"}
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Recent Requests */}
      <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-100">Recent Requests</h2>
          <Link
            to="/requests"
            className="inline-flex items-center gap-1 text-xs font-medium text-indigo-300 hover:text-indigo-200"
          >
            View all
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        {items.length === 0 ? (
          <div className="mt-4">
            <EmptyState
              title="No requests recorded yet"
              description="Requests submitted through POST /api/v1/chat/completions or the Playground will appear here."
            />
          </div>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-xs">
              <thead>
                <tr className="border-b border-[#1f2433] text-slate-400">
                  <th className="py-2 pr-4 font-medium">Request ID</th>
                  <th className="py-2 pr-4 font-medium">Requested → Selected</th>
                  <th className="py-2 pr-4 font-medium">Policy</th>
                  <th className="py-2 pr-4 font-medium">Status</th>
                  <th className="py-2 pr-4 font-medium">Latency</th>
                  <th className="py-2 font-medium">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1f2e]">
                {items.slice(0, 6).map((req) => (
                  <tr key={req.id} className="hover:bg-[#151925]">
                    <td className="py-2.5 pr-4 font-mono">
                      <Link
                        to={`/requests/${req.id}`}
                        className="text-indigo-300 hover:underline"
                      >
                        {req.id.slice(0, 8)}…
                      </Link>
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-200">
                      {req.requested_model} → {req.selected_model ?? "none"}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-300">
                      {req.policy_name ?? "—"}
                    </td>
                    <td className="py-2.5 pr-4">
                      <StatusBadge status={req.status} />
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-300">
                      {req.latency_ms !== null ? `${req.latency_ms} ms` : "—"}
                    </td>
                    <td className="py-2.5 font-mono text-slate-400">
                      {new Date(req.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

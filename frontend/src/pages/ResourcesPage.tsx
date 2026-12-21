import { useState } from "react";
import { Cpu, HardDrive, Info, RefreshCw, Save } from "lucide-react";
import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchCurrentResources } from "../services/api";
import { StatCard } from "../components/StatCard";
import { StatusBadge } from "../components/StatusBadge";
import { ErrorBanner, LoadingSkeleton } from "../components/StatePanels";

export function ResourcesPage() {
  const [persisting, setPersisting] = useState(false);

  const { data, loading, refreshing, error, refresh } = useAsyncData(
    () => fetchCurrentResources(false),
    [],
  );

  async function handleForcePersist() {
    setPersisting(true);
    try {
      await fetchCurrentResources(true);
      await refresh();
    } finally {
      setPersisting(false);
    }
  }

  if (loading) {
    return <LoadingSkeleton rows={4} />;
  }

  if (error || !data) {
    return (
      <ErrorBanner
        error={
          error ?? {
            code: "resources_load_failed",
            message: "Unable to load resource telemetry.",
          }
        }
        onRetry={() => void refresh()}
      />
    );
  }

  const memTotal = data.memory_total_mb ?? 0;
  const memUsed = data.memory_used_mb ?? 0;
  const memAvail = data.memory_available_mb ?? 0;
  const memOther = Math.max(0, memTotal - memUsed - memAvail);
  const memPercent =
    memTotal > 0 ? `${((memUsed / memTotal) * 100).toFixed(1)}%` : "Unavailable";

  const memChartData =
    memTotal > 0
      ? [
          { name: "Used RAM (MB)", value: memUsed, color: "#818cf8" },
          { name: "Available RAM (MB)", value: memAvail, color: "#34d399" },
          ...(memOther > 0
            ? [{ name: "Buffers/Cache (MB)", value: memOther, color: "#475569" }]
            : []),
        ]
      : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          Real-time system telemetry from{" "}
          <code className="rounded bg-[#161a26] px-1.5 py-0.5 text-xs text-indigo-300">
            GET /api/v1/resources/current
          </code>
          . Unavailable GPU sensors are marked explicitly rather than reported as zero.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleForcePersist()}
            disabled={persisting || refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            Capture Snapshot
          </button>
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#252c3f] bg-[#11141d] px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-indigo-500/40 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          label="CPU Utilization"
          value={data.cpu_percent !== null ? `${data.cpu_percent}%` : "Unavailable"}
          subtitle={`Source: ${data.source?.cpu ?? "unknown"}`}
          icon={<Cpu className="h-4 w-4" />}
          accent="indigo"
        />
        <StatCard
          label="Memory Used"
          value={data.memory_used_mb !== null ? `${data.memory_used_mb} MB` : "Unavailable"}
          subtitle={`${memPercent} of ${data.memory_total_mb ?? "?"} MB total`}
          icon={<HardDrive className="h-4 w-4" />}
        />
        <StatCard
          label="Available Memory"
          value={
            data.memory_available_mb !== null
              ? `${data.memory_available_mb} MB`
              : "Unavailable"
          }
          subtitle={`Source: ${data.source?.memory ?? "unknown"}`}
          accent="emerald"
        />
        <StatCard
          label="GPU Telemetry"
          value={
            data.gpu_available
              ? data.gpu_utilization_percent !== null
                ? `${data.gpu_utilization_percent}%`
                : "Available"
              : "Unavailable"
          }
          subtitle={
            data.gpu_available
              ? `VRAM: ${data.gpu_memory_used_mb ?? "?"} / ${data.gpu_memory_total_mb ?? "?"} MB`
              : `Reason: ${data.source?.gpu ?? "unavailable"}`
          }
          accent={data.gpu_available ? "emerald" : "amber"}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
          <h2 className="text-sm font-semibold text-slate-100">
            Current Memory Distribution
          </h2>
          {memChartData.length === 0 ? (
            <p className="mt-4 text-xs text-slate-400">
              Memory telemetry is currently unavailable.
            </p>
          ) : (
            <div className="mt-3 flex flex-col items-center gap-4 sm:flex-row">
              <div className="h-56 w-full sm:w-1/2">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={memChartData}
                      dataKey="value"
                      nameKey="name"
                      innerRadius={50}
                      outerRadius={78}
                      paddingAngle={3}
                    >
                      {memChartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#161a26",
                        borderColor: "#2a3145",
                        borderRadius: "8px",
                        color: "#f1f5f9",
                        fontSize: "12px",
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-2 text-xs">
                {memChartData.map((entry) => (
                  <div key={entry.name} className="flex items-center gap-2">
                    <span
                      className="h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: entry.color }}
                    />
                    <span className="text-slate-300">{entry.name}:</span>
                    <span className="font-mono font-semibold text-slate-100">
                      {entry.value.toLocaleString()} MB
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="space-y-4 rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-100">
              Telemetry Provenance & GPU State
            </h2>
            <StatusBadge
              status={data.gpu_available ? "healthy" : "unavailable"}
              label={data.gpu_available ? "GPU Active" : "GPU Unavailable"}
            />
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex justify-between border-b border-[#1f2433] pb-2">
              <span className="text-slate-400">Captured At</span>
              <span className="font-mono text-slate-200">
                {new Date(data.captured_at).toLocaleString()}
              </span>
            </div>
            <div className="flex justify-between border-b border-[#1f2433] pb-2">
              <span className="text-slate-400">Measured Fields</span>
              <span className="font-mono text-emerald-300">
                {data.source?.measured_fields?.join(", ") || "None"}
              </span>
            </div>
            <div className="flex justify-between border-b border-[#1f2433] pb-2">
              <span className="text-slate-400">Unavailable Fields</span>
              <span className="font-mono text-amber-300">
                {data.source?.unavailable_fields?.join(", ") || "None"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Snapshot ID</span>
              <span className="font-mono text-slate-300">
                {data.id ?? "Not persisted (throttled)"}
              </span>
            </div>
          </div>

          <div className="flex items-start gap-2 rounded-lg border border-[#252c3f] bg-[#0e1118] p-3 text-xs text-slate-400">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-indigo-400" />
            <span>
              Historical resource time-series charts are omitted because the backend
              currently exposes only{" "}
              <code className="text-indigo-300">/api/v1/resources/current</code> (no
              snapshot history endpoint yet).
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}

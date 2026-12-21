import { Cpu, Database, HardDrive, RefreshCw, Server } from "lucide-react";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchReadiness } from "../services/api";
import { StatusBadge } from "../components/StatusBadge";
import { ErrorBanner, LoadingSkeleton } from "../components/StatePanels";

export function HealthPage() {
  const { data, loading, refreshing, error, refresh } = useAsyncData(
    () => fetchReadiness(),
    [],
  );

  if (loading) {
    return <LoadingSkeleton rows={4} />;
  }

  if (error || !data) {
    return (
      <ErrorBanner
        error={
          error ?? {
            code: "health_unreachable",
            message: "Unable to reach backend health endpoint.",
          }
        }
        onRetry={() => void refresh()}
      />
    );
  }

  const { httpStatus, report } = data;
  const db = report.checks.database;
  const redis = report.checks.redis;
  const ollama = report.checks.ollama;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <StatusBadge status={report.status} />
          <span className="text-sm text-slate-400">
            Readiness probe HTTP{" "}
            <code className="font-mono text-slate-200">{httpStatus}</code> ·{" "}
            {report.service} ({report.environment})
          </span>
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={refreshing}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[#252c3f] bg-[#11141d] px-3 py-1.5 text-xs font-medium text-slate-200 transition hover:border-indigo-500/40 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Re-check
        </button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        {/* FastAPI Backend */}
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <Server className="h-5 w-5 text-indigo-400" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">
                  FastAPI Backend
                </h2>
                <p className="text-xs text-slate-400">Gateway API process</p>
              </div>
            </div>
            <StatusBadge status="healthy" />
          </div>
          <div className="mt-4 space-y-1.5 border-t border-[#1f2433] pt-3 text-xs text-slate-300">
            <div className="flex justify-between">
              <span className="text-slate-400">Overall Gateway State</span>
              <span className="font-mono">{report.status}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Environment</span>
              <span className="font-mono">{report.environment}</span>
            </div>
          </div>
        </div>

        {/* PostgreSQL */}
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <Database className="h-5 w-5 text-indigo-400" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">PostgreSQL</h2>
                <p className="text-xs text-slate-400">Registry & history store</p>
              </div>
            </div>
            <StatusBadge status={db?.status ?? "unknown"} />
          </div>
          <div className="mt-4 space-y-1.5 border-t border-[#1f2433] pt-3 text-xs text-slate-300">
            <div className="flex justify-between">
              <span className="text-slate-400">Probe Latency</span>
              <span className="font-mono">
                {db?.latency_ms !== null && db?.latency_ms !== undefined
                  ? `${db.latency_ms} ms`
                  : "—"}
              </span>
            </div>
            {db?.detail && (
              <p className="text-rose-300">{db.detail}</p>
            )}
          </div>
        </div>

        {/* Redis */}
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <HardDrive className="h-5 w-5 text-indigo-400" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">Redis</h2>
                <p className="text-xs text-slate-400">Rate-limit window store</p>
              </div>
            </div>
            <StatusBadge status={redis?.status ?? "unknown"} />
          </div>
          <div className="mt-4 space-y-1.5 border-t border-[#1f2433] pt-3 text-xs text-slate-300">
            <div className="flex justify-between">
              <span className="text-slate-400">PING Latency</span>
              <span className="font-mono">
                {redis?.latency_ms !== null && redis?.latency_ms !== undefined
                  ? `${redis.latency_ms} ms`
                  : "—"}
              </span>
            </div>
            {redis?.detail && (
              <p className="text-rose-300">{redis.detail}</p>
            )}
          </div>
        </div>

        {/* Ollama */}
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <Cpu className="h-5 w-5 text-indigo-400" />
              <div>
                <h2 className="text-sm font-semibold text-slate-100">Ollama</h2>
                <p className="text-xs text-slate-400">Local LLM inference runtime</p>
              </div>
            </div>
            <StatusBadge status={ollama?.status ?? "unknown"} />
          </div>
          <div className="mt-4 space-y-1.5 border-t border-[#1f2433] pt-3 text-xs text-slate-300">
            <div className="flex justify-between">
              <span className="text-slate-400">API Latency</span>
              <span className="font-mono">
                {ollama?.latency_ms !== null && ollama?.latency_ms !== undefined
                  ? `${ollama.latency_ms} ms`
                  : "—"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Available Models</span>
              <span className="font-mono">
                {ollama?.models_available ?? "Unavailable"}
              </span>
            </div>
            {ollama?.detail && (
              <p className="text-rose-300">{ollama.detail}</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

import { useState } from "react";
import { Boxes, CheckCircle2, RefreshCw } from "lucide-react";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchModels } from "../services/api";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";

export function ModelsPage() {
  const [verifyLive, setVerifyLive] = useState(false);

  const { data, loading, refreshing, error, refresh } = useAsyncData(
    () => fetchModels({ includeDisabled: true, verifyLive }),
    [verifyLive],
  );

  if (loading) {
    return <LoadingSkeleton rows={4} />;
  }

  if (error || !data) {
    return (
      <ErrorBanner
        error={
          error ?? {
            code: "models_load_failed",
            message: "Unable to load registered models.",
          }
        }
        onRetry={() => void refresh()}
      />
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          Configured models stored in PostgreSQL (
          <code className="rounded bg-[#161a26] px-1.5 py-0.5 text-xs text-indigo-300">
            GET /api/v1/models
          </code>
          ). Unconfigured metadata is marked unavailable rather than fabricated.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              if (verifyLive) {
                void refresh();
              } else {
                setVerifyLive(true);
              }
            }}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-medium text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-50"
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            Verify Live Ollama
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

      {data.models.length === 0 ? (
        <EmptyState
          title="No registered models found"
          description="Verify that Ollama has at least one model available and run the idempotent seed script."
        />
      ) : (
        <div className="overflow-x-auto rounded-xl border border-[#1f2433] bg-[#11141d]">
          <table className="w-full min-w-[820px] text-left text-xs">
            <thead>
              <tr className="border-b border-[#1f2433] text-slate-400">
                <th className="px-4 py-3 font-medium">Model</th>
                <th className="px-4 py-3 font-medium">Provider</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Availability</th>
                <th className="px-4 py-3 font-medium">Priority</th>
                <th className="px-4 py-3 font-medium">Capability Tags</th>
                <th className="px-4 py-3 font-medium">Context Window</th>
                <th className="px-4 py-3 font-medium">Est. Memory</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1a1f2e]">
              {data.models.map((model) => {
                const paramSize =
                  typeof model.metadata?.ollama_parameter_size === "string"
                    ? model.metadata.ollama_parameter_size
                    : null;
                const quant =
                  typeof model.metadata?.ollama_quantization_level === "string"
                    ? model.metadata.ollama_quantization_level
                    : null;

                return (
                  <tr key={model.id} className="hover:bg-[#151925]">
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <Boxes className="h-4 w-4 text-indigo-400 shrink-0" />
                        <div>
                          <div className="font-mono font-semibold text-slate-100">
                            {model.name}
                          </div>
                          {(paramSize || quant) && (
                            <div className="font-mono text-[11px] text-slate-400">
                              {[paramSize, quant].filter(Boolean).join(" · ")}
                            </div>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {model.provider}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={model.enabled ? "enabled" : "disabled"} />
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2">
                        <StatusBadge status={model.health.state} />
                        {model.health.last_latency_ms !== null && (
                          <span className="font-mono text-[11px] text-slate-400">
                            {model.health.last_latency_ms} ms
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {model.priority}
                    </td>
                    <td className="px-4 py-3">
                      {model.capability_tags.length > 0 ? (
                        <div className="flex flex-wrap gap-1">
                          {model.capability_tags.map((tag) => (
                            <span
                              key={tag}
                              className="rounded bg-[#1a1f2e] px-2 py-0.5 font-mono text-[11px] text-indigo-200"
                            >
                              {tag}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <span className="text-slate-500">Unavailable (unconfigured)</span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {model.context_window !== null ? (
                        `${model.context_window.toLocaleString()} tokens`
                      ) : (
                        <span className="font-sans text-slate-500">Unavailable</span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {model.estimated_memory_mb !== null ? (
                        `${model.estimated_memory_mb} MB`
                      ) : (
                        <span className="font-sans text-slate-500">Unavailable</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

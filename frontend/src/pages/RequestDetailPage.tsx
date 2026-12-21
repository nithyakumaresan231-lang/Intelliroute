import { Link, useParams } from "react-router-dom";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchRequestDetail } from "../services/api";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";
import { RoutingTraceView } from "../components/RoutingTraceView";

export function RequestDetailPage() {
  const { id } = useParams<{ id: string }>();

  const { data, loading, refreshing, error, refresh } = useAsyncData(
    () => fetchRequestDetail(id ?? ""),
    [id],
  );

  if (loading) {
    return <LoadingSkeleton rows={5} />;
  }

  if (error || !data) {
    return (
      <div className="space-y-4">
        <Link
          to="/requests"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-300 hover:text-indigo-200"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Request History
        </Link>
        <ErrorBanner
          error={
            error ?? {
              code: "request_not_found",
              message: "Unable to load request details.",
            }
          }
          onRetry={() => void refresh()}
        />
      </div>
    );
  }

  const trace = data.routing_decision?.decision_trace;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to="/requests"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-indigo-300 hover:text-indigo-200"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Request History
        </Link>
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

      <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <span className="text-xs text-slate-400">Request ID</span>
            <h2 className="font-mono text-sm font-semibold text-slate-100">{data.id}</h2>
          </div>
          <StatusBadge status={data.status} />
        </div>

        <div className="mt-4 grid gap-4 border-t border-[#1f2433] pt-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <span className="text-slate-400">Requested Model</span>
            <p className="mt-0.5 font-mono text-slate-100">{data.requested_model}</p>
          </div>
          <div>
            <span className="text-slate-400">Selected Model</span>
            <p className="mt-0.5 font-mono text-slate-100">
              {data.selected_model ?? "None"}
              {data.provider ? ` (${data.provider})` : ""}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Measured Latency</span>
            <p className="mt-0.5 font-mono text-slate-100">
              {data.latency_ms !== null ? `${data.latency_ms} ms` : "Unavailable"}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Tokens (In / Out)</span>
            <p className="mt-0.5 font-mono text-slate-100">
              {data.input_tokens !== null || data.output_tokens !== null
                ? `${data.input_tokens ?? "?"} / ${data.output_tokens ?? "?"}`
                : "Not reported"}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Created At</span>
            <p className="mt-0.5 font-mono text-slate-300">
              {new Date(data.created_at).toLocaleString()}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Policy</span>
            <p className="mt-0.5 font-mono text-slate-300">
              {data.policy_name ?? "—"} ({data.policy_version ?? "—"})
            </p>
          </div>
          <div className="sm:col-span-2">
            <span className="text-slate-400">Sanitized Metadata (raw prompts excluded)</span>
            <pre className="mt-1 overflow-x-auto rounded-lg border border-[#1f2433] bg-[#0b0d13] p-2 font-mono text-[11px] text-slate-300">
              {JSON.stringify(data.request_metadata, null, 2)}
            </pre>
          </div>
        </div>

        {data.error_code && (
          <div className="mt-4 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200">
            <span className="font-mono font-semibold">{data.error_code}:</span>{" "}
            {data.error_message ?? "Request failed."}
          </div>
        )}
      </div>

      {data.routing_decision ? (
        <RoutingTraceView
          policyName={data.routing_decision.policy_name}
          policyVersion={data.routing_decision.policy_version}
          selectedModel={data.selected_model}
          provider={data.provider}
          explanation={data.routing_decision.explanation}
          taskCategory={trace?.task_classification?.category}
          taskSource={trace?.task_classification?.source}
          candidatesConsidered={trace?.candidates_considered}
          excludedCandidates={trace?.excluded_candidates}
          scores={trace?.scores}
          fallbackUsed={Boolean(trace?.fallback_used)}
          originalModel={trace?.original_model ?? null}
          fallbackAttempts={trace?.fallback_attempts}
          resources={trace?.resources ?? null}
        />
      ) : (
        <EmptyState
          title="No routing decision recorded"
          description="This request terminated before candidate routing ran."
        />
      )}
    </div>
  );
}

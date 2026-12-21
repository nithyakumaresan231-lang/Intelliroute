import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { RefreshCw } from "lucide-react";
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
  extractApiError,
  fetchRequestDetail,
  fetchRequests,
} from "../services/api";
import type { ApiErrorInfo, RequestDetailResponse } from "../types/api";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";
import { RoutingTraceView } from "../components/RoutingTraceView";

export function RoutingAnalyticsPage() {
  const { data: listData, loading, refreshing, error, refresh } = useAsyncData(
    () => fetchRequests({ limit: 30, offset: 0 }),
    [],
  );

  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<RequestDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<ApiErrorInfo | null>(null);

  useEffect(() => {
    const items = listData?.items ?? [];
    if (items.length === 0) {
      setSelectedId("");
      setDetail(null);
      return;
    }
    const stillPresent = items.some((r) => r.id === selectedId);
    if (!stillPresent) {
      const preferred =
        items.find((r) => r.requested_model === "auto") ?? items[0];
      setSelectedId(preferred.id);
    }
  }, [listData, selectedId]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    fetchRequestDetail(selectedId)
      .then((res) => {
        if (!cancelled) setDetail(res);
      })
      .catch((err) => {
        if (!cancelled) setDetailError(extractApiError(err));
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  if (loading) {
    return <LoadingSkeleton rows={5} />;
  }

  if (error || !listData) {
    return (
      <ErrorBanner
        error={
          error ?? {
            code: "routing_load_failed",
            message: "Unable to load routing analytics.",
          }
        }
        onRetry={() => void refresh()}
      />
    );
  }

  const items = listData.items;
  if (items.length === 0) {
    return (
      <EmptyState
        title="No routing decisions recorded yet"
        description="Send a request with model='auto' in the Playground to inspect candidate scoring, exclusions, and explanations."
        action={
          <Link
            to="/playground"
            className="inline-flex items-center rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
          >
            Go to Playground
          </Link>
        }
      />
    );
  }

  const policyCounts = new Map<string, number>();
  for (const item of items) {
    const policy = item.policy_name ?? "unknown";
    policyCounts.set(policy, (policyCounts.get(policy) ?? 0) + 1);
  }
  const policyChartData = Array.from(policyCounts.entries()).map(
    ([policy, count]) => ({ policy, count }),
  );

  const trace = detail?.routing_decision?.decision_trace;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          Inspect real routing policy distribution and full decision traces persisted in{" "}
          <code className="rounded bg-[#161a26] px-1.5 py-0.5 text-xs text-indigo-300">
            routing_decisions
          </code>
          .
        </p>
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

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Policy Distribution (Last {items.length})
          </h2>
          <div className="mt-3 h-48 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={policyChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1f2433" />
                <XAxis dataKey="policy" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                <YAxis allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#161a26",
                    borderColor: "#2a3145",
                    borderRadius: "8px",
                    color: "#f1f5f9",
                    fontSize: "12px",
                  }}
                />
                <Bar dataKey="count" name="Requests" fill="#818cf8" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4 lg:col-span-2">
          <label
            htmlFor="routing-request-select"
            className="block text-xs font-semibold uppercase tracking-wider text-slate-400"
          >
            Select Request Trace to Inspect
          </label>
          <select
            id="routing-request-select"
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="mt-2 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            {items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.id.slice(0, 8)}… · {item.policy_name ?? "n/a"} ·{" "}
                {item.requested_model} → {item.selected_model ?? "none"} ({item.status})
              </option>
            ))}
          </select>

          {detail && (
            <div className="mt-4 grid gap-3 text-xs sm:grid-cols-4">
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">Request ID</span>
                <p className="mt-0.5 font-mono text-indigo-300">
                  <Link to={`/requests/${detail.id}`} className="hover:underline">
                    {detail.id.slice(0, 12)}…
                  </Link>
                </p>
              </div>
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">Task Category</span>
                <p className="mt-0.5 font-mono text-slate-100">
                  {trace?.task_classification?.category ?? "Not classified"}
                </p>
              </div>
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">Measured Latency</span>
                <p className="mt-0.5 font-mono text-slate-100">
                  {detail.latency_ms !== null ? `${detail.latency_ms} ms` : "—"}
                </p>
              </div>
              <div className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-2.5">
                <span className="text-slate-400">Outcome</span>
                <p className="mt-0.5 font-mono text-slate-100">{detail.status}</p>
              </div>
            </div>
          )}
        </div>
      </div>

      {detailLoading && <LoadingSkeleton rows={3} />}
      {detailError && <ErrorBanner error={detailError} />}

      {detail && detail.routing_decision && !detailLoading && (
        <RoutingTraceView
          policyName={detail.routing_decision.policy_name}
          policyVersion={detail.routing_decision.policy_version}
          selectedModel={detail.selected_model}
          provider={detail.provider}
          explanation={detail.routing_decision.explanation}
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
      )}

      {detail && !detail.routing_decision && !detailLoading && (
        <EmptyState
          title="No routing decision attached"
          description="This request failed validation before candidate selection occurred."
        />
      )}
    </div>
  );
}

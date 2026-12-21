import { useState } from "react";
import { Link } from "react-router-dom";
import { ChevronLeft, ChevronRight, ExternalLink, RefreshCw } from "lucide-react";
import { useAsyncData } from "../hooks/useAsyncData";
import { fetchRequests } from "../services/api";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";

const PAGE_SIZE = 15;

export function RequestsPage() {
  const [page, setPage] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");
  const [policyFilter, setPolicyFilter] = useState("");
  const [modelFilter, setModelFilter] = useState("");

  const { data, loading, refreshing, error, refresh } = useAsyncData(
    () =>
      fetchRequests({
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
        status: statusFilter || undefined,
        policy: policyFilter || undefined,
        model: modelFilter.trim() || undefined,
      }),
    [page, statusFilter, policyFilter, modelFilter],
  );

  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          Paginated request logs persisted in PostgreSQL (
          <code className="rounded bg-[#161a26] px-1.5 py-0.5 text-xs text-indigo-300">
            GET /api/v1/requests
          </code>
          ). Select a request ID to inspect its task classification, fallback trail, and routing explanation.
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

      {/* Filters */}
      <div className="grid gap-3 rounded-xl border border-[#1f2433] bg-[#11141d] p-4 sm:grid-cols-3">
        <div>
          <label htmlFor="filter-status" className="block text-xs font-medium text-slate-400">
            Status
          </label>
          <select
            id="filter-status"
            value={statusFilter}
            onChange={(e) => {
              setPage(0);
              setStatusFilter(e.target.value);
            }}
            className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All statuses</option>
            <option value="succeeded">succeeded</option>
            <option value="failed">failed</option>
            <option value="timed_out">timed_out</option>
          </select>
        </div>

        <div>
          <label htmlFor="filter-policy" className="block text-xs font-medium text-slate-400">
            Routing Policy
          </label>
          <select
            id="filter-policy"
            value={policyFilter}
            onChange={(e) => {
              setPage(0);
              setPolicyFilter(e.target.value);
            }}
            className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">All policies</option>
            <option value="adaptive">adaptive</option>
            <option value="explicit">explicit</option>
            <option value="fixed_priority">fixed_priority</option>
            <option value="round_robin">round_robin</option>
          </select>
        </div>

        <div>
          <label htmlFor="filter-model" className="block text-xs font-medium text-slate-400">
            Selected Model
          </label>
          <input
            id="filter-model"
            type="text"
            value={modelFilter}
            onChange={(e) => {
              setPage(0);
              setModelFilter(e.target.value);
            }}
            placeholder="e.g. llama3.2:1b"
            className="mt-1 w-full rounded-lg border border-[#252c3f] bg-[#0b0d13] px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-500 focus:outline-none"
          />
        </div>
      </div>

      {loading ? (
        <LoadingSkeleton rows={5} />
      ) : error || !data ? (
        <ErrorBanner
          error={
            error ?? {
              code: "requests_load_failed",
              message: "Unable to load request history.",
            }
          }
          onRetry={() => void refresh()}
        />
      ) : data.items.length === 0 ? (
        <EmptyState
          title="No matching requests found"
          description="Try clearing filters or send a new request in the Playground."
          action={
            <Link
              to="/playground"
              className="inline-flex items-center rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-500"
            >
              Open Playground
            </Link>
          }
        />
      ) : (
        <div className="space-y-4">
          <div className="overflow-x-auto rounded-xl border border-[#1f2433] bg-[#11141d]">
            <table className="w-full min-w-[820px] text-left text-xs">
              <thead>
                <tr className="border-b border-[#1f2433] text-slate-400">
                  <th className="px-4 py-3 font-medium">Request ID</th>
                  <th className="px-4 py-3 font-medium">Requested → Selected</th>
                  <th className="px-4 py-3 font-medium">Policy</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Latency</th>
                  <th className="px-4 py-3 font-medium">Tokens (In / Out)</th>
                  <th className="px-4 py-3 font-medium">Timestamp</th>
                  <th className="px-4 py-3 font-medium">Trace</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1f2e]">
                {data.items.map((req) => (
                  <tr key={req.id} className="hover:bg-[#151925]">
                    <td className="px-4 py-3 font-mono">
                      <Link
                        to={`/requests/${req.id}`}
                        className="text-indigo-300 hover:underline"
                      >
                        {req.id.slice(0, 8)}…
                      </Link>
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-200">
                      {req.requested_model} → {req.selected_model ?? "none"}
                      {req.error_code && (
                        <span className="ml-2 rounded bg-rose-500/15 px-1.5 py-0.5 text-[10px] text-rose-300">
                          {req.error_code}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {req.policy_name ?? "—"}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={req.status} />
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-300">
                      {req.latency_ms !== null ? `${req.latency_ms} ms` : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-400">
                      {req.input_tokens !== null || req.output_tokens !== null
                        ? `${req.input_tokens ?? "?"} / ${req.output_tokens ?? "?"}`
                        : "—"}
                    </td>
                    <td className="px-4 py-3 font-mono text-slate-400">
                      {new Date(req.created_at).toLocaleString()}
                    </td>
                    <td className="px-4 py-3">
                      <Link
                        to={`/requests/${req.id}`}
                        className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200"
                      >
                        Inspect
                        <ExternalLink className="h-3 w-3" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>
              Showing {page * PAGE_SIZE + 1}–
              {Math.min((page + 1) * PAGE_SIZE, total)} of {total} requests
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                disabled={page === 0}
                className="inline-flex items-center gap-1 rounded-lg border border-[#252c3f] bg-[#11141d] px-2.5 py-1.5 text-slate-200 disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Prev
              </button>
              <span className="font-mono">
                Page {page + 1} / {totalPages}
              </span>
              <button
                type="button"
                onClick={() => setPage((p) => (p + 1 < totalPages ? p + 1 : p))}
                disabled={page + 1 >= totalPages}
                className="inline-flex items-center gap-1 rounded-lg border border-[#252c3f] bg-[#11141d] px-2.5 py-1.5 text-slate-200 disabled:opacity-40"
              >
                Next
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

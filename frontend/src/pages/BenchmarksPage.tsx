import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  CheckCircle2,
  Cpu,
  FlaskConical,
  Gauge,
  RefreshCw,
  ShieldCheck,
  Timer,
  Zap,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { StatCard } from "../components/StatCard";
import { EmptyState, ErrorBanner, LoadingSkeleton } from "../components/StatePanels";
import { StatusBadge } from "../components/StatusBadge";
import {
  extractApiError,
  fetchBenchmarkRunDetail,
  fetchBenchmarkRuns,
} from "../services/api";
import type {
  ApiErrorInfo,
  BenchmarkReport,
  BenchmarkRunListResponse,
} from "../types/api";

function fmtMs(val: number | null | undefined): string {
  if (val === null || val === undefined) return "Unavailable";
  return `${Math.round(val)} ms`;
}

export function BenchmarksPage() {
  const [runsResp, setRunsResp] = useState<BenchmarkRunListResponse | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [report, setReport] = useState<BenchmarkReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<ApiErrorInfo | null>(null);

  const loadRunDetail = useCallback(async (runId: string) => {
    const detail = await fetchBenchmarkRunDetail(runId);
    setReport(detail);
  }, []);

  const loadAll = useCallback(
    async (isRefresh = false) => {
      if (isRefresh) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const list = await fetchBenchmarkRuns();
        setRunsResp(list);
        if (list.items.length > 0) {
          const targetId =
            selectedRunId && list.items.some((i) => i.run_id === selectedRunId)
              ? selectedRunId
              : list.items[0].run_id;
          setSelectedRunId(targetId);
          await loadRunDetail(targetId);
        } else {
          setSelectedRunId("");
          setReport(null);
        }
      } catch (err) {
        setError(extractApiError(err));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [loadRunDetail, selectedRunId],
  );

  useEffect(() => {
    void loadAll(false);
  }, []); // initial mount load

  const handleSelectRun = async (runId: string) => {
    setSelectedRunId(runId);
    setRefreshing(true);
    setError(null);
    try {
      await loadRunDetail(runId);
    } catch (err) {
      setError(extractApiError(err));
    } finally {
      setRefreshing(false);
    }
  };

  const executionStatus = runsResp?.execution_status ?? "no_runs";

  const latencyChartData = report?.latency
    ? [
        {
          metric: "Min",
          endToEnd: report.latency.end_to_end.min_ms ?? 0,
          generation: report.latency.provider_generation.min_ms ?? 0,
          overhead: report.latency.gateway_overhead.min_ms ?? 0,
        },
        {
          metric: "Avg",
          endToEnd: report.latency.end_to_end.avg_ms ?? 0,
          generation: report.latency.provider_generation.avg_ms ?? 0,
          overhead: report.latency.gateway_overhead.avg_ms ?? 0,
        },
        {
          metric: "P50",
          endToEnd: report.latency.end_to_end.p50_ms ?? 0,
          generation: report.latency.provider_generation.p50_ms ?? 0,
          overhead: report.latency.gateway_overhead.p50_ms ?? 0,
        },
        {
          metric: "P95",
          endToEnd: report.latency.end_to_end.p95_ms ?? 0,
          generation: report.latency.provider_generation.p95_ms ?? 0,
          overhead: report.latency.gateway_overhead.p95_ms ?? 0,
        },
        {
          metric: "P99",
          endToEnd: report.latency.end_to_end.p99_ms ?? 0,
          generation: report.latency.provider_generation.p99_ms ?? 0,
          overhead: report.latency.gateway_overhead.p99_ms ?? 0,
        },
      ]
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm text-slate-400">
            Reproducible evaluation results from actual completed benchmark suites.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <StatusBadge status={executionStatus} />
          {runsResp && runsResp.items.length > 0 && (
            <select
              value={selectedRunId}
              onChange={(e) => void handleSelectRun(e.target.value)}
              aria-label="Select completed benchmark run"
              className="rounded-lg border border-[#1f2433] bg-[#111521] px-3 py-1.5 text-xs font-mono text-slate-200 focus:border-indigo-500 focus:outline-none"
            >
              {runsResp.items.map((item) => (
                <option key={item.run_id} value={item.run_id}>
                  {item.run_id} ({item.mode})
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            onClick={() => void loadAll(true)}
            disabled={refreshing}
            className="inline-flex items-center gap-2 rounded-lg border border-[#1f2433] bg-[#111521] px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-[#171c2c] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {error && <ErrorBanner error={error} onRetry={() => void loadAll(true)} />}

      {loading && <LoadingSkeleton rows={4} />}

      {!loading && !error && !report && (
        <EmptyState
          title="No completed benchmark runs found"
          description="Run the Phase 8 benchmark CLI inside backend/ (e.g. `python -m benchmarks --suite controlled` or `--suite live`) to generate real JSON and Markdown reports."
        />
      )}

      {!loading && report && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Benchmark Requests"
              value={
                report.summary.total_requests_executed > 0
                  ? report.summary.total_requests_executed
                  : "N/A (Controlled)"
              }
              subtitle={
                report.summary.total_requests_executed > 0
                  ? `${report.summary.successful_requests} succeeded · ${report.summary.failed_requests} failed`
                  : `${report.suite_name} offline suite`
              }
              icon={<Gauge className="h-4 w-4 text-indigo-400" />}
              accent="indigo"
            />
            <StatCard
              label="Success Rate"
              value={
                report.summary.overall_success_rate_percent !== null
                  ? `${report.summary.overall_success_rate_percent.toFixed(1)}%`
                  : "N/A"
              }
              subtitle={`Suite mode: ${report.mode}`}
              icon={<CheckCircle2 className="h-4 w-4 text-emerald-400" />}
              accent="emerald"
            />
            <StatCard
              label="E2E Latency (P50 / P95)"
              value={
                report.summary.e2e_p50_ms !== null
                  ? `${Math.round(report.summary.e2e_p50_ms)} / ${Math.round(report.summary.e2e_p95_ms ?? report.summary.e2e_p50_ms)} ms`
                  : "Not run"
              }
              subtitle={
                report.summary.provider_gen_p50_ms !== null
                  ? `Provider gen P50: ${Math.round(report.summary.provider_gen_p50_ms)} ms`
                  : "Run --suite live for latency"
              }
              icon={<Timer className="h-4 w-4 text-slate-400" />}
            />
            <StatCard
              label="Measured Throughput"
              value={
                report.summary.throughput_rps !== null
                  ? `${report.summary.throughput_rps} req/s`
                  : "Not run"
              }
              subtitle={
                report.throughput
                  ? `${report.throughput.total_requests} reqs @ c=${report.throughput.concurrency}`
                  : "Controlled offline run"
              }
              icon={<Zap className="h-4 w-4 text-amber-400" />}
              accent="amber"
            />
          </div>

          <div className="rounded-xl border border-[#1f2433] bg-[#111521] p-4 text-xs text-slate-300">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-3">
                <span className="font-mono text-indigo-300">{report.run_id}</span>
                <span>UTC: {new Date(report.generated_at).toLocaleString()}</span>
                <span>
                  Host: {report.environment.os} {report.environment.platform_release} (
                  {report.environment.cpu_count_logical ?? "?"} logical cores,{" "}
                  {report.environment.host_ram_total_mb ?? "?"} MB RAM)
                </span>
              </div>
              <StatusBadge status={report.status} />
            </div>
          </div>

          {report.latency && (
            <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-4">
              <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
                <h2 className="text-sm font-semibold text-slate-100">
                  End-to-End vs. Model Generation Latency ({report.latency.requested_model})
                </h2>
                <span className="text-xs text-slate-400">
                  {report.latency.successful_requests}/{report.latency.total_requests} succeeded
                </span>
              </div>
              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={latencyChartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1f2433" />
                    <XAxis dataKey="metric" stroke="#94a3b8" fontSize={12} />
                    <YAxis stroke="#94a3b8" fontSize={12} unit="ms" />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#0f131d",
                        borderColor: "#1f2433",
                        borderRadius: "0.5rem",
                        color: "#e2e8f0",
                      }}
                    />
                    <Legend />
                    <Bar dataKey="endToEnd" name="End-to-End (ms)" fill="#6366f1" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="generation" name="Model Generation (ms)" fill="#10b981" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="overhead" name="Gateway Overhead (ms)" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <p className="text-xs text-slate-400">{report.latency.notes}</p>
            </section>
          )}

          {report.concurrency && report.concurrency.levels.length > 0 && (
            <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-3">
              <h2 className="text-sm font-semibold text-slate-100">
                Concurrency Evaluation
              </h2>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#1f2433] text-slate-400">
                      <th className="py-2 pr-4">Concurrency</th>
                      <th className="py-2 pr-4">Total</th>
                      <th className="py-2 pr-4">Succeeded</th>
                      <th className="py-2 pr-4">Rejected (429/503)</th>
                      <th className="py-2 pr-4">Timeouts</th>
                      <th className="py-2 pr-4">Max Observed</th>
                      <th className="py-2 pr-4">RPS</th>
                      <th className="py-2 pr-4">P95 Latency</th>
                      <th className="py-2">Behavior</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1a1f2e] text-slate-200 tabular-nums">
                    {report.concurrency.levels.map((lvl) => (
                      <tr key={lvl.requested_concurrency}>
                        <td className="py-2.5 pr-4 font-mono">{lvl.requested_concurrency}</td>
                        <td className="py-2.5 pr-4">{lvl.total_requests}</td>
                        <td className="py-2.5 pr-4 text-emerald-300">{lvl.successful_requests}</td>
                        <td className="py-2.5 pr-4 text-amber-300">{lvl.rejected_requests}</td>
                        <td className="py-2.5 pr-4 text-rose-300">{lvl.timeout_count}</td>
                        <td className="py-2.5 pr-4">{lvl.max_observed_concurrency}</td>
                        <td className="py-2.5 pr-4">{lvl.requests_per_second}</td>
                        <td className="py-2.5 pr-4">{fmtMs(lvl.end_to_end_latency.p95_ms)}</td>
                        <td className="py-2.5 text-slate-400">{lvl.behavior_note}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            {report.reliability && (
              <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <ShieldCheck className="h-4 w-4 text-indigo-400" />
                    <h2 className="text-sm font-semibold text-slate-100">
                      Reliability Controls ({report.reliability.passed_scenarios}/
                      {report.reliability.total_scenarios})
                    </h2>
                  </div>
                  <span className="rounded border border-[#2a3147] px-2 py-0.5 text-[10px] font-mono text-slate-400">
                    {report.reliability.mode}
                  </span>
                </div>
                <div className="space-y-2">
                  {report.reliability.scenarios.map((s) => (
                    <div
                      key={s.scenario}
                      className="flex items-start justify-between gap-3 rounded-lg border border-[#1b2030] bg-[#0e121c] p-3"
                    >
                      <div>
                        <p className="text-xs font-mono text-slate-200">{s.scenario}</p>
                        <p className="mt-0.5 text-xs text-slate-400">{s.detail}</p>
                      </div>
                      <StatusBadge
                        status={s.passed ? "succeeded" : "failed"}
                        label={s.passed ? "Pass" : "Fail"}
                      />
                    </div>
                  ))}
                </div>
              </section>
            )}

            {report.resources && (
              <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-4">
                <div className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-sm font-semibold text-slate-100">
                    Resource Utilization (Idle vs. Load)
                  </h2>
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="rounded-lg border border-[#1b2030] bg-[#0e121c] p-3 text-xs">
                    <p className="font-medium text-slate-300">Idle Baseline ({report.resources.idle.measurement_scope})</p>
                    <p className="mt-1 text-slate-400 tabular-nums">
                      CPU avg: {report.resources.idle.cpu_avg_percent ?? "N/A"}% (peak{" "}
                      {report.resources.idle.cpu_peak_percent ?? "N/A"}%)
                    </p>
                    <p className="text-slate-400 tabular-nums">
                      RAM avg: {report.resources.idle.memory_used_avg_mb ?? "N/A"} MB
                    </p>
                  </div>
                  <div className="rounded-lg border border-[#1b2030] bg-[#0e121c] p-3 text-xs">
                    <p className="font-medium text-slate-300">Under Load</p>
                    {report.resources.under_load ? (
                      <>
                        <p className="mt-1 text-slate-400 tabular-nums">
                          CPU avg: {report.resources.under_load.cpu_avg_percent ?? "N/A"}% (peak{" "}
                          {report.resources.under_load.cpu_peak_percent ?? "N/A"}%)
                        </p>
                        <p className="text-slate-400 tabular-nums">
                          RAM peak: {report.resources.under_load.memory_used_peak_mb ?? "N/A"} MB
                        </p>
                      </>
                    ) : (
                      <p className="mt-1 text-slate-500">Not sampled (controlled offline suite).</p>
                    )}
                  </div>
                </div>
                <p className="text-xs text-slate-400">{report.resources.gpu_note}</p>

                {report.resources.container_snapshots_after.length > 0 && (
                  <div className="overflow-x-auto">
                    <p className="mb-2 text-xs font-medium text-slate-300">
                      Container Snapshot (`docker stats --no-stream`)
                    </p>
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-[#1f2433] text-slate-400">
                          <th className="py-1.5 pr-3">Container</th>
                          <th className="py-1.5 pr-3">CPU</th>
                          <th className="py-1.5 pr-3">Memory</th>
                          <th className="py-1.5">Mem %</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1a1f2e] text-slate-300 font-mono">
                        {report.resources.container_snapshots_after.map((c) => (
                          <tr key={c.name}>
                            <td className="py-1.5 pr-3">{c.name}</td>
                            <td className="py-1.5 pr-3">{c.cpu_percent}</td>
                            <td className="py-1.5 pr-3">{c.mem_usage}</td>
                            <td className="py-1.5">{c.mem_percent}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            )}
          </div>

          {report.routing_evaluation && (
            <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <FlaskConical className="h-4 w-4 text-violet-400" />
                  <h2 className="text-sm font-semibold text-slate-100">
                    Routing Policy Evaluation ({report.routing_evaluation.synthetic_passed}/
                    {report.routing_evaluation.synthetic_total} synthetic scenarios)
                  </h2>
                </div>
                <span className="rounded-full border border-violet-500/30 bg-violet-500/10 px-2.5 py-0.5 text-[11px] font-mono text-violet-300">
                  SYNTHETIC MULTI-MODEL SIMULATION
                </span>
              </div>
              <p className="text-xs text-amber-300/90">
                {report.routing_evaluation.live_limitation_note}
              </p>
              <div className="space-y-3">
                {report.routing_evaluation.synthetic_scenarios.map((sc) => (
                  <div
                    key={sc.scenario_id}
                    className="rounded-lg border border-[#1b2030] bg-[#0e121c] p-4 space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-200">{sc.title}</span>
                      <StatusBadge
                        status={sc.passed ? "succeeded" : "failed"}
                        label={sc.passed ? "Verified" : "Failed"}
                      />
                    </div>
                    <p className="text-xs text-slate-400">{sc.assertion_summary}</p>
                    <div className="grid grid-cols-1 gap-2 md:grid-cols-3 pt-1">
                      {sc.policy_outcomes.map((po) => (
                        <div
                          key={po.policy}
                          className="rounded border border-[#1f2433] bg-[#111521] p-2.5 text-xs"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono text-indigo-300">{po.policy}</span>
                            <span className="font-mono text-emerald-300">
                              {po.selected_model ?? "none"}
                            </span>
                          </div>
                          {po.sequence.length > 0 && (
                            <p className="mt-1 font-mono text-[11px] text-slate-400">
                              seq: {po.sequence.join(" -> ")}
                            </p>
                          )}
                          <p className="mt-1 text-[11px] text-slate-400 line-clamp-2">
                            {po.explanation}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {report.api_correctness && (
            <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-3">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-emerald-400" />
                <h2 className="text-sm font-semibold text-slate-100">
                  API Correctness Checks ({report.api_correctness.passed_checks}/
                  {report.api_correctness.total_checks})
                </h2>
              </div>
              <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                {report.api_correctness.checks.map((chk) => (
                  <div
                    key={chk.name}
                    className="flex items-start justify-between gap-2 rounded-lg border border-[#1b2030] bg-[#0e121c] p-3 text-xs"
                  >
                    <div>
                      <p className="font-mono text-slate-200">{chk.name}</p>
                      <p className="mt-0.5 text-slate-400">{chk.detail}</p>
                    </div>
                    <StatusBadge
                      status={chk.passed ? "succeeded" : "failed"}
                      label={chk.passed ? "Pass" : "Fail"}
                    />
                  </div>
                ))}
              </div>
            </section>
          )}

          {report.limitations.length > 0 && (
            <section className="rounded-xl border border-[#1f2433] bg-[#111521] p-5 space-y-2">
              <h2 className="text-sm font-semibold text-slate-100">
                Benchmark Methodology & Limitations
              </h2>
              <ul className="list-disc space-y-1 pl-5 text-xs text-slate-400">
                {report.limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

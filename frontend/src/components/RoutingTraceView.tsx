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
import { AlertTriangle, CheckCircle2, Cpu, GitBranch, Info } from "lucide-react";
import type {
  CandidateScoreTrace,
  ExcludedCandidateTrace,
  FallbackAttemptTrace,
  ResourceSnapshot,
} from "../types/api";
import { StatusBadge } from "./StatusBadge";

interface RoutingTraceViewProps {
  policyName: string;
  policyVersion?: string;
  selectedModel: string | null;
  provider?: string | null;
  explanation: string;
  taskCategory?: string | null;
  taskSource?: string | null;
  candidatesConsidered?: string[] | null;
  excludedCandidates?: ExcludedCandidateTrace[] | null;
  scores?: CandidateScoreTrace[] | null;
  fallbackUsed?: boolean;
  originalModel?: string | null;
  fallbackAttempts?: FallbackAttemptTrace[] | null;
  resources?: ResourceSnapshot | null;
}

export function RoutingTraceView({
  policyName,
  policyVersion,
  selectedModel,
  provider,
  explanation,
  taskCategory,
  taskSource,
  candidatesConsidered,
  excludedCandidates,
  scores,
  fallbackUsed,
  originalModel,
  fallbackAttempts,
  resources,
}: RoutingTraceViewProps) {
  const scoreChartData =
    scores?.map((entry) => ({
      name: entry.model,
      Resource: Number((entry.components.resource * 100).toFixed(1)),
      Latency: Number((entry.components.latency * 100).toFixed(1)),
      Reliability: Number((entry.components.reliability * 100).toFixed(1)),
      Priority: Number((entry.components.priority * 100).toFixed(1)),
      Total: Number((entry.total_score * 100).toFixed(1)),
    })) ?? [];

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <GitBranch className="h-4 w-4 text-indigo-400" />
            <h3 className="text-sm font-semibold text-slate-100">Decision Explanation</h3>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 font-mono text-indigo-300">
              policy: {policyName}
              {policyVersion ? ` (${policyVersion})` : ""}
            </span>
            {taskCategory && (
              <span className="rounded-md border border-[#2a3145] bg-[#161a26] px-2 py-0.5 font-mono text-slate-300">
                task: {taskCategory}
                {taskSource ? ` · ${taskSource}` : ""}
              </span>
            )}
          </div>
        </div>

        <p className="mt-3 text-sm leading-relaxed text-slate-200">{explanation}</p>

        <div className="mt-3 grid gap-3 border-t border-[#1f2433] pt-3 text-xs sm:grid-cols-3">
          <div>
            <span className="text-slate-400">Selected Model</span>
            <p className="mt-0.5 font-mono text-slate-100">
              {selectedModel ?? "None"}
              {provider ? ` (${provider})` : ""}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Candidates Considered</span>
            <p className="mt-0.5 font-mono text-slate-200">
              {candidatesConsidered && candidatesConsidered.length > 0
                ? candidatesConsidered.join(", ")
                : "Explicit / Not recorded"}
            </p>
          </div>
          <div>
            <span className="text-slate-400">Fallback Status</span>
            <p className="mt-0.5 font-mono text-slate-200">
              {fallbackUsed
                ? `Triggered from ${originalModel ?? "primary"}`
                : "Not triggered"}
            </p>
          </div>
        </div>
      </div>

      {fallbackAttempts && fallbackAttempts.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-amber-200">
            <AlertTriangle className="h-4 w-4 text-amber-400" />
            <span>Fallback Attempts ({fallbackAttempts.length})</span>
          </div>
          <div className="mt-3 space-y-2">
            {fallbackAttempts.map((attempt, idx) => (
              <div
                key={`${attempt.model}-${idx}`}
                className="flex flex-col gap-1 rounded-lg border border-amber-500/20 bg-[#11141d] px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
              >
                <div>
                  <span className="font-mono font-medium text-slate-100">
                    {attempt.model}
                  </span>
                  {attempt.provider && (
                    <span className="ml-2 text-slate-400">({attempt.provider})</span>
                  )}
                  <p className="mt-0.5 text-amber-200/90">{attempt.error_message}</p>
                </div>
                <div className="flex items-center gap-3 font-mono text-slate-300">
                  <span>{attempt.error_code}</span>
                  {attempt.latency_ms !== null && <span>{attempt.latency_ms} ms</span>}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {scores && scores.length > 0 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Candidate Score Components (%)
            </h4>
            <div className="mt-3 h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={scoreChartData} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1f2433" />
                  <XAxis dataKey="name" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                  <YAxis domain={[0, 100]} tick={{ fill: "#94a3b8", fontSize: 11 }} unit="%" />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#161a26",
                      borderColor: "#2a3145",
                      borderRadius: "8px",
                      color: "#f1f5f9",
                      fontSize: "12px",
                    }}
                  />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <Bar dataKey="Resource" fill="#818cf8" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="Latency" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="Reliability" fill="#34d399" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="Priority" fill="#a78bfa" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Candidate Breakdown & Signal Sources
            </h4>
            <div className="mt-3 space-y-3">
              {scores.map((item) => (
                <div
                  key={item.model}
                  className="rounded-lg border border-[#1f2433] bg-[#0e1118] p-3 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      {item.model === selectedModel && (
                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                      )}
                      <span className="font-mono font-semibold text-slate-100">
                        {item.model}
                      </span>
                      <StatusBadge status={item.history.provider_health_state} />
                    </div>
                    <span className="font-mono font-semibold text-indigo-300">
                      total: {item.total_score.toFixed(4)}
                    </span>
                  </div>
                  <div className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 font-mono text-[11px] text-slate-400">
                    <span>
                      resource: {item.components.resource.toFixed(3)} (w={item.weights.resource})
                    </span>
                    <span>
                      latency: {item.components.latency.toFixed(3)} (w={item.weights.latency})
                    </span>
                    <span>
                      reliability: {item.components.reliability.toFixed(3)} (w={item.weights.reliability})
                    </span>
                    <span>
                      priority: {item.components.priority.toFixed(3)} (w={item.weights.priority})
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5 text-[11px] text-slate-400">
                    <span className="rounded bg-[#161a26] px-1.5 py-0.5 font-mono">
                      samples: {item.history.sample_count}
                      {item.history.has_sufficient_history ? " (measured)" : " (cold-start neutral)"}
                    </span>
                    <span className="rounded bg-[#161a26] px-1.5 py-0.5 font-mono">
                      avg latency:{" "}
                      {item.history.avg_latency_ms !== null
                        ? `${item.history.avg_latency_ms} ms`
                        : "Insufficient samples"}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {excludedCandidates && excludedCandidates.length > 0 && (
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
            <Info className="h-3.5 w-3.5 text-slate-400" />
            <span>Excluded Candidates ({excludedCandidates.length})</span>
          </div>
          <div className="mt-3 space-y-2">
            {excludedCandidates.map((ex) => (
              <div
                key={`${ex.provider}-${ex.model}`}
                className="rounded-lg border border-[#242a3b] bg-[#0e1118] px-3 py-2 text-xs"
              >
                <div className="font-mono font-medium text-slate-200">
                  {ex.model} <span className="text-slate-400">({ex.provider})</span>
                </div>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-400">
                  {ex.reasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>
      )}

      {resources && (
        <div className="rounded-xl border border-[#1f2433] bg-[#11141d] p-4">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
            <Cpu className="h-3.5 w-3.5 text-indigo-400" />
            <span>Resource Context at Decision Time</span>
          </div>
          <div className="mt-2 grid gap-3 text-xs sm:grid-cols-4">
            <div>
              <span className="text-slate-400">CPU Utilization</span>
              <p className="mt-0.5 font-mono text-slate-100">
                {resources.cpu_percent !== null ? `${resources.cpu_percent}%` : "Unavailable"}
              </p>
            </div>
            <div>
              <span className="text-slate-400">Available RAM</span>
              <p className="mt-0.5 font-mono text-slate-100">
                {resources.memory_available_mb !== null
                  ? `${resources.memory_available_mb} MB`
                  : "Unavailable"}
              </p>
            </div>
            <div>
              <span className="text-slate-400">GPU Telemetry</span>
              <p className="mt-0.5 font-mono text-slate-100">
                {resources.gpu_available
                  ? `${resources.gpu_utilization_percent ?? 0}%`
                  : "Unavailable"}
              </p>
            </div>
            <div>
              <span className="text-slate-400">Collector Sources</span>
              <p className="mt-0.5 font-mono text-slate-300">
                CPU: {resources.source?.cpu ?? "unknown"} · GPU: {resources.source?.gpu ?? "unknown"}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

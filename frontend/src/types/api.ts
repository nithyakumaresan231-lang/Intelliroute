export interface DependencyCheck {
  status: "healthy" | "unhealthy" | "unconfigured" | string;
  latency_ms: number | null;
  detail?: string;
  models_available?: number;
}

export interface HealthReport {
  status: "ok" | "degraded" | string;
  service: string;
  environment: string;
  checks: {
    database: DependencyCheck;
    redis: DependencyCheck;
    ollama: DependencyCheck;
    [key: string]: DependencyCheck;
  };
}

export interface ModelHealth {
  state: "healthy" | "degraded" | "open" | "unavailable" | "unknown" | string;
  consecutive_failures: number;
  last_success_at: string | null;
  last_failure_at: string | null;
  last_latency_ms: number | null;
  updated_at: string | null;
}

export interface ModelConfigItem {
  id: string;
  name: string;
  provider: string;
  provider_model_name: string;
  base_url: string | null;
  enabled: boolean;
  priority: number;
  capability_tags: string[];
  context_window: number | null;
  estimated_memory_mb: number | null;
  metadata: Record<string, unknown>;
  health: ModelHealth;
  created_at: string;
  updated_at: string;
}

export interface ModelListResponse {
  models: ModelConfigItem[];
  total: number;
}

export interface ChatMessageInput {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface ChatCompletionRequest {
  model: string;
  messages: ChatMessageInput[];
  temperature?: number;
  max_tokens?: number;
  top_p?: number;
  stop?: string[];
  stream?: boolean;
  metadata?: Record<string, unknown>;
}

export interface ChatCompletionUsage {
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
}

export interface ExcludedCandidateTrace {
  model: string;
  provider: string;
  reasons: string[];
}

export interface CandidateScoreTrace {
  model: string;
  provider: string;
  priority: number;
  total_score: number;
  components: {
    resource: number;
    latency: number;
    reliability: number;
    priority: number;
  };
  weights: {
    resource: number;
    latency: number;
    reliability: number;
    priority: number;
  };
  signal_sources: Record<string, string>;
  history: {
    sample_count: number;
    succeeded_count: number;
    has_sufficient_history: boolean;
    success_rate: number | null;
    avg_latency_ms: number | null;
    provider_health_state: string;
  };
}

export interface FallbackAttemptTrace {
  model: string;
  provider: string | null;
  error_code: string;
  error_message: string;
  latency_ms: number | null;
  retry_attempts?: number;
}

export interface ChatRoutingInfo {
  policy_name: string;
  policy_version: string;
  selected_model: string;
  provider: string;
  explanation: string;
  task_category?: string | null;
  candidates_considered?: string[] | null;
  excluded_candidates?: ExcludedCandidateTrace[] | null;
  scores?: CandidateScoreTrace[] | null;
  fallback_used?: boolean;
  original_model?: string | null;
  fallback_attempts?: FallbackAttemptTrace[] | null;
}

export interface ChatCompletionResponse {
  id: string;
  object: "chat.completion";
  created: number;
  model: string;
  provider: string;
  status: "succeeded";
  latency_ms: number;
  choices: Array<{
    index: number;
    message: {
      role: "assistant";
      content: string;
    };
    finish_reason: string | null;
  }>;
  usage: ChatCompletionUsage | null;
  routing: ChatRoutingInfo;
}

export interface RequestLogSummary {
  id: string;
  created_at: string;
  status: string;
  requested_model: string;
  selected_model: string | null;
  provider: string | null;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  error_code: string | null;
  policy_name: string | null;
  policy_version: string | null;
}

export interface RequestListResponse {
  items: RequestLogSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface DecisionTracePayload {
  mode?: string;
  policy_name?: string;
  policy_version?: string;
  routing_applied?: boolean;
  task_classification?: {
    category: string;
    source: string;
    matched_signals: string[];
    estimated_input_tokens: number;
  };
  resources?: ResourceSnapshot;
  candidates_considered?: string[];
  eligible_candidates?: string[];
  excluded_candidates?: ExcludedCandidateTrace[];
  scores?: CandidateScoreTrace[];
  selected_model?: string;
  selected_provider?: string;
  original_model?: string;
  fallback_used?: boolean;
  fallback_attempts?: FallbackAttemptTrace[];
  retry_attempts?: number;
  final_outcome?: string;
  error_code?: string;
  [key: string]: unknown;
}

export interface RoutingDecisionDetail {
  id: string;
  request_id: string;
  created_at: string;
  policy_name: string;
  policy_version: string;
  selected_model_id: string | null;
  explanation: string;
  decision_trace: DecisionTracePayload;
}

export interface RequestDetailResponse {
  id: string;
  created_at: string;
  status: string;
  requested_model: string;
  selected_model: string | null;
  provider: string | null;
  latency_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  error_code: string | null;
  error_message: string | null;
  request_metadata: Record<string, unknown>;
  policy_name: string | null;
  policy_version: string | null;
  routing_decision: RoutingDecisionDetail | null;
}

export interface ResourceSnapshot {
  id?: string | null;
  captured_at: string;
  cpu_percent: number | null;
  memory_used_mb: number | null;
  memory_available_mb: number | null;
  memory_total_mb: number | null;
  gpu_available: boolean;
  gpu_utilization_percent: number | null;
  gpu_memory_used_mb: number | null;
  gpu_memory_total_mb: number | null;
  source: {
    cpu?: string;
    memory?: string;
    gpu?: string;
    measured_fields?: string[];
    unavailable_fields?: string[];
    [key: string]: unknown;
  };
  persisted?: boolean;
}

export interface ApiErrorInfo {
  message: string;
  code: string;
  requestId?: string | null;
  status?: number;
  retryAfter?: string | null;
}

export interface BenchmarkLatencyStats {
  count: number;
  min_ms: number | null;
  avg_ms: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
  max_ms: number | null;
}

export interface BenchmarkSummaryMetrics {
  total_requests_executed: number;
  successful_requests: number;
  failed_requests: number;
  overall_success_rate_percent: number | null;
  e2e_avg_ms: number | null;
  e2e_p50_ms: number | null;
  e2e_p95_ms: number | null;
  e2e_p99_ms: number | null;
  provider_gen_p50_ms: number | null;
  throughput_rps: number | null;
}

export interface BenchmarkRunSummary {
  run_id: string;
  generated_at: string;
  suite_name: string;
  mode: string;
  status: "completed" | "partial" | "failed" | string;
  target_url: string;
  model: string;
  summary: BenchmarkSummaryMetrics;
}

export interface BenchmarkRunListResponse {
  execution_status: "completed" | "partial" | "failed" | "no_runs" | string;
  total: number;
  items: BenchmarkRunSummary[];
}

export interface BenchmarkResourcePhaseSummary {
  phase: string;
  measurement_scope: string;
  sample_count: number;
  duration_seconds: number;
  cpu_avg_percent: number | null;
  cpu_peak_percent: number | null;
  memory_used_avg_mb: number | null;
  memory_used_peak_mb: number | null;
  memory_available_min_mb: number | null;
  memory_total_mb: number | null;
  gpu_available: boolean;
  gpu_status_reason: string;
  gpu_utilization_avg_percent: number | null;
  gpu_memory_used_peak_mb: number | null;
  gpu_memory_total_mb: number | null;
}

export interface BenchmarkContainerSnapshot {
  name: string;
  cpu_percent: string;
  mem_usage: string;
  mem_percent: string;
  net_io?: string | null;
  pids?: string | null;
}

export interface BenchmarkReport {
  run_id: string;
  generated_at: string;
  suite_name: string;
  mode: string;
  status: "completed" | "partial" | "failed" | string;
  environment: {
    os: string;
    platform_release: string;
    machine: string;
    python_version: string;
    cpu_count_logical: number | null;
    cpu_count_physical: number | null;
    host_ram_total_mb: number | null;
    docker_stats_available: boolean;
    docker_stats_reason: string;
  };
  target_config: Record<string, unknown>;
  summary: BenchmarkSummaryMetrics;
  api_correctness?: {
    mode: string;
    total_checks: number;
    passed_checks: number;
    failed_checks: number;
    checks: Array<{
      name: string;
      passed: boolean;
      status_code: number | null;
      request_id: string | null;
      detail: string;
    }>;
  } | null;
  latency?: {
    mode: string;
    requested_model: string;
    total_requests: number;
    successful_requests: number;
    failed_requests: number;
    success_rate_percent: number;
    end_to_end: BenchmarkLatencyStats;
    provider_generation: BenchmarkLatencyStats;
    gateway_overhead: BenchmarkLatencyStats;
    notes: string;
  } | null;
  throughput?: {
    mode: string;
    requested_model: string;
    total_requests: number;
    concurrency: number;
    successful_requests: number;
    failed_requests: number;
    success_rate_percent: number;
    duration_seconds: number;
    requests_per_second: number;
    status_code_counts: Record<string, number>;
    end_to_end_latency: BenchmarkLatencyStats;
  } | null;
  concurrency?: {
    mode: string;
    requested_model: string;
    levels: Array<{
      requested_concurrency: number;
      total_requests: number;
      successful_requests: number;
      rejected_requests: number;
      rate_limited_429_count: number;
      concurrency_rejected_503_count: number;
      timeout_count: number;
      max_observed_concurrency: number;
      duration_seconds: number;
      requests_per_second: number;
      end_to_end_latency: BenchmarkLatencyStats;
      behavior_note: string;
    }>;
  } | null;
  reliability?: {
    mode: string;
    total_scenarios: number;
    passed_scenarios: number;
    failed_scenarios: number;
    scenarios: Array<{
      scenario: string;
      passed: boolean;
      duration_ms: number;
      detail: string;
    }>;
  } | null;
  routing_evaluation?: {
    synthetic_total: number;
    synthetic_passed: number;
    live_limitation_note: string;
    synthetic_scenarios: Array<{
      scenario_id: string;
      title: string;
      is_synthetic: boolean;
      simulation_label: string;
      passed: boolean;
      assertion_summary: string;
      policy_outcomes: Array<{
        policy: string;
        selected_model: string | null;
        candidate_scores: Record<string, number>;
        excluded_models: Record<string, string[]>;
        sequence: string[];
        explanation: string;
      }>;
    }>;
    live_runs: Array<{
      policy: string;
      status_code: number;
      succeeded: boolean;
      selected_model: string | null;
      latency_ms: number | null;
    }>;
  } | null;
  resources?: {
    idle: BenchmarkResourcePhaseSummary;
    under_load: BenchmarkResourcePhaseSummary | null;
    cpu_delta_avg_percent: number | null;
    memory_delta_peak_mb: number | null;
    gpu_note: string;
    container_snapshots_after: BenchmarkContainerSnapshot[];
  } | null;
  limitations: string[];
}

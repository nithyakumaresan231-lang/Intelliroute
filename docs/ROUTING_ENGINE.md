# Explainable Adaptive Routing Engine

IntelliRoute's routing engine (`backend/app/routing/`) selects an eligible model when `model="auto"` is requested and produces an inspectable `decision_trace` persisted in PostgreSQL (`routing_decisions`).

## 1. End-to-End Routing Pipeline

1. **Task Classification (`classifier.py`)**
2. **Resource Telemetry (`monitoring/resources.py`)**
3. **Historical Performance Retrieval (`history.py`)**
4. **Hard Eligibility Filtering (`eligibility.py`)**
5. **Policy Selection & Deterministic Scoring (`policies.py`, `scorer.py`)**
6. **Explainable Trace Persistence (`engine.py` + `gateway_service.py`)**

## 2. Deterministic Task Classification

`TaskClassifier` classifies requests into four categories: `general`, `coding`, `reasoning`, or `summarization`.

1. **Explicit Metadata Hint:** Checks `metadata.task_type`, `metadata.task`, or `metadata.task_category`. If valid, uses it (`source="explicit_hint"`).
2. **Keyword/Pattern Heuristics:** Scans prompt messages using regex pattern groups (`code_fence`, `function_keyword`, `code_terms`, `summarize_verb`, `key_points`, `reasoning_terms`, `pros_cons`). If one category strictly leads, assigns `source="rule_heuristic"`.
3. **Default Fallback:** Ties or zero matches fall back cleanly to `general` (`source="default_fallback"`).
4. **Token Demand Estimate:** Computes `estimated_input_tokens = max(1, ceil(total_chars / 4))`.

> `TaskClassifier` is strictly rule-based and deterministic; it does not claim semantic classification accuracy.

## 3. Hard Eligibility Filtering

`EligibilityFilter.evaluate()` evaluates every registered `ModelConfig` and records explicit exclusion reasons for disqualified models:

- **Fallback Exclusion:** Excludes models that already failed within the current request's fallback loop.
- **Registry Status:** Excludes models with `enabled=False`.
- **Circuit Breaker / Health:** Excludes models whose `CircuitBreakerManager` state is `OPEN` (or `HALF_OPEN` at max trial capacity).
- **Live Provider Inventory:** Queries `provider.list_models()` once per `(provider, base_url)` and excludes models missing from live Ollama `/api/tags`.
- **Capability Compatibility:** If `capability_tags` is non-empty, requires matching the task category (also accepting `"chat"` for `"general"`). **Empty `capability_tags` never disqualifies a model.**
- **Context Window:** If `context_window` is configured, excludes the model when `estimated_input_tokens + (max_tokens or 0) > context_window`. Null `context_window` does not disqualify.
- **Resource Headroom:** If `estimated_memory_mb` is configured:
  - Uses free GPU VRAM when `gpu_available=True`.
  - Otherwise uses `memory_available_mb - RESOURCE_MEMORY_RESERVE_MB` (default reserve: `256 MB`).
  - Null `estimated_memory_mb` or unavailable memory telemetry does not disqualify.

## 4. Adaptive Scoring Formula & Weights

When `AdaptivePolicy` scores multiple eligible candidates (`RoutingScorer`), raw settings weights are normalized so their sum equals `1.0`:

| Component | Default Setting | Default Weight | Computation |
| --- | --- | ---: | --- |
| **Resource** | `ROUTING_WEIGHT_RESOURCE` | `0.30` | `0.4 * cpu_headroom + 0.6 * mem_headroom` (against GPU VRAM if available, else RAM minus reserve; falls back to system RAM ratio or `0.5` if unavailable). |
| **Latency** | `ROUTING_WEIGHT_LATENCY` | `0.25` | `clamp01(1 - avg_latency_ms / ROUTING_LATENCY_BASELINE_MS)` (baseline default `5000 ms`), or `0.5` cold-start. |
| **Reliability** | `ROUTING_WEIGHT_RELIABILITY` | `0.30` | Combines `provider_health` state (`healthy=1.0`, `unknown=0.7`, `degraded=0.4`, `open/unavailable=0.0` minus `0.05 * consecutive_failures`) and historical `success_rate` (or `0.5` cold-start). |
| **Priority** | `ROUTING_WEIGHT_PRIORITY` | `0.15` | `1.0 / (1.0 + max(0, priority) / 100.0)` (lower priority integer yields higher score). |

$$\text{TotalScore} = w_{\text{res}} S_{\text{res}} + w_{\text{lat}} S_{\text{lat}} + w_{\text{rel}} S_{\text{rel}} + w_{\text{pri}} S_{\text{pri}}$$

### Cold-Start Behaviour & Tie-Breaking

- **Insufficient History:** `HistoricalPerformanceService` queries `request_logs` over the last `ROUTING_HISTORY_WINDOW_MINUTES` (default `60`). If `sample_count < ROUTING_MIN_HISTORY_SAMPLES` (default `3`), latency and historical success rate are left `None` and `RoutingScorer` uses `NEUTRAL_COLD_START_SCORE = 0.5`.
- **Single Eligible Candidate:** If only one candidate is eligible, it is selected directly and the explanation explicitly states single-candidate selection rather than claiming a multi-model comparison occurred.
- **Deterministic Tie-Breaking:** Candidates are sorted by `(-total_score, model.priority, model.name)`.

## 5. Supported Routing Policies

| Policy (`metadata.routing_policy`) | Selection Strategy |
| --- | --- |
| `adaptive` *(default)* | Selects highest-scoring eligible candidate using the weighted formula above. |
| `fixed_priority` | Ignores scores/telemetry and selects the eligible candidate with lowest `(priority, name)`. |
| `round_robin` | Cycles deterministically across eligible candidates sorted by `(priority, name)`. |

## 6. Known Limitations

- If a deployment registers only one live model (such as `llama3.2:1b`), all policies select that sole eligible candidate in live requests.
- Host vs. container resource view depends on where the backend process runs (`docker stats` shows container limits, while `psutil` inside the container reads container-visible host/cgroup memory).
- GPU scoring only activates when `nvidia-smi` is accessible inside the backend runtime; otherwise GPU fields remain `null` and CPU/RAM signals are used.

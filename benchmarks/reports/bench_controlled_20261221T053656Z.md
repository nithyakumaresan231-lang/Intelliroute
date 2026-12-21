# IntelliRoute Benchmark Report — `bench_controlled_20261221T053656Z`

- **Generated (UTC):** 2026-12-21T05:36:56.213872+00:00
- **Suite:** `controlled` (`mode=controlled`, `status=completed`)
- **Target URL:** `http://localhost:8000/api/v1` | **Model:** `llama3.2:1b`
- **Host:** Windows 11 (AMD64), Python 3.12.10, CPU=12 logical / 6 physical, RAM=15599 MB

## Executive Summary

- Total load requests executed: **0** (succeeded=0, failed=0, success_rate=None%)
- End-to-End Latency: avg=None ms, P50=None ms, P95=None ms, P99=None ms
- Throughput: None req/s

## E. Reliability Evaluation (`6/6` passed, `controlled_mock_failure_injection`)

| Scenario | Result | Duration (ms) | Detail |
| --- | --- | ---: | --- |
| `retry_transient_failure_recovery` | PASS | 61.44 | Recovered on attempt 3/3 with final status=succeeded. |
| `circuit_breaker_open_half_open_recovery` | PASS | 6.91 | Transitions: closed -> open (rejected=True) -> half_open -> closed; db_state=healthy. |
| `automatic_fallback_to_secondary_model` | PASS | 348.16 | original=primary-m1, selected=secondary-m2, fallback_used=True. |
| `redis_unavailable_fail_open_and_fail_closed` | PASS | 2.24 | fail_open allowed=True bypassed=True; fail_closed raised 503=True. |
| `provider_timeout_504_after_retry_exhaustion` | PASS | 57.47 | ProviderTimeoutError raised=True after 3 retry attempts. |
| `permanent_error_skips_retries` | PASS | 6.88 | ModelUnavailableError raised=True in 1 attempt (0 retries). |

## F. Resource Utilization

- **Idle Host (`psutil`)**: CPU avg=2.57%, peak=7.7% | RAM avg=13329.0 MB, peak=13336 MB
- **GPU Telemetry**: NVIDIA GPU telemetry measured via nvidia-smi.

## G. Routing Policy Evaluation (`3/3` synthetic passed)

> [!NOTE] All multi-model scenarios below use synthetic fixtures (`SYNTHETIC_MULTI_MODEL_SIMULATION`), distinct from live Ollama runs. Live Ollama deployment currently registers a single model (llama3.2:1b). All three policies therefore resolve to llama3.2:1b in live calls; multi-model selection differences above are verified strictly via synthetic fixtures.

- **Healthy Synthetic Fleet: Adaptive vs Fixed Priority vs Round Robin** (`SYNTHETIC_MULTI_MODEL_SIMULATION`): PASS — Adaptive picked lowest-latency fast model; fixed_priority picked priority=1; round_robin rotated all 3.
- **Low RAM (3200 MB) + Degraded Model Shift** (`SYNTHETIC_MULTI_MODEL_SIMULATION`): PASS — synth-heavy-7b excluded for insufficient RAM; adaptive avoided degraded synth-fast-1b and selected synth-balanced-3b.
- **Deterministic Tie-Breaking & Disabled Model Exclusion** (`SYNTHETIC_MULTI_MODEL_SIMULATION`): PASS — Equal-score tie broken deterministically toward 'synth-alpha' across repeats; disabled higher-priority model excluded.

## Limitations & Methodology Notes

- Benchmark reports are stored independently in benchmarks/reports/ rather than mixing benchmark metadata into analytics queries.
- Live Ollama runs currently operate against a single registered model (llama3.2:1b); multi-model routing differences are measured via synthetic fixtures.
- Locust was not installed and is omitted; native httpx.AsyncClient + asyncio provides bounded async load generation without extra dependencies.

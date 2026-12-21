# Testing & Benchmarking Guide

IntelliRoute combines unit/integration tests (`backend/tests/`) with a reproducible benchmarking package (`backend/benchmarks/`) generating machine-readable JSON and Markdown reports in `benchmarks/reports/`.

## 1. Test Suite Architecture (`backend/tests/`)

| Test File | Scope |
| --- | --- |
| `test_config.py`, `test_logging_and_errors.py` | Settings parsing, CORS validation, JSON structured logging, standardized error envelopes, `X-Request-ID`. |
| `test_database.py`, `test_health.py` | Engine health checks, credential redaction on DB error, readiness `200`/`503` probes. |
| `test_models_and_migrations.py`, `test_model_registry_and_api.py` | All 5 ORM models, constraints, Alembic offline SQL, idempotent Ollama seeding, `GET /api/v1/models`. |
| `test_providers.py`, `test_chat_completions.py` | `LLMProvider` contract, `OllamaProvider` mocks, token extraction, explicit `POST /api/v1/chat/completions`, DB persistence. |
| `test_routing_engine.py` | `TaskClassifier`, `ResourceMonitor`, eligibility rules, deterministic scoring, cold-start behavior, `model="auto"`. |
| `test_reliability.py` | Exponential backoff retries, `CLOSED -> OPEN -> HALF_OPEN -> CLOSED`, concurrency slot release, Redis `fail_open`/`fail_closed`, fallback bounds. |
| `benchmarks/test_benchmark_*.py` | Latency percentile math, GPU null preservation, JSON/Markdown serialization, concurrency `503` rejection, reliability suite, synthetic routing suite, and `/api/v1/benchmarks/*`. |
| `test_ollama_integration.py` | Live integration tests (`@pytest.mark.integration`) against running Ollama/Docker services. |

## 2. Running Tests

From `d:\IntelliRoute\backend`:

```powershell
# All unit & controlled suite tests (64 tests)
.\.venv\Scripts\python.exe -m pytest -m "not integration" -v

# Live integration tests (requires running Ollama / Docker stack)
.\.venv\Scripts\python.exe -m pytest -m integration -v
```

Frontend build validation (from `d:\IntelliRoute\frontend`):
```powershell
npm run build
```

## 3. Benchmark Suites & Methodology

`locust` is not installed in `backend/requirements.txt`; native `httpx.AsyncClient` + `asyncio` handles bounded load generation without extra dependencies.

- **End-to-End vs. Model Generation:** Client wall-clock duration is recorded separately from gateway-reported `latency_ms` so gateway overhead (`end_to_end - provider_generation`) is measured transparently.
- **Controlled Offline Suites:** Reliability failure injection and multi-model routing policy comparisons run in isolated SQLite `:memory:` sessions with deterministic mocks and explicit `SYNTHETIC_MULTI_MODEL_SIMULATION` labels.

### Commands (from `d:\IntelliRoute\backend`)

```powershell
# Controlled offline benchmark (reliability + synthetic routing)
.\.venv\Scripts\python.exe -m benchmarks --suite controlled

# Combined live + controlled laptop-safe benchmark
.\.venv\Scripts\python.exe -m benchmarks --suite all --latency-requests 3 --throughput-requests 4 --throughput-concurrency 2 --concurrency-levels 1,2,4
```

## 4. Phase 8 Verified Benchmark Results

Recorded in [`bench_all_20261221T053801Z.md`](../benchmarks/reports/bench_all_20261221T053801Z.md) (`2026-12-21T05:38:01Z`) on Windows 11 (12 logical / 6 physical CPU cores, 15,599 MB RAM, single live Ollama model `llama3.2:1b`, `max_tokens=24`):

| Category | Measured Result |
| --- | --- |
| **API Correctness (`live`)** | `5/5` passed (`explicit`, `auto`, `404`, `422`, PostgreSQL persistence) |
| **End-to-End Latency (`n=3`)** | Min `1533.51 ms` · Avg `1634.30 ms` · **P50 `1640.76 ms`** · **P95 `1719.83 ms`** · **P99 `1726.86 ms`** · Max `1728.62 ms` |
| **Model Generation (`n=3`)** | Min `1480.00 ms` · Avg `1586.33 ms` · **P50 `1591.00 ms`** · **P95 `1678.30 ms`** · **P99 `1686.06 ms`** |
| **Gateway Overhead (`n=3`)** | Min `40.62 ms` · Avg `47.96 ms` · **P50 `49.76 ms`** · **P95 `53.13 ms`** · Max `53.51 ms` |
| **Throughput (`n=4, c=2`)** | `0.625 req/s` · `100.0%` success · Avg E2E `2791.68 ms` |
| **Concurrency (`c=1,2,4`)** | `1/1`, `2/2`, `4/4` succeeded · `0` rejected · P95 scaled `1640.56 -> 3415.09 -> 6537.36 ms` |
| **Reliability (`controlled`)** | `6/6` passed (retry, circuit breaker, fallback, Redis `fail_open`/`fail_closed`, timeout, no-retry permanent error) |
| **Synthetic Routing (`controlled`)** | `3/3` synthetic multi-model scenarios passed (`SYNTHETIC_MULTI_MODEL_SIMULATION`) |
| **Resources (Idle -> Load)** | Host CPU avg `13.93% -> 57.37%` (peak `100%`), RAM peak `13,450 -> 15,372 MB`, `nvidia-smi` active on host |

## 5. Experimental Limitations

1. Live latency used a small laptop-safe sample (`3` sequential requests) against a **single live model (`llama3.2:1b`)** with `OLLAMA_NUM_PARALLEL=1`.
2. Concurrent requests serialize inside the single Ollama worker, causing P95 latency to scale linearly with concurrency (`1.64s` at `c=1` to `6.54s` at `c=4`).
3. Multi-model adaptive vs. priority vs. round-robin comparisons reflect controlled synthetic fixtures (`SYNTHETIC_MULTI_MODEL_SIMULATION`) rather than production multi-GPU clusters.
4. Results are hardware- and workload-dependent and should not be interpreted as universal production throughput SLAs.

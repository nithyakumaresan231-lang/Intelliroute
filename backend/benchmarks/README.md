# IntelliRoute Benchmarking & Evaluation (`backend/benchmarks`)

Modular, laptop-safe benchmarking suite evaluating IntelliRoute's API correctness, end-to-end vs. provider latency, throughput, concurrency enforcement, reliability controls, host/container resource usage, and routing policies.

## Dependency Evaluation (Locust)

`locust` is **not** installed in `backend/requirements.txt`, and adding it (along with `gevent`, `flask`, `werkzeug`) is unnecessary for bounded single-node evaluation. `httpx.AsyncClient` + `asyncio` (already in the project stack) executes async HTTP bursts cleanly while separating client wall-clock latency from gateway-reported generation latency.

## Architecture

- `config.py` — Bounded workload defaults (`max_tokens=24`, small request counts) and report output configuration (`../benchmarks/reports`).
- `latency.py` — Sequential latency benchmark (End-to-End Gateway vs. Model Generation vs. Gateway Overhead, with min/avg/P50/P95/P99/max) and API correctness suite.
- `throughput.py` — Bounded concurrent request throughput (`req/s`, status code counts, latency under load).
- `concurrency.py` — Multi-level concurrency burst evaluation (`429` / `503` rejection counts, timeout counts, observed concurrency).
- `reliability.py` — Controlled mock failure-injection suite testing retries, circuit breaker transitions (`CLOSED -> OPEN -> HALF_OPEN -> CLOSED`), automatic fallback, Redis `fail_open`/`fail_closed`, timeouts, and permanent errors without touching production data.
- `routing.py` — Controlled synthetic multi-model evaluation (`adaptive`, `fixed_priority`, `round_robin`) labeled `SYNTHETIC_MULTI_MODEL_SIMULATION`, plus optional live single-model verification (`llama3.2:1b`).
- `resources.py` — Idle vs. active load host telemetry via `psutil` + optional `nvidia-smi` (unavailable GPU metrics stay `null`, never `0`) and container stats via `docker stats --no-stream`.
- `report.py` — Machine-readable `.json` and human-readable `.md` writers separated from PostgreSQL `request_logs`.

## Running Benchmarks (from `d:\IntelliRoute\backend`)

```powershell
# 1. Controlled offline benchmark (reliability + synthetic multi-model routing + idle host baseline)
.\.venv\Scripts\python.exe -m benchmarks --suite controlled

# 2. Live benchmark against running Docker Compose stack (bounded laptop-safe defaults)
.\.venv\Scripts\python.exe -m benchmarks --suite live --latency-requests 3 --throughput-requests 4 --throughput-concurrency 2 --concurrency-levels 1,2,4

# 3. Full combined suite (controlled + live)
.\.venv\Scripts\python.exe -m benchmarks --suite all --latency-requests 3 --throughput-requests 4 --throughput-concurrency 2 --concurrency-levels 1,2,4
```

Reports are written to `d:\IntelliRoute\benchmarks\reports\` as `<run_id>.json` and `<run_id>.md`.

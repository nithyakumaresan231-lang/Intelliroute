# IntelliRoute

**A Resource-Aware, Budget-Constrained Intelligent LLM Gateway with Explainable Adaptive Model Routing**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688.svg)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED.svg)](https://docs.docker.com/compose/)

---

## 1. Project Introduction

**IntelliRoute** is a self-hosted, modular-monolith LLM API gateway and operational observability console engineered to run comfortably on resource-constrained hardware while preserving transparent, auditable model selection.

### Problem Statement & Motivation
Deploying Large Language Models on edge servers, developer workstations, or budget-constrained infrastructure creates a tension between capability, latency, memory limits, and service stability. Static single-model proxies fail when models overload available RAM/VRAM or degrade transiently, whereas opaque multi-model routers hide *why* a request hit a fallback or consumed excessive latency.

### Objectives & Key Contributions
- **Unified OpenAI-Aligned Gateway (`POST /api/v1/chat/completions`):** Abstracts inference behind `LLMProvider` and `ProviderFactory`, supporting explicit model targeting or `model="auto"`.
- **Explainable Resource-Aware Adaptive Routing:** Combines deterministic rule-based task classification, real-time CPU/RAM/optional-GPU telemetry (`psutil` + `nvidia-smi`), rolling `request_logs` performance, and `provider_health` signals into deterministic weighted scores—persisting candidate scores, exclusion reasons, and natural-language explanations per request.
- **No-Fabrication Guarantee:** Missing model metadata, cold-start histories, and unavailable GPU metrics remain explicitly `null`/`unavailable` rather than invented zeroes or mock capabilities.
- **Production-Oriented Resilience Controls:** Exponential-backoff retries with jitter, `CLOSED`/`OPEN`/`HALF_OPEN` circuit breakers synced to PostgreSQL, bounded concurrency slots, automatic candidate fallback, and Redis fixed-window rate limiting with configurable `fail_open`/`fail_closed` behavior.
- **End-to-End Evaluation Suite:** Dedicated `backend/benchmarks/` framework separating client end-to-end latency from provider generation time (`gateway_overhead`) and validating multi-model policies cleanly.

---

## 2. Implemented Features vs. Future Improvements

### Implemented (Phases 0–8)
- **Unified Gateway API:** Non-streaming `POST /api/v1/chat/completions` with OpenAI-compatible message schemas, standardized error envelopes, and `X-Request-ID` propagation.
- **Provider Abstraction & Ollama Integration:** Extensible `LLMProvider` ABC, registry-backed `ProviderFactory`, and `OllamaProvider` (timeouts, HTTP error normalization, real token count extraction).
- **Model Registry:** PostgreSQL-backed `model_configs` + idempotent verification/seeding against Ollama (`GET /api/v1/models`).
- **Adaptive Routing Engine (`model="auto"`):** Rule-based `TaskClassifier`, `EligibilityFilter`, `HistoricalPerformanceService`, `RoutingScorer`, and `adaptive` / `fixed_priority` / `round_robin` policies.
- **Explainable Decision Persistence:** Durable `request_logs` and `routing_decisions` (`JSONB` trace + explanation) inspectable via `GET /api/v1/requests` and `GET /api/v1/requests/{id}`.
- **Reliability & Concurrency Controls:** Bounded retries, circuit breaker, automatic fallback (`auto` default, explicit opt-in), Redis rate limiting (`429` + `Retry-After`), and async concurrency limiter (`503`).
- **Resource Monitoring:** Live `GET /api/v1/resources/current` using `psutil` + optional `nvidia-smi`, with interval-throttled persistence to `resource_snapshots`.
- **Interactive React Dashboard:** 8 screens (`Overview`, `Playground`, `Model Registry`, `Routing Analytics`, `Request History`, `Resource Monitoring`, `Benchmarks`, `System Health`) served behind Nginx.
- **Benchmarking Framework:** Reproducible JSON & Markdown reports in `benchmarks/reports/`, exposed read-only at `GET /api/v1/benchmarks/*`.

### Planned Future Improvements (Not Yet Implemented)
- **Authentication & API Key Management:** Gateway endpoints are currently unauthenticated on the configured network (see [API Reference](docs/API_REFERENCE.md#1-authentication-status)).
- **Streaming Generation (`stream=true` / SSE):** Currently returns `400 bad_request`.
- **Prometheus Metrics Endpoint (`/metrics`):** `docker/prometheus/prometheus.yml` is pre-configured to scrape `backend:8000/metrics`, which is not yet exposed by the FastAPI app.
- **Additional Cloud/Local Providers:** OpenAI, Anthropic, or vLLM adapters pluggable via `ProviderFactory.register(...)`.
- **Model Response Caching & Multi-Model Load Profiles.**

---

## 3. Architecture

```mermaid
flowchart TB
    Client["Client / Browser / API Tool"] -->|"HTTP :3000"| Frontend["React 19 + Nginx SPA<br/>(frontend)"]
    Client -->|"HTTP :8000"| Backend["FastAPI Modular Monolith<br/>(backend)"]
    Frontend -->|"/api/* reverse proxy"| Backend

    subgraph Core["Backend Gateway & Routing"]
        MW["Request ID + Rate Limit + Concurrency"]
        GS["GatewayService + Retry + CircuitBreaker"]
        RE["RoutingEngine<br/>(Classifier · Eligibility · Scorer · Policies)"]
        PA["ProviderFactory → OllamaProvider"]
        MW --> GS --> RE --> PA
    end

    Backend --> Core
    Core -->|"SQLAlchemy 2 + psycopg"| PG[("PostgreSQL 16<br/>(internal :5432)")]
    Core -->|"Fixed-window counters"| RD[("Redis 7<br/>(internal :6379)")]
    PA -->|"HTTPX /api/chat, /api/tags"| OL["Ollama (:11434)"]
    Backend -.->|"Read-only mount"| BR["benchmarks/reports/"]

    Prom["Prometheus (:9090)"] -.->|"Scrapes /metrics (planned)"| Backend
    Graf["Grafana (:3001)"] --> Prom
```

For detailed module responsibilities, sequence diagrams, and scoring formulas, see:
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/ROUTING_ENGINE.md](docs/ROUTING_ENGINE.md)
- [docs/DATABASE.md](docs/DATABASE.md)

---

## 4. Technology Stack

| Layer | Technologies & Verified Versions |
| --- | --- |
| **Backend API** | Python `3.12.10`, FastAPI `0.168.2`, Uvicorn `0.58.0`, Pydantic `2.14.4`, Pydantic Settings `2.16.4`, HTTPX `0.29.0` |
| **Database & Cache** | PostgreSQL `16-alpine`, SQLAlchemy `2.1.10`, Alembic `1.20.1`, `psycopg` `3.3.10`, Redis `7-alpine` (`redis-py` `5.3.1`) |
| **Telemetry & Testing** | `psutil` `6.1.1`, `pytest` `8.4.2`, `anyio` `4.16.0` |
| **Frontend UI** | React `19`, TypeScript `~5.7.2`, Vite `6.4.x`, Tailwind CSS `v4`, Axios `1.7+`, React Router `7.1+`, Recharts `2.15+`, Lucide React |
| **Inference & Ops** | Ollama (`ollama/ollama:latest`, local model `llama3.2:1b`), Nginx `1.27-alpine`, Prometheus `v2.55.1`, Grafana `11.4.0` |

---

## 5. Screenshots

> Captured from the live Dockerized dashboard (`http://localhost:3000`) during Phase 7 and Phase 8 verification.

### Overview Dashboard (`1280×800`)
![IntelliRoute Overview Dashboard](docs/screenshots/overview-desktop.png)

### Benchmarks & Evaluation (`1280×800`)
![IntelliRoute Benchmarks Dashboard](docs/screenshots/benchmarks-desktop.png)

### Responsive Mobile Navigation (`390×844`)
![IntelliRoute Mobile Sidebar](docs/screenshots/mobile-navigation.png)

---

## 6. Installation and Setup

### Prerequisites
- Docker Desktop (with Compose v2+)
- *(Optional for local CLI tests/benchmarks)* Python 3.12+, Node.js 24+ & npm 11+
- At least 16 GB host RAM recommended when running all 7 containers + local inference

### Windows PowerShell Quick Start

1. **Clone & enter the repository:**
   ```powershell
   git clone <your-repo-url> IntelliRoute
   cd IntelliRoute
   ```
2. **Create `.env` from the template (never commit `.env`):**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` to set strong placeholder passwords for `POSTGRES_PASSWORD` and `GRAFANA_ADMIN_PASSWORD`. *(If host Ollama already uses port `11434`, set `OLLAMA_PORT=11435` in `.env`.)*
3. **Build and start the complete Docker stack:**
   ```powershell
   docker compose up --build -d
   ```
   *(Optional NVIDIA GPU passthrough on supported Docker Desktop setups:)*
   ```powershell
   docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build -d
   ```
4. **Verify container health & database migrations:**
   ```powershell
   docker compose ps
   docker compose exec backend alembic upgrade head
   ```
5. **Confirm Ollama model availability (`llama3.2:1b`):**
   ```powershell
   docker compose exec ollama ollama list
   # If empty on a fresh install:
   # docker compose exec ollama ollama pull llama3.2:1b
   # docker compose exec backend python -m app.database.seed
   ```
6. **Verify gateway readiness & open UIs:**
   - Health check: `curl.exe -s http://localhost:8000/api/v1/health/ready`
   - **Frontend Dashboard:** `http://localhost:3000`
   - **Backend Swagger UI:** `http://localhost:8000/docs`
   - **Prometheus:** `http://localhost:9090` | **Grafana:** `http://localhost:3001`
7. **Safe Shutdown (preserves database and Ollama volumes):**
   ```powershell
   docker compose down
   ```
   > **Warning:** Never run `docker compose down -v` unless you intend to erase all persistent databases and downloaded LLM weights.

### Linux Quick Start
```bash
cp .env.example .env
# Update POSTGRES_PASSWORD and GRAFANA_ADMIN_PASSWORD in .env
docker compose up --build -d
docker compose exec backend alembic upgrade head
curl -s http://localhost:8000/api/v1/health/ready
```

Full operations and troubleshooting details are in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## 7. API Usage Examples

See [docs/API_REFERENCE.md](docs/API_REFERENCE.md) for complete schemas and error envelopes.

### Explicit Model Chat Completion
```powershell
curl.exe -X POST http://localhost:8000/api/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"llama3.2:1b","messages":[{"role":"user","content":"Say hello in one sentence."}],"temperature":0.2,"max_tokens":48}'
```

### Adaptive Routing (`model="auto"`)
```powershell
curl.exe -X POST http://localhost:8000/api/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d '{"model":"auto","messages":[{"role":"user","content":"Write a Python function to check palindromes."}],"temperature":0.2,"max_tokens":64,"metadata":{"routing_policy":"adaptive","task_type":"coding"}}'
```

### Inspect Models, Resources, and Request Traces
```powershell
curl.exe -s "http://localhost:8000/api/v1/models?include_disabled=true"
curl.exe -s "http://localhost:8000/api/v1/resources/current"
curl.exe -s "http://localhost:8000/api/v1/requests?limit=10&offset=0"
```

---

## 8. Testing & Benchmarking

```powershell
# 1. Backend unit, reliability, routing & benchmark tests (64 tests)
cd backend
.\.venv\Scripts\python.exe -m pytest -m "not integration" -v

# 2. Live integration test against running Ollama
.\.venv\Scripts\python.exe -m pytest -m integration -v

# 3. Run controlled offline benchmark (reliability + synthetic multi-model routing)
.\.venv\Scripts\python.exe -m benchmarks --suite controlled

# 4. Run bounded live + controlled benchmark suite
.\.venv\Scripts\python.exe -m benchmarks --suite all --latency-requests 3 --throughput-requests 4 --throughput-concurrency 2 --concurrency-levels 1,2,4

# 5. Frontend TypeScript + Vite production build
cd ..\frontend
npm run build
```

---

## 9. Phase 8 Benchmark Summary

Results below were recorded in [bench_all_20261221T053801Z.md](benchmarks/reports/bench_all_20261221T053801Z.md) (`2026-12-21T05:38:01Z`) on Windows 11 (12 logical / 6 physical CPU cores, 15,599 MB RAM) with bounded `max_tokens=24`:

| Evaluation Category | Measured Outcome |
| --- | --- |
| **API Correctness (`live`)** | `5/5` checks passed (`explicit`, `auto`, `404`, `422`, PostgreSQL persistence) |
| **End-to-End Latency (`n=3`)** | Avg `1634.30 ms` · P50 `1640.76 ms` · P95 `1719.83 ms` · P99 `1726.86 ms` |
| **Model Generation Latency (`n=3`)** | Avg `1586.33 ms` · P50 `1591.00 ms` · P95 `1678.30 ms` · P99 `1686.06 ms` |
| **Gateway Overhead (`E2E - Provider`)** | Avg `47.96 ms` · P50 `49.76 ms` · P95 `53.13 ms` |
| **Throughput (`n=4, c=2`)** | `0.625 req/s` (`100.0%` success, avg E2E `2791.68 ms`) |
| **Concurrency (`c=1,2,4`)** | `1/1`, `2/2`, `4/4` succeeded (`0` rejections, `0` timeouts) |
| **Reliability (`controlled mocks`)** | `6/6` passed (retry, circuit breaker recovery, fallback, Redis `fail_open`/`fail_closed`, timeout) |
| **Routing Policy (`synthetic`)** | `3/3` multi-model scenarios passed (`SYNTHETIC_MULTI_MODEL_SIMULATION`) |
| **Resource Utilization (Idle → Load)** | Host CPU avg `13.93% → 57.37%` (peak `100%`), RAM peak `13,450 → 15,372 MB` |

> **Required Disclosures & Caveats:**
> - **3 requests** were used for the initial live sequential latency measurement to remain safe on laptop hardware.
> - **Only one live Ollama model (`llama3.2:1b`)** was registered during testing; multi-model policy comparisons strictly use **synthetic multi-model fixtures** (`SYNTHETIC_MULTI_MODEL_SIMULATION`).
> - **GPU telemetry** depends on the runtime environment (`nvidia-smi` is detected on the Windows host but unavailable inside the default CPU-only backend container, where GPU metrics stay `null`).
> - Results are **hardware- and workload-dependent** and are not general production performance SLAs.

---

## 10. Documentation Index

| Document | Contents |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System diagram, module layout, request sequence, provider abstraction |
| [docs/ROUTING_ENGINE.md](docs/ROUTING_ENGINE.md) | Classifier, eligibility filters, scoring formula, weights, cold-start behavior |
| [docs/DATABASE.md](docs/DATABASE.md) | ER diagram, 5 SQLAlchemy tables, indexes, constraints, Alembic workflow |
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | Endpoint specifications, schemas, error codes, auth status |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker Compose architecture, resource caps, `.env`, troubleshooting |
| [docs/TESTING_AND_BENCHMARKING.md](docs/TESTING_AND_BENCHMARKING.md) | Test suites, CLI benchmarks, separated latency metrics, experimental caveats |

---

## 11. Limitations & License Notice

- **Known Limitations:** No endpoint authentication; no streaming (`stream=true`); single live Ollama model (`llama3.2:1b`) with `OLLAMA_NUM_PARALLEL=1`; Prometheus `/metrics` endpoint not yet wired; Overview dashboard aggregates reflect up to the latest 100 sampled requests.
- **License:** No `LICENSE` file has been committed yet pending maintainer selection (e.g., MIT for minimal restrictions vs. Apache-2.0 for explicit patent grant + notice preservation).

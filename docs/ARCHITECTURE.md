# IntelliRoute System Architecture

IntelliRoute is structured as a **modular-monolith** LLM gateway paired with a React + TypeScript operational dashboard and containerized supporting services. All containers run on an isolated Docker bridge network (`intelliroute-net`) using service DNS names.

## 1. High-Level Container Architecture

```mermaid
flowchart LR
    User["Client / Browser / API Consumer"] -->|":3000 (HTTP)"| Nginx["intelliroute-frontend<br/>(Nginx + React 19 SPA)"]
    User -->|":8000 (HTTP)"| Backend["intelliroute-backend<br/>(FastAPI + Uvicorn)"]
    Nginx -->|"/api/* proxy"| Backend

    Backend -->|"SQLAlchemy 2 + psycopg"| Postgres[("intelliroute-postgres<br/>PostgreSQL 16")]
    Backend -->|"Fixed-window counters"| Redis[("intelliroute-redis<br/>Redis 7")]
    Backend -->|"HTTPX /api/chat, /api/tags"| Ollama["intelliroute-ollama<br/>Ollama Runtime"]
    Backend -.->|":ro bind mount"| Reports["benchmarks/reports/<br/>(JSON & Markdown)"]

    Prometheus["intelliroute-prometheus<br/>(:9090)"] -->|"Scrapes /metrics (planned)"| Backend
    Grafana["intelliroute-grafana<br/>(:3001)"] -->|"Queries"| Prometheus
```

> **Note on Monitoring:** Prometheus and Grafana containers are provisioned and healthy in Docker Compose (`docker/prometheus/prometheus.yml` targets `backend:8000/metrics`). Currently, the FastAPI backend exposes JSON health/readiness endpoints (`/health`, `/health/ready`) and `/api/v1/*` telemetry APIs; a Prometheus `/metrics` exporter is planned for future work.

## 2. Backend Module Responsibilities (`backend/app/`)

| Module | Responsibility |
| --- | --- |
| `api/v1/` | Versioned FastAPI route handlers (`chat.py`, `models.py`, `requests.py`, `resources.py`, `benchmarks.py`, `health.py`). |
| `core/` | Pydantic Settings (`config.py`), structured JSON/text logging with `request_id` ContextVar (`logging.py`), and global exception handlers (`exceptions.py`). |
| `database/` | SQLAlchemy 2 engine/session lifecycle (`session.py`), declarative base (`base.py`), idempotent CLI seeder (`seed.py`), and table repositories (`repositories/`). |
| `models/` | ORM definitions for `ModelConfig`, `RequestLog`, `RoutingDecision`, `ResourceSnapshot`, and `ProviderHealth`. |
| `schemas/` | Pydantic v2 validation and OpenAPI schemas (`chat.py`, `model_registry.py`, `requests.py`, `resources.py`, `benchmarks.py`, `provider.py`, `common.py`). |
| `providers/` | Abstract `LLMProvider` interface (`base.py`), registry-backed `ProviderFactory` (`factory.py`), and `OllamaProvider` (`ollama.py`). |
| `routing/` | `TaskClassifier`, `ResourceMonitor` integration, `HistoricalPerformanceService`, `EligibilityFilter`, `RoutingScorer`, `RoutingPolicy` implementations, and `RoutingEngine`. |
| `reliability/` | `RetryExecutor` (exponential backoff + jitter), `CircuitBreakerManager` (`CLOSED`/`OPEN`/`HALF_OPEN`), `RedisRateLimiter`, and `ConcurrencyLimiter`. |
| `monitoring/` | `ResourceMonitor` (`psutil` CPU/RAM + optional `nvidia-smi` probe) with persistence interval throttling. |
| `services/` | `GatewayService` (chat orchestration & fallback), `ModelRegistryService`, `ProviderService`, `HealthService`, and `BenchmarkReportService`. |

## 3. Unified Chat Completion Request Lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant Client
    participant MW as Request Context Middleware
    participant RL as RedisRateLimiter
    participant CL as ConcurrencyLimiter
    participant GS as GatewayService
    participant RE as RoutingEngine
    participant CB as CircuitBreaker + Retry
    participant OL as OllamaProvider
    participant DB as PostgreSQL

    Client->>MW: POST /api/v1/chat/completions (X-Request-ID)
    MW->>RL: check(client_id)
    RL-->>MW: 200 Allowed (or 429 + Retry-After)
    MW->>CL: acquire(request_id)
    CL->>GS: complete_chat(payload)

    alt model == "auto"
        GS->>RE: route(messages, metadata, excluded_models)
        RE->>DB: Read ModelConfigs, RequestLogs, ProviderHealth
        RE->>OL: GET /api/tags (verify availability)
        RE-->>GS: RoutingOutcome (selected_model + trace)
    else explicit model name
        GS->>DB: Lookup ModelConfig & resolve provider
    end

    GS->>CB: Execute with CircuitBreaker + RetryExecutor
    CB->>OL: POST /api/chat (non-streaming)
    OL-->>CB: Normalized response + latency + tokens

    opt Primary fails & fallback allowed
        GS->>RE: Re-route excluding failed model
    end

    GS->>DB: Persist RequestLog & RoutingDecision
    GS-->>Client: ChatCompletionResponse (200 + X-Request-ID)
```

## 4. Provider Abstraction

Providers implement the abstract `LLMProvider` base class (`backend/app/providers/base.py`) defining:

- `provider_name` property
- `generate(request: ProviderGenerationRequest) -> ProviderGenerationResponse`
- `health_check() -> ProviderHealthStatus`
- `list_models() -> list[ProviderModelInfo]`

`ProviderFactory` (`backend/app/providers/factory.py`) resolves adapters dynamically from `model_configs.provider` (supporting `"ollama"` today and allowing new providers via `factory.register(...)` without modifying gateway orchestration).

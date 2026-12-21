# Database Schema & Migrations

IntelliRoute uses **PostgreSQL 16** with **SQLAlchemy 2.x** (`psycopg` v3 binary driver) and **Alembic** migrations (`backend/alembic/versions/0001_initial_schema.py`). Portable `JSONB` variants allow PostgreSQL `JSONB` storage in production while preserving SQLite `:memory:` compatibility for fast isolated unit tests.

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    MODEL_CONFIGS {
        uuid id PK
        varchar name UK
        varchar provider
        varchar provider_model_name
        text base_url
        boolean enabled
        integer priority
        jsonb capability_tags
        integer context_window
        integer estimated_memory_mb
        jsonb metadata
        timestamptz created_at
        timestamptz updated_at
    }

    REQUEST_LOGS {
        uuid id PK
        timestamptz created_at
        varchar status
        varchar requested_model
        varchar selected_model
        varchar provider
        integer latency_ms
        integer input_tokens
        integer output_tokens
        varchar error_code
        text error_message
        jsonb request_metadata
        varchar policy_name
        varchar policy_version
    }

    ROUTING_DECISIONS {
        uuid id PK
        uuid request_id FK "UNIQUE, ON DELETE CASCADE"
        timestamptz created_at
        varchar policy_name
        varchar policy_version
        uuid selected_model_id FK "ON DELETE SET NULL"
        text explanation
        jsonb decision_trace
    }

    RESOURCE_SNAPSHOTS {
        uuid id PK
        timestamptz captured_at
        double cpu_percent
        bigint memory_used_mb
        bigint memory_available_mb
        boolean gpu_available
        double gpu_utilization_percent
        bigint gpu_memory_used_mb
        bigint gpu_memory_total_mb
        jsonb source
    }

    PROVIDER_HEALTH {
        uuid id PK
        varchar provider
        varchar model_name
        varchar state
        integer consecutive_failures
        timestamptz last_success_at
        timestamptz last_failure_at
        integer last_latency_ms
        timestamptz updated_at
    }

    REQUEST_LOGS ||--o| ROUTING_DECISIONS : "has one trace"
    MODEL_CONFIGS ||--o{ ROUTING_DECISIONS : "selected by"
```

## 2. Table Specifications & Indexes

### `model_configs`
Stores registered gateway models without fabricating capabilities or memory estimates (`capability_tags=[]`, `context_window=NULL`, `estimated_memory_mb=NULL` by default until explicitly configured).
- **Unique Constraints:** `uq_model_configs_name` on `name`
- **Indexes:** `ix_model_configs_enabled_priority` on `(enabled, priority)`

### `request_logs`
Persists sanitized completion outcomes (no raw prompt or response bodies stored by default).
- **Statuses:** `succeeded`, `failed`, `timed_out`
- **Indexes:**
  - `ix_request_logs_created_at_desc` on `(created_at DESC)`
  - `ix_request_logs_status_created_at_desc` on `(status, created_at DESC)`
  - `ix_request_logs_selected_model_created_at_desc` on `(selected_model, created_at DESC)`

### `routing_decisions`
Stores human-readable `explanation` and structured JSONB `decision_trace` (candidates considered, excluded reasons, score breakdowns, resource snapshot, and fallback attempts).
- **Foreign Keys:**
  - `request_id -> request_logs.id` (`ON DELETE CASCADE`)
  - `selected_model_id -> model_configs.id` (`ON DELETE SET NULL`)
- **Indexes:**
  - Unique `ix_routing_decisions_request_id` on `(request_id)`
  - `ix_routing_decisions_created_at_desc` on `(created_at DESC)`

### `resource_snapshots`
Point-in-time CPU, RAM, and optional NVIDIA GPU measurements throttled by `RESOURCE_SNAPSHOT_INTERVAL_SECONDS` (default `15s`).
- **Indexes:** `ix_resource_snapshots_captured_at_desc` on `(captured_at DESC)`

### `provider_health`
Synchronized circuit breaker and health tracking per `(provider, model_name)` pair.
- **Unique Constraints:** `uq_provider_health_provider_model_name` on `(provider, model_name)`
- **Partial Unique Index:** `uq_provider_health_provider_null_model` on `(provider) WHERE model_name IS NULL` (prevents duplicate provider-level rows caused by SQL `NULL != NULL` uniqueness behavior).

## 3. Running Migrations & Seeding

Run migrations inside the running `backend` container (without destroying persistent volumes):

```powershell
# Check current revision
docker compose exec backend alembic current

# Apply migrations to head
docker compose exec backend alembic upgrade head

# Optional: run idempotent initial Ollama model verification & seed (llama3.2:1b)
docker compose exec backend python -m app.database.seed
```

> On startup, `FastAPI` lifespan also executes an idempotent startup probe (`_startup_seed_verified_models`) once `model_configs` exists, verifying `llama3.2:1b` against `http://ollama:11434/api/tags` without pulling new models.

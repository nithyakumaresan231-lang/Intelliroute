# API Reference

All versioned endpoints are prefixed with `/api/v1` (configurable via `API_V1_PREFIX`). Interactive OpenAPI documentation is available at `http://localhost:8000/docs` (Swagger UI) and `http://localhost:8000/redoc`.

## 1. Authentication Status

> **Important:** User/API-key authentication is **not implemented** in Phases 0–9. All endpoints are currently open on the configured host/Docker network and protected by CORS allow-lists, Redis rate limiting (`rate_limit_enabled`), and bounded generation concurrency (`concurrency_max_in_flight`). Do not expose ports directly to untrusted public networks without placing an authenticating reverse proxy or adding API key middleware in front of the gateway.

## 2. Common Headers & Standardized Error Envelope

- **Correlation:** `X-Request-ID` (optional UUID or client correlation string; echoed on all responses).
- **Rate Limiting:** `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`; `Retry-After` on `429` / `503`.
- **Standard Error Payload:**

```json
{
  "error": {
    "code": "not_found",
    "message": "Model 'unknown-model' is not registered.",
    "request_id": "5b79f8b2-1a4b-4e8d-9f41-9f31e2c52b12",
    "details": { "model": "unknown-model" }
  }
}
```

| HTTP Status | Error Codes | Meaning |
| --- | --- | --- |
| `400` | `bad_request`, `model_disabled`, `unsupported_provider` | Invalid request option (e.g., `stream=true` unsupported) or disabled model. |
| `404` | `not_found` | Requested model or request/benchmark ID does not exist. |
| `422` | `validation_error` | Pydantic request schema validation error. |
| `429` | `rate_limit_exceeded` | Redis fixed-window limit reached (`Retry-After` included). |
| `502` | `provider_bad_response` | Upstream provider returned invalid/HTTP error payload. |
| `503` | `service_unavailable`, `provider_unavailable`, `model_unavailable`, `circuit_open`, `no_eligible_model`, `concurrency_limit_exceeded` | Dependency unavailable, circuit open, saturation, or no eligible routing candidate. |
| `504` | `provider_timeout`, `gateway_timeout` | Upstream generation exceeded `PROVIDER_REQUEST_TIMEOUT_SECONDS`. |

---

## 3. Endpoints

### `GET /health` & `GET /api/v1/health`
Liveness and dependency status report for Database, Redis, and Ollama. Always returns HTTP `200` with `status: "ok" | "degraded"`.

### `GET /health/ready` & `GET /api/v1/health/ready`
Strict readiness probe returning HTTP `200` when all dependencies are healthy, or HTTP `503` when any check fails.

---

### `GET /api/v1/models`
List registered models from PostgreSQL alongside `provider_health`.

- **Query Parameters:**
  - `include_disabled` (`bool`, default `false`)
  - `verify_live` (`bool`, default `false` — probes Ollama `/api/tags` to refresh availability)

---

### `POST /api/v1/chat/completions`
Execute a **non-streaming** unified chat completion using an explicit registered model or `model="auto"`.

- **Request Body (`ChatCompletionRequest`):**

```json
{
  "model": "auto",
  "messages": [
    { "role": "system", "content": "Be concise." },
    { "role": "user", "content": "Write a Python function to reverse a string." }
  ],
  "temperature": 0.2,
  "max_tokens": 64,
  "metadata": {
    "routing_policy": "adaptive",
    "task_type": "coding",
    "allow_fallback": true
  }
}
```

- **Supported Parameters:**
  - `model` (`string`, required): Registered model name or `"auto"`
  - `messages` (`list[{role, content}]`, required, non-empty)
  - `temperature` (`float`, `0.0–2.0`, default `0.7`)
  - `max_tokens` (`int | null`, `1–32768`)
  - `top_p` (`float | null`, `0.0–1.0`)
  - `stop` (`list[string] | null`)
  - `stream` (`bool`, default `false` — `stream=true` raises `400 bad_request`)
  - `metadata` (`object`): Optional hints (`routing_policy`: `adaptive` | `fixed_priority` | `round_robin`; `task_type`: `general` | `coding` | `reasoning` | `summarization`; `allow_fallback`: `bool`)

- **Response (`200 OK`):** Returns OpenAI-aligned `choices[0].message.content`, `usage` (populated only when reported by Ollama, otherwise `null`), `latency_ms`, `provider`, `status`, and `routing` (`policy_name`, `policy_version`, `selected_model`, `explanation`, `original_model`, `fallback_used`, `candidates_considered`).

---

### `GET /api/v1/requests`
List paginated sanitized request logs ordered newest-first.
- **Query Parameters:** `limit` (`1–100`, default `20`), `offset` (`>=0`), `status`, `model`, `policy`.

### `GET /api/v1/requests/{request_id}`
Return sanitized request metadata and the joined `routing_decision` (`explanation` and `decision_trace`).

---

### `GET /api/v1/resources/current`
Collect live CPU/RAM telemetry via `psutil` and optional NVIDIA GPU metrics (`gpu_available: false` keeps GPU numeric metrics `null`, never `0`).
- **Query Parameters:** `force_persist` (`bool`, default `false`).

---

### `GET /api/v1/benchmarks/runs`, `/latest`, `/runs/{run_id}`
Read-only endpoints exposing completed Phase 8 benchmark JSON artifacts from `BENCHMARK_REPORTS_DIR` (`/app/benchmark_reports` in Docker). Returns `execution_status: "no_runs"` when empty rather than fabricating runs.

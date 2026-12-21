# Deployment & Operations Guide

IntelliRoute runs via Docker Compose (`docker-compose.yml`) with seven services on an isolated bridge network (`intelliroute-net`) and five named persistent volumes.

## 1. Service Inventory & Resource Limits

Limits in `docker-compose.yml` are tuned for a 16 GB RAM workstation running Windows 11 + Docker Desktop:

| Container | Image / Context | CPU Cap | Mem Limit | Host Port | Persistence |
| --- | --- | ---: | ---: | --- | --- |
| `intelliroute-postgres` | `postgres:16-alpine` | `1.0` | `384 MB` | *Internal `5432`* | `postgres_data` |
| `intelliroute-redis` | `redis:7-alpine` | `0.5` | `256 MB` | *Internal `6379`* | `redis_data` |
| `intelliroute-ollama` | `ollama/ollama:latest` | `6.0` | `3 GB` | `${OLLAMA_PORT:-11434}:11434` | `ollama_data` |
| `intelliroute-backend` | `./backend/Dockerfile` | `1.5` | `512 MB` | `${BACKEND_PORT:-8000}:8000` | Read-only `./benchmarks/reports` mount |
| `intelliroute-frontend` | `./frontend/Dockerfile` | `0.5` | `128 MB` | `${FRONTEND_PORT:-3000}:80` | None |
| `intelliroute-prometheus` | `prom/prometheus:v2.55.1` | `1.0` | `384 MB` | `${PROMETHEUS_PORT:-9090}:9090` | `prometheus_data` |
| `intelliroute-grafana` | `grafana/grafana:11.4.0` | `0.5` | `256 MB` | `${GRAFANA_PORT:-3001}:3000` | `grafana_data` |

## 2. Environment Configuration

Create `.env` from `.env.example` before starting services:

```powershell
Copy-Item .env.example .env
```

Set strong credentials for:
- `POSTGRES_PASSWORD`
- `GRAFANA_ADMIN_PASSWORD`

Do **not** set `CORS_ORIGINS=["*"]` with `CORS_ALLOW_CREDENTIALS=true` or outside `APP_ENV=development` (enforced by `Settings._validate_cors_safety`).

## 3. Startup & Shutdown

### Default CPU-Compatible Stack
```powershell
docker compose up --build -d
docker compose ps
```

### Optional NVIDIA GPU Passthrough Override
When Docker Desktop NVIDIA GPU passthrough is enabled (`docker-compose.gpu.yml`):
```powershell
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build -d
```

### Safe Shutdown (Preserves Volumes & Models)
```powershell
docker compose down
```
> **Never execute `docker compose down -v`** unless you intentionally want to wipe PostgreSQL, Redis, Prometheus, Grafana, and downloaded Ollama model storage.

## 4. Health Checks & Post-Start Verification

```powershell
# Verify all 7 containers report (healthy)
docker compose ps

# Verify PostgreSQL migrations are at head
docker compose exec backend alembic upgrade head

# Verify registered Ollama model presence
docker compose exec ollama ollama list
curl.exe -s http://localhost:8000/api/v1/health/ready
```

## 5. Troubleshooting

- **Host port `11434` already in use:** If a host Ollama service already binds `11434`, set `OLLAMA_PORT=11435` in `.env` while keeping internal `OLLAMA_BASE_URL=http://ollama:11434` for container-to-container traffic.
- **Database not initialized after first boot:** Run `docker compose exec backend alembic upgrade head` followed by `docker compose exec backend python -m app.database.seed`.
- **Docker backend shows `GPU Telemetry Unavailable`:** Expected on default CPU-only backend containers without `nvidia-smi` mounted inside the Python container; CPU and RAM routing checks remain active.
- **Frontend `/api/*` errors:** Verify `intelliroute-backend` is healthy (`http://localhost:8000/health`) and `frontend/nginx.conf` proxies `/api/` to `http://backend:8000`.

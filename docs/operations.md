# Operations

## Local runtimes

Run the API and worker as separate processes:

```bash
alembic upgrade head
uvicorn app.main:app --host 0.0.0.0 --port 8000
python -m app.workers.document_worker
```

Or start the complete local stack:

```bash
docker compose up --build
docker compose ps
```

The Compose API waits for healthy PostgreSQL and Redis, runs Alembic, and exposes
port 8000. The worker waits for the API migration/health gate and publishes both
ARQ and per-worker Redis heartbeat keys. PostgreSQL and Redis use named volumes.

## Health

- `/health/live`: process liveness only and never checks dependencies.
- `/health/ready`: checks PostgreSQL and Redis and returns HTTP 503 when either is
  unavailable.
- `/health`: structured component status; returns `healthy`, `degraded`, or
  `unhealthy`.
- `/api/v1/health`, `/api/v1/ready`, and `/api/v1/readiness`: compatibility routes.
- worker: ARQ publishes `workers:arq:health`; the application also refreshes
  `workers:{worker_id}:heartbeat` with `WORKER_HEALTH_TTL_SECONDS`.

API readiness deliberately does not require an active worker. Queue acceptance and
worker capacity are separate operational signals.

PostgreSQL and Redis probes have independent deadlines, configured with
`HEALTH_POSTGRES_TIMEOUT_SECONDS` and `HEALTH_REDIS_TIMEOUT_SECONDS` (2 seconds
each by default). A failed or timed-out probe increments the same bounded
dependency metric and returns only `unavailable`; liveness never waits for either
dependency.

## Recovery thresholds

- `JOB_QUEUED_STALE_AFTER_SECONDS` defaults to 60 seconds and detects jobs committed
  by the API but not successfully handed to Redis.
- `JOB_STALE_AFTER_SECONDS` defaults to 300 seconds and detects claimed jobs whose
  worker heartbeat stopped. It must remain greater than `JOB_TIMEOUT_SECONDS`.

Queued recovery refreshes `queued_at` as an expiring database lease. A Redis error
restores the previous stale timestamp, so the next scheduled pass can try again
without failing the document or consuming a processing attempt.

## Metrics

`GET /metrics` exposes:

- `documents_uploaded_total`, `documents_deduplicated_total`;
- `document_jobs_queued_total`, `document_jobs_completed_total`,
  `document_jobs_failed_total`, `document_jobs_retried_total`;
- `document_jobs_processing`, `document_processing_duration_seconds`;
- `provider_requests_total`, `provider_failures_total`;
- `webhook_deliveries_total`, `webhook_failures_total`.

Labels use bounded values such as `provider`, `status`, `error_type`, identity type,
failure reason, and dependency; identifiers and filenames are never labels. Docker
Compose sets `PROMETHEUS_MULTIPROC_DIR` on API
and worker and mounts one shared metrics directory. A one-shot initialization
service clears stale metric shards before the two runtimes start; `/metrics` creates
a fresh `MultiProcessCollector` per scrape and therefore aggregates both processes.

Authentication and API-key failures, rate-limit rejections, readiness dependency
failures, audit-write failures, and request latency are also measured. User,
document, job, correlation, URL, and email values never become labels.

## OpenTelemetry

Tracing is disabled by default. Enable it with:

```text
OTEL_TRACING_ENABLED=true
OTEL_SERVICE_NAME=production-ai-document-backend
OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318/v1/traces
```

The endpoint is optional; no collector is needed for local startup or tests.
FastAPI, SQLAlchemy, Redis, HTTPX, worker jobs, acceptance, enqueue, claim,
extraction, persistence, recovery, and webhooks are instrumented. Outbound trace
URLs retain only network origins and sensitive headers are not captured.

## Rate-limit failure policy

The internal Redis fixed-window limiter is environment-namespaced and hashes
identities before building keys. `RATE_LIMIT_FAIL_OPEN=true` is the default:
Redis failure logs a structured warning and allows the request, while readiness
still reports Redis unavailable. Set it to `false` only when denial during a Redis
outage is operationally preferable. Rejections return HTTP 429 and `Retry-After`.

## Validation and troubleshooting

```bash
ruff check .
pytest --cov=app --cov-report=term-missing
alembic upgrade head
alembic downgrade -1
alembic upgrade head
docker compose config --quiet
```

For a stuck job, inspect its persisted status, attempts, `heartbeat_at`, and
`queued_at`; do not edit Redis payloads. Stale recovery will re-enqueue eligible
`QUEUED` jobs and reclaim eligible `PROCESSING` jobs. Both an enqueue error returned
to the API and a crash before enqueue remain recoverable as an old `QUEUED` record.

Structured logs carry request, document, job, provider, attempt, worker, outcome,
and duration context where available without including business payloads or secrets.

CI keeps the complete SQLite unit/coverage job and adds a restricted integration
job backed by health-checked PostgreSQL 16 and Redis 7 services. The integration
gate runs the PostgreSQL migration round trip plus `alembic check`, the concurrent
single-use refresh-token race, and the real Redis Lua/TTL rate-limit test. Service
data is ephemeral to the job and the tests delete only their own Redis namespace.

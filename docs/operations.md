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

- `/api/v1/health`: liveness; only confirms the API process can answer.
- `/api/v1/readiness`: executes a database query and Redis ping; returns HTTP 503
  when either required dependency is unavailable.
- worker: ARQ publishes `workers:arq:health`; the application also refreshes
  `workers:{worker_id}:heartbeat` with `WORKER_HEALTH_TTL_SECONDS`.

API readiness deliberately does not require an active worker. Queue acceptance and
worker capacity are separate operational signals.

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

Labels are restricted to `provider`, `status`, and `error_type`; identifiers and
filenames are never labels. Docker Compose sets `PROMETHEUS_MULTIPROC_DIR` on API
and worker and mounts one shared metrics directory. A one-shot initialization
service clears stale metric shards before the two runtimes start; `/metrics` creates
a fresh `MultiProcessCollector` per scrape and therefore aggregates both processes.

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
`QUEUED` jobs and reclaim eligible `PROCESSING` jobs. An enqueue error returned
directly to the API is compensated as `FAILED`; a crash before enqueue is instead
recovered automatically from its old `QUEUED` database record.

Structured logs carry request, document, job, provider, attempt, worker, outcome,
and duration context where available without including business payloads or secrets.

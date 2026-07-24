# Production AI Document Backend

A production-oriented FastAPI service for asynchronous invoice extraction and
deterministic validation. Uploads return immediately, persistent jobs run in a
separate worker, and every result remains inspectable in the database.

## Architecture

```mermaid
flowchart LR
    C[Client] -->|multipart upload| A[FastAPI API]
    A -->|document + job| P[(PostgreSQL)]
    A -->|job UUID only| R[(Redis / ARQ)]
    R --> W[ARQ worker]
    W -->|load and persist| P
    W --> V[AI provider]
    V --> D[Deterministic validator]
    W -. optional terminal event .-> H[Webhook]
    A --> M[Prometheus metrics]
```

The database is the source of truth for document and job state. Redis transports
only job identifiers; document bytes and results are never placed in the queue.
The API, worker, repositories, providers, and deterministic validation are isolated
behind small interfaces. See [architecture](docs/architecture.md) and
[asynchronous processing](docs/async-processing.md).

## Quick start

Requires Python 3.12 and Redis.

```bash
python -m venv .venv
# activate the virtual environment
python -m pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
```

In a second terminal:

```bash
python -m app.workers.document_worker
```

Swagger is available at <http://localhost:8000/docs>. The default
`AI_PROVIDER=mock` is deterministic, works offline, and requires no API key.

## Docker Compose

```bash
docker compose up --build
```

Compose starts API, worker, PostgreSQL, and persistent Redis. The API runs migrations
before serving traffic. Only port 8000 is published; PostgreSQL and Redis remain on
the private Compose network. Credentials are demonstration values and must be
replaced outside local development.

## API

```bash
curl http://localhost:8000/api/v1/health
curl http://localhost:8000/api/v1/readiness
curl -F "file=@examples/valid_invoice.txt;type=text/plain" \
  http://localhost:8000/api/v1/documents
curl http://localhost:8000/api/v1/jobs/JOB_UUID
curl http://localhost:8000/api/v1/documents/DOCUMENT_UUID
curl -X POST http://localhost:8000/api/v1/documents/DOCUMENT_UUID/retry
curl http://localhost:8000/metrics
```

`POST /api/v1/documents` returns `202 Accepted` with `document_id`, `job_id`,
technical job `status`, and `cached`. A SHA-256 cache hit reuses the existing
document and active job. The database uniqueness constraints and transaction
conflict handling also prevent duplicates under concurrent requests.

The document lifecycle is `RECEIVED → PROCESSING → COMPLETED`, `NEEDS_REVIEW`, or
`FAILED`. The technical job lifecycle is `QUEUED → PROCESSING → COMPLETED`, with
`RETRY_SCHEDULED`, `FAILED`, and `CANCELLED` as additional states.
`NEEDS_REVIEW` is a successful technical job: extraction ran, but deterministic
checks found a mismatch.

## Reliability

Temporary provider, timeout, and database connectivity failures use persisted
exponential backoff. Permanent provider/schema errors fail immediately. A scheduled
recovery task atomically reclaims stale `PROCESSING` jobs after the configured
heartbeat threshold. Failed documents can be retried manually without deleting job
history. Details and invariants are in [asynchronous processing](docs/async-processing.md).

Optional terminal webhooks run as separate queue jobs and cannot change a completed
document into a failure. See [webhooks](docs/webhooks.md).

## Configuration and providers

All settings come from environment variables or an ignored `.env`; application
services never read the environment directly. Choose `mock`, `openai`, `anthropic`,
or `gemini` with `AI_PROVIDER`. Remote providers require their corresponding key
and model. See [.env.example](.env.example) and
[provider integration](docs/provider-integration.md).

## Operations and quality

`GET /api/v1/health` is liveness only. `GET /api/v1/readiness` checks database and
Redis and returns 503 if either is unavailable. `GET /metrics` exposes controlled-
cardinality Prometheus counters, a processing gauge, and a duration histogram.
Worker heartbeats are stored in Redis with a TTL.

```bash
make check
alembic upgrade head
alembic downgrade -1
alembic upgrade head
docker compose config --quiet
```

CI uses Python 3.12, Ruff, Pytest, offline fakes, coverage enforcement, a migration
round trip, and Compose validation. See [operations](docs/operations.md).

## Security and known limits

The service limits and validates uploads, verifies PDF signatures, sanitizes errors,
keeps secrets in environment configuration, avoids document bodies and secrets in
logs, caps retries, and uses low-cardinality metric labels. Webhook schemes and
hostnames are validated, but a production deployment still needs an egress allowlist
or equivalent network SSRF protection.

Sprint 2 deliberately defers authentication/authorization, malware scanning, OCR,
object storage, full distributed tracing, advanced dead-letter queues, webhook HMAC
signatures, complete SSRF allowlisting, and Kubernetes. See [security](docs/security.md).

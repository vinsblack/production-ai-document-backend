# Production AI Document Backend

[![CI](https://github.com/vinsblack/production-ai-document-backend/actions/workflows/ci.yml/badge.svg)](https://github.com/vinsblack/production-ai-document-backend/actions/workflows/ci.yml)
[![coverage gate](https://img.shields.io/badge/coverage%20gate-%E2%89%A590%25-brightgreen)](pyproject.toml)
[![Python](https://img.shields.io/badge/python-3.12-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

An asynchronous document pipeline built so that a job cannot be silently lost, with
the failure paths tested rather than described. Invoice extraction is the worked
example.

## What's interesting here

Four things that are easy to get wrong, each with the code and the test that proves
it.

**A job survives a Redis outage.** The document and its `QUEUED` job are committed
to PostgreSQL first. The Redis enqueue happens afterwards, and when it fails the
handoff is only marked deferred — the job stays recoverable instead of vanishing
([`submission.py:130`](app/services/submission.py#L130) ·
[`test_enqueue_failure_remains_recoverable_in_database`](tests/test_submission.py#L86)).
Recovery re-enqueues stale `QUEUED` jobs **without consuming an attempt**, and only
once under concurrency ([`recovery.py:33`](app/services/recovery.py#L33) ·
[`test_stale_queued_job_is_reenqueued_without_starting_attempt`](tests/test_recovery.py#L71)
·
[`test_concurrent_queued_recovery_enqueues_only_once`](tests/test_recovery.py#L145)).
The worker claims a job conditionally in the database, and is the only place
`attempt_count` moves ([`processing.py:160`](app/services/processing.py#L160)).

**Terminal failures are not retried.** Retryability is a classification, not a
counter: only provider timeouts, rate limits, outages, and database operational
errors are retried ([`retry_policy.py:14`](app/services/retry_policy.py#L14) ·
[`test_retryable_exception_classification`](tests/test_retry_policy.py#L17)). A
scanned PDF fails with `TEXT_EXTRACTION_FAILED` and stops at attempt 1 of 3, because
no retry can create a text layer — retrying it would burn paid provider calls on a
document that can never succeed ([demo, step 9](docs/demo.md)).

**Migrations are tested, not assumed.** CI runs `upgrade head → downgrade -1 →
upgrade head` twice: once offline, and once against real PostgreSQL 16 with a schema
drift check afterwards ([`ci.yml:28`](.github/workflows/ci.yml#L28) ·
[`ci.yml:80`](.github/workflows/ci.yml#L80)).

**Production configuration fails at startup, not at first request.** The production
validator rejects `DEBUG`, SQLite, the mock provider, a short or reused JWT secret,
and a missing provider key ([`config.py:117`](app/core/config.py#L117) ·
[`test_insecure_or_invalid_production_configuration_is_rejected`](tests/test_config.py#L153)).

Two CI tiers back all of it: a deterministic offline job with mocked HTTP, a fake
Redis, and an in-memory OTel exporter, plus an integration job on real PostgreSQL 16
and Redis 7 that exercises migrations, refresh-token concurrency, Lua scripts, and
TTLs ([`ci.yml:11`](.github/workflows/ci.yml#L11) ·
[`ci.yml:39`](.github/workflows/ci.yml#L39)). No test calls an AI provider.

The first of those is written up in full — the three windows where a job disappears,
the fixes that do not work, and the compare-and-swap that makes two recovery sweeps
safe — in [The PostgreSQL→Redis handoff problem](docs/postgres-redis-handoff.md).

## Overview

A production-oriented FastAPI service for authenticated, asynchronous invoice
extraction and deterministic validation. PostgreSQL is the source of truth, Redis
and ARQ provide background delivery, and every request can be followed through the
API, worker, provider, persistence, recovery, and optional webhook stages.

A real end-to-end run — PDF submitted, job completed, validated JSON stored, and a
scan rejected terminally — is transcribed in [demo](docs/demo.md) and reproducible
in two commands with `./scripts/demo.sh`. It uses the `mock` provider, so it needs
no API key.

## Document input

| Input | Supported |
| --- | --- |
| PDF with a text layer (digital invoices) | Yes — text extracted with `pypdf` |
| Plain text (`text/plain`) | Yes |
| Scanned PDFs, photographs, images | No — rejected with `TEXT_EXTRACTION_FAILED` (422) |

A PDF is detected by its magic bytes rather than the request content type, because
the content type is client-supplied. OCR is deliberately out of scope: a scan fails
fast and terminally instead of sending unreadable bytes to a paid provider and
extracting fields from noise.

## Architecture

```mermaid
flowchart LR
    C["User or service"] -->|"JWT or X-API-Key"| A["FastAPI + RBAC"]
    A --> L["Redis rate limiter"]
    A -->|"document + QUEUED job"| P[("PostgreSQL")]
    A -->|"job ID + correlation/trace context"| Q[("Redis / ARQ")]
    Q --> W["ARQ worker"]
    W --> V["AI provider"]
    V --> D["Deterministic validator"]
    W --> P
    W -. "terminal webhook" .-> H["External consumer"]
    A --> AU[("Append-only audit events")]
    A --> M["Prometheus metrics"]
    A -. "OpenTelemetry" .-> O["OTLP collector (optional)"]
    W -. "OpenTelemetry" .-> O
```

Redis never carries document content. Database constraints, conditional claims,
persisted attempts, and stale-job recovery protect the PostgreSQL-to-Redis handoff
and worker execution. See [architecture](docs/architecture.md),
[asynchronous processing](docs/async-processing.md), and
[operations](docs/operations.md).

## Technology

Python 3.12, FastAPI, Pydantic Settings, SQLAlchemy asyncio, Alembic, PostgreSQL,
Redis, ARQ, HTTPX, PyJWT, Argon2 via pwdlib, Prometheus, OpenTelemetry, Docker
Compose, Ruff, Pytest, and GitHub Actions.

## Quick start

```bash
python -m venv .venv
# activate the virtual environment
python -m pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
python -m app.cli create-user --email admin@example.com --role admin
uvicorn app.main:app --reload
```

Run the worker in another terminal:

```bash
python -m app.workers.document_worker
```

Swagger is at <http://localhost:8000/docs>. The development-only `mock` provider
works offline. There is intentionally no public registration endpoint; an initial
administrator is provisioned through the interactive CLI after migrations.

## Authentication and authorization

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB as PostgreSQL
    Client->>API: POST /api/v1/auth/token (email + password)
    API->>DB: verify active user and Argon2 hash
    API-->>Client: short access token + refresh token
    Client->>API: Bearer access token
    API->>DB: validate active subject
    API->>API: enforce admin/operator/service role
    Client->>API: POST /api/v1/auth/refresh
    API->>DB: rotate persisted token digest
    API-->>Client: new token pair
```

Access tokens default to 15 minutes. Refresh tokens default to seven days, are
stored only as SHA-256 digests, and are revoked when rotated. Tokens validate
signature, issuer, audience, type, expiry, subject, and active user state. JWT
payloads contain only identity and authorization claims.

Roles are deliberately small:

- `admin`: API-key administration, audit reads, and all document operations;
- `operator`: document operations and manual retry;
- `service`: ordinary document and job operations.

Trusted integrations can use `X-API-Key`. Keys are returned only at creation,
persisted as HMAC-SHA256 digests using `API_KEY_PEPPER`, associated with an active
owner and role, and support revocation and last-used tracking.

```bash
curl -X POST http://localhost:8000/api/v1/auth/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "username=admin@example.com&password=YOUR_PASSWORD"

curl -X POST http://localhost:8000/api/v1/api-keys \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"invoice-ingestor","role":"service"}'
```

## API and processing

Use either `Authorization: Bearer ...` or `X-API-Key: ...` on protected routes.

```bash
curl -F "file=@examples/valid_invoice.txt;type=text/plain" \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "X-Correlation-ID: client-operation-123" \
  http://localhost:8000/api/v1/documents
curl -H "Authorization: Bearer ACCESS_TOKEN" \
  http://localhost:8000/api/v1/jobs/JOB_UUID
curl -H "Authorization: Bearer ACCESS_TOKEN" \
  http://localhost:8000/api/v1/documents/DOCUMENT_UUID
```

Submission returns `202 Accepted`. The document lifecycle is
`RECEIVED → PROCESSING → COMPLETED`, `NEEDS_REVIEW`, or `FAILED`; the job lifecycle
adds `QUEUED`, `RETRY_SCHEDULED`, and `CANCELLED`. A temporary Redis handoff failure
leaves the job recoverable as `QUEUED` and the document as `RECEIVED`.

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB as PostgreSQL
    participant Redis
    participant Worker
    Client->>API: authenticated upload + X-Correlation-ID
    API->>DB: commit document and QUEUED job
    API->>Redis: job ID + correlation ID + trace context
    API-->>Client: 202 + X-Correlation-ID
    Redis->>Worker: backward-compatible payload
    Worker->>DB: conditional claim; increment attempt
    Worker->>Worker: AI extraction + deterministic validation
    Worker->>DB: persist result and terminal state
```

The worker alone increments `attempt_count`, at the successful database claim.
`QUEUED` recovery never consumes an attempt or marks a document failed. See
[provider integration](docs/provider-integration.md) and
[webhooks](docs/webhooks.md).

## Rate limiting, correlation, and audit

Login and refresh are limited by source IP. Protected routes are limited separately
by user or API-key identity. Redis keys are environment-namespaced and contain
hashed identities. The default policy is deliberately **fail-open**: a Redis outage
does not turn the rate limiter into a global API outage; the event is logged and
readiness still fails. Rejections return HTTP 429 and `Retry-After`.

A valid incoming `X-Correlation-ID` is accepted; otherwise the API generates one.
It is returned as both `X-Correlation-ID` and legacy `X-Request-ID`, bound with
`contextvars`, persisted on jobs, propagated through ARQ and outbound calls, and
restored in worker logs. W3C trace context is propagated separately when tracing is
enabled.

Security-sensitive and business-critical actions are stored in `audit_events`.
Login, refresh, API-key management, document submission/retry, and stale recovery
are covered. Audit writes occur as best-effort transactions after the business
transaction; failure is logged and metered without rolling back already committed
business state. Passwords, tokens, raw API keys, document content, and provider
payloads are never audit metadata.

## Health and observability

- `GET /health/live`: process liveness only; no dependency checks.
- `GET /health/ready`: PostgreSQL and Redis readiness; HTTP 503 on failure.
- `GET /health`: structured `healthy`, `degraded`, or `unhealthy` component status.
- `GET /metrics`: Prometheus metrics with bounded labels.

Legacy `/api/v1/health`, `/api/v1/ready`, and `/api/v1/readiness` remain available
for backward compatibility.

OpenTelemetry is opt-in with `OTEL_TRACING_ENABLED=true`. FastAPI, SQLAlchemy,
Redis, HTTPX, worker execution, queueing, claims, extraction, persistence, recovery,
and webhook delivery are traced. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an OTLP/HTTP
trace endpoint; leaving it empty keeps tracing local and requires no collector.
Outbound trace URLs retain only network origins; authentication headers, document
bodies, IDs used as metric labels, and secrets are not recorded.

Prometheus includes authentication/API-key failures, rate-limit rejections,
readiness and audit-write failures, HTTP latency, worker processing latency, job,
provider, and webhook outcomes. No user, document, job, correlation, email, URL, or
exception-message values are metric labels.

## Docker Compose

```bash
docker compose up --build
```

Compose is a development stack with demonstrative credentials and starts the API,
worker, PostgreSQL, and persistent Redis. PostgreSQL and Redis stay on the private
network. Replace all credentials, select a real provider, set
`ENVIRONMENT=production`, and supply unique JWT/API-key secrets in a production
deployment. Production validation rejects SQLite, debug mode, mock providers,
missing provider keys, and development secrets.

## Configuration

Every setting is listed in [.env.example](.env.example) and documented in the
[configuration reference](docs/configuration.md). Important groups include:

- identity: `JWT_*`, access/refresh lifetimes, `API_KEY_PEPPER`;
- abuse controls: anonymous/authenticated limits, window, fail-open policy;
- persistence/queue: database and Redis URLs, job timeouts and recovery thresholds;
- tracing: enable flag, service name, optional OTLP endpoint;
- providers/webhooks: provider key/model, timeouts, retry bounds;
- application: environment, logging, API prefix, upload/validation bounds.

`JOB_QUEUED_STALE_AFTER_SECONDS` intentionally differs from
`JOB_STALE_AFTER_SECONDS`; the latter must exceed `JOB_TIMEOUT_SECONDS`. Settings
fail fast before an insecure production application or worker starts.

## Migrations, testing, and CI

```bash
ruff check .
pytest --cov=app --cov-report=term-missing
alembic upgrade head
alembic downgrade -1
alembic upgrade head
docker compose config --quiet
```

CI provides two complementary levels of validation:

- **Offline validation** runs on Python 3.12 with SQLite, mocked HTTP, fake Redis
  and queue implementations, and an in-memory OpenTelemetry exporter. These tests
  are deterministic and do not contact external AI providers.
- **Integration validation** runs against real PostgreSQL 16 and Redis 7 services.
  It validates Alembic migrations, refresh-token concurrency, Redis Lua scripts,
  TTL behavior, and compatibility with the infrastructure used in deployment.

No test requires an external AI provider, so the complete pipeline remains fully
reproducible.

## Security considerations and known trade-offs

Passwords use Argon2 and raw service keys are not stored. Structured logging
redacts common token/key/password forms, errors are sanitized, uploads are bounded,
and remote provider credentials use headers rather than query strings.

Current deliberate limits are documented in [security](docs/security.md): webhook
URL checks are not complete SSRF protection; rate limiting is fixed-window and
fail-open; audit delivery is best effort rather than an external immutable ledger;
JWT signing currently uses a symmetric secret; document bytes remain in PostgreSQL;
and webhook HMAC signing, malware scanning, OCR, object storage, and Kubernetes are
outside this sprint.

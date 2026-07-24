# Architecture

The backend uses FastAPI for admission, PostgreSQL as the source of truth, Redis and
ARQ for job transport, and a separately deployable worker for processing.

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB as PostgreSQL
    participant Queue as Redis / ARQ
    participant Worker
    participant Provider
    participant Validator

    Client->>API: multipart document
    API->>API: size, media, signature, SHA-256
    API->>DB: create document + processing job
    API->>Queue: enqueue job UUID
    API-->>Client: 202 document_id + job_id
    Queue->>Worker: job UUID
    Worker->>DB: atomically claim job
    Worker->>Provider: extract document
    Provider-->>Worker: untrusted candidate
    Worker->>Validator: deterministic checks
    Worker->>DB: result + terminal document/job state
```

## Responsibilities

- `app/api` owns HTTP contracts and dependency injection.
- `app/services/submission.py` owns deduplication, document/job creation, enqueue
  compensation, and manual retry.
- `app/services/processing.py` owns claims, provider execution, validation, retry
  decisions, and terminal persistence.
- `app/services/recovery.py` atomically recovers stale worker claims.
- `app/queue` hides ARQ behind a small protocol and supplies an offline fake.
- `app/workers` is the separate runtime for document and webhook jobs.
- `app/providers` isolates external HTTP contracts behind `DocumentAIProvider`.
- `app/repositories` isolates reusable SQLAlchemy reads.
- Alembic is the only schema evolution mechanism.

## Sources of truth and consistency

Redis contains job identifiers, scheduling metadata, and ephemeral worker health;
it never contains document content. PostgreSQL contains documents, job history,
attempt counters, errors, heartbeats, and outcomes.

API and worker write Prometheus multiprocess shards to a shared runtime volume.
The API's `/metrics` collector aggregates those shards, so worker outcomes remain
visible without adding an HTTP server to the worker.

A unique index on `documents.sha256` closes the concurrent upload race. A nullable
unique `processing_jobs.active_key` permits at most one active job per document while
retaining all terminal jobs. Conditional SQL updates make worker claims and stale
recovery idempotent.

State transitions that must agree are committed together:

- document `PROCESSING` with job `PROCESSING`;
- document `COMPLETED` or `NEEDS_REVIEW` with job `COMPLETED`;
- document `FAILED` with job `FAILED`;
- document `RECEIVED` with job `QUEUED` or `RETRY_SCHEDULED`.

The queue enqueue occurs after the database transaction. If it fails, the committed
document and job are compensatingly marked `FAILED`, preserving an inspectable,
retryable record instead of an orphaned active job.

## Queue choice

ARQ is lightweight, asyncio-native, supports Redis-backed scheduled retries, unique
job identifiers, worker processes, timeouts, and testable function tasks. It fits the
existing async SQLAlchemy/FastAPI stack with much less operational surface than
Celery. ARQ is currently maintenance-only, so it is isolated behind
`ProcessingQueue`; replacing it does not affect API or domain services.

See [asynchronous processing](async-processing.md) for transition and retry details.

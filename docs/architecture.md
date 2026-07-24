# Architecture

FastAPI owns HTTP admission and authorization, PostgreSQL is the source of truth,
Redis supports rate limiting and ARQ delivery, and a separate worker owns document
processing.

```mermaid
flowchart TB
    subgraph Admission
        C["Client"] --> X["Correlation middleware"]
        X --> A["JWT / API-key authentication"]
        A --> R["RBAC + Redis rate limit"]
        R --> API["Document API"]
    end
    API --> DB[("PostgreSQL")]
    API --> Q[("Redis / ARQ")]
    Q --> W["Worker"]
    W --> DB
    W --> P["AI provider"]
    W -.-> H["Webhook"]
    API --> AU[("Audit events")]
    API --> PM["Prometheus"]
    W --> PM
    API -.-> OT["OpenTelemetry collector (optional)"]
    W -.-> OT
```

## Responsibilities

- `app/api` owns HTTP contracts and dependencies.
- `app/core/security.py` owns password, JWT, and API-key primitives.
- `app/services/auth.py` and `api_keys.py` own identity lifecycles.
- `app/services/rate_limit.py` owns the small Redis fixed-window limiter.
- `app/services/audit.py` owns best-effort, database-backed audit writes.
- `app/services/submission.py` owns deduplication, persistence, queue handoff, and
  manual retry.
- `app/services/processing.py` owns worker claims, providers, validation, retry,
  and terminal persistence.
- `app/services/recovery.py` recovers stale `QUEUED` and `PROCESSING` jobs.
- `app/queue` isolates ARQ and preserves old one-argument job payload support.
- `app/core/telemetry.py` owns optional instrumentation and W3C propagation.
- Alembic is the only schema-evolution mechanism.

## Identity and access

```mermaid
flowchart LR
    B["Bearer JWT"] --> P["Principal"]
    K["X-API-Key"] --> P
    P --> L["Identity-based rate limit"]
    L --> RBAC{"Accepted role?"}
    RBAC -->|"yes"| E["Protected endpoint"]
    RBAC -->|"no"| F["403"]
```

User passwords are Argon2 hashes. Access and refresh JWTs validate issuer, audience,
type, expiry, and subject; persisted refresh-token digests enable rotation and
replay rejection. API keys have an indexed public prefix and a peppered HMAC digest;
the raw value exists only in the creation response. An active user owns every key,
so disabling the owner disables its keys.

Roles remain explicit (`admin`, `operator`, `service`). Operational liveness,
readiness, detailed health, and Prometheus endpoints are intentionally public for
infrastructure probes.

## Sources of truth and consistency

Redis contains rate-limit counters, job identifiers, scheduling data, correlation
and trace context, and worker health. It never contains document bytes. PostgreSQL
contains users, token/key digests, audit events, documents, job history, attempts,
heartbeats, and outcomes.

A unique document digest closes concurrent upload races. A nullable unique
`processing_jobs.active_key` allows one active job per document. Conditional SQL
updates make worker claims and recovery idempotent.

State transitions committed together include:

- document `RECEIVED` with job `QUEUED` or `RETRY_SCHEDULED`;
- document `PROCESSING` with job `PROCESSING`;
- document `COMPLETED` or `NEEDS_REVIEW` with job `COMPLETED`;
- document `FAILED` with a terminal job `FAILED`.

PostgreSQL commit and Redis enqueue are not a distributed transaction. Both an API
crash and a returned Redis handoff error leave the document `RECEIVED` and job
`QUEUED`; stale queued recovery later claims and re-enqueues it. Only a worker claim
increments `attempt_count`.

Audit actions run in a new transaction after the relevant business commit. They are
best effort: an audit failure increments a metric and emits a structured error but
does not roll back business state that is already durable.

## Correlation and tracing

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant DB
    participant ARQ
    participant Worker
    participant External
    Client->>API: X-Correlation-ID + traceparent
    API->>DB: persist correlation_id on job
    API->>ARQ: job ID, correlation ID, W3C carrier
    ARQ->>Worker: optional fields (old payloads still valid)
    Worker->>Worker: restore contextvars + parent trace
    Worker->>External: X-Correlation-ID + instrumented HTTP
```

Correlation IDs support log search and remain separate from OpenTelemetry trace
IDs. `contextvars` keeps concurrent requests isolated. Trace attributes use bounded
operation/provider/outcome values; document bodies are excluded and outbound trace
URLs retain only network origins.

## Queue and metrics choices

ARQ is lightweight and asyncio-native but currently maintenance-only. It stays
behind `ProcessingQueue`, limiting replacement cost. Prometheus multiprocess shards
are shared by API and worker in Compose. Labels are controlled vocabularies; opaque
identifiers never become labels.

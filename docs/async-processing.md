# Asynchronous processing

## Submission and deduplication

The upload endpoint validates bytes, computes SHA-256, then commits one document and
one `QUEUED` job before enqueueing the job UUID. It returns HTTP 202 without invoking
the provider.

The database commit and Redis enqueue cannot form one transaction. If the API process
stops after commit but before enqueue, the persistent `QUEUED` job is recovered after
`JOB_QUEUED_STALE_AFTER_SECONDS`; it is not left waiting indefinitely.

The same state is retained when Redis explicitly rejects the initial enqueue:
the API returns a sanitized 503, records `QUEUE_ENQUEUE_DEFERRED`, and leaves the
document `RECEIVED`, the job `QUEUED`, its active key intact, and `attempt_count=0`.
The stale queue recovery path therefore covers both failure windows without a
premature terminal failure.

`documents.sha256` is unique. If two transactions race, the loser rolls back after
`IntegrityError`, reloads the winning document and active job, and returns a cache
hit. `processing_jobs.active_key` is also unique while non-null, preventing more than
one active job per document. Terminal jobs clear it but remain as history.

## Lifecycles

```mermaid
stateDiagram-v2
    state "Document" as D {
        [*] --> RECEIVED
        RECEIVED --> PROCESSING
        PROCESSING --> COMPLETED
        PROCESSING --> NEEDS_REVIEW
        PROCESSING --> FAILED
        FAILED --> RECEIVED: manual retry
    }
    state "Processing job" as J {
        [*] --> QUEUED
        QUEUED --> PROCESSING
        PROCESSING --> COMPLETED
        PROCESSING --> RETRY_SCHEDULED
        RETRY_SCHEDULED --> PROCESSING
        PROCESSING --> FAILED
    }
```

`NEEDS_REVIEW` means the technical execution succeeded, so its job is `COMPLETED`.

## Retry and timeout

Each worker claim atomically moves a `QUEUED` or `RETRY_SCHEDULED` job to
`PROCESSING`, increments `attempt_count`, records start/heartbeat timestamps, and
moves the document to `PROCESSING`.

Retry delay is:

```text
JOB_RETRY_BASE_SECONDS * 2 ** (attempt_count - 1)
```

Temporary provider, complete-job timeout, and temporary database connectivity errors
are retryable. Invalid provider/schema output and other permanent errors fail
immediately. Retry decisions, sanitized errors, `next_retry_at`, and attempt counts
are persisted before ARQ schedules the next attempt. The final failed attempt moves
both records to `FAILED`.

## Crash recovery

The worker refreshes an expiring Redis heartbeat and runs stale recovery on a
schedule. Recovery covers both sides of the database-to-queue boundary:

- a `QUEUED` job older than `JOB_QUEUED_STALE_AFTER_SECONDS` may represent an API
  crash before Redis enqueue;
- a `PROCESSING` job with a heartbeat older than `JOB_STALE_AFTER_SECONDS` may
  represent a stopped worker.

The thresholds are intentionally separate: queue handoff should normally finish
quickly, while provider execution is allowed to run for the configured job timeout.

For a stale `QUEUED` job, recovery conditionally replaces `queued_at` with a fresh
lease timestamp and assigns a deterministic UUID5 queue ID derived from the previous
queue ID. The job stays `QUEUED`, the document stays `RECEIVED`, and `attempt_count`
does not change. Concurrent recoveries can claim the same database version only
once. If recovery itself stops before enqueue, its lease eventually becomes stale.
If Redis rejects enqueue, the original stale timestamp is restored while the new
queue ID is retained, making the next deterministic recovery ID both new and
traceable.

For a stale `PROCESSING` job, recovery conditionally updates each row:

- if attempts remain, it persists `RETRY_SCHEDULED` and enqueues a uniquely named
  recovery attempt;
- otherwise it persists terminal job/document failure.

Conditional status and heartbeat predicates make concurrent recovery idempotent.
If Redis enqueue fails, the service restores the previous `PROCESSING` state so a
later recovery pass can retry safely.

Every recovery emits a structured audit event. Correlation IDs stored on the job
are included in recovery logs and the new queue payload. When OpenTelemetry is
enabled, the recovery cycle and Redis enqueue produce spans and inject a W3C trace
carrier. Existing queued ARQ calls containing only a job ID remain valid because
the worker's correlation and trace arguments are optional.

## Manual retry

`POST /api/v1/documents/{document_id}/retry` accepts only `FAILED` documents with no
active job. It creates a new job, preserves older job rows, resets only technical
failure state, and returns HTTP 202. A unique active key also closes concurrent
manual-retry races.

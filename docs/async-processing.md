# Asynchronous processing

## Submission and deduplication

The upload endpoint validates bytes, computes SHA-256, then commits one document and
one `QUEUED` job before enqueueing the job UUID. It returns HTTP 202 without invoking
the provider.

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
schedule. Recovery finds `PROCESSING` jobs whose database heartbeat is older than
`JOB_STALE_AFTER_SECONDS` and conditionally updates each row:

- if attempts remain, it persists `RETRY_SCHEDULED` and enqueues a uniquely named
  recovery attempt;
- otherwise it persists terminal job/document failure.

Conditional status and heartbeat predicates make concurrent recovery idempotent.
If Redis enqueue fails, the service restores the previous `PROCESSING` state so a
later recovery pass can retry safely.

## Manual retry

`POST /api/v1/documents/{document_id}/retry` accepts only `FAILED` documents with no
active job. It creates a new job, preserves older job rows, resets only technical
failure state, and returns HTTP 202. A unique active key also closes concurrent
manual-retry races.

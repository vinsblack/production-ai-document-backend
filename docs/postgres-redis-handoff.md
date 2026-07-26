# The PostgreSQL→Redis handoff problem

Why background jobs disappear, and what it takes to make them stop.

This is a walkthrough of one problem and its implementation in this repository. Every
claim links to the code and the test that holds it.

## Five lines that look correct

Almost every async API starts here:

```python
document = await db.insert(document)
job_id = await redis.enqueue(process_document, document.id)
await db.update(document, job_id=job_id)
return {"document_id": document.id, "job_id": job_id}
```

Reviewers approve this. It reads cleanly, the happy path works, and the tests pass.

It also loses jobs, in three different ways.

## Three windows

**Window 1 — the enqueue fails.** Redis is failing over, the connection pool is
exhausted, a `MOVED` arrives mid-resharding. The document row exists and the client
got a 500. Nothing will ever process that document. It is not a lost job in any
queue's sense — the queue never heard about it. It is a row that nobody is looking
for.

**Window 2 — the enqueue succeeds and the process dies before the update.** The
worker may already be running. Your database has no record of the job id, so your
retry logic, your status endpoint, and your operators are all blind to work that is
in flight.

**Window 3 — the queue accepted it and then forgot.** Redis is not a durable store by
default. `appendonly` is off in many deployments, `--save` windows lose seconds, and
a failover to a replica that never received the write silently drops the entry. The
database says the job is queued. Nothing is queued.

Windows 1 and 2 are ordering bugs. Window 3 is an assumption bug: **the queue is a
delivery mechanism, not a source of truth.** Most postmortems that end with "the job
vanished" are Window 3 wearing the costume of Window 1.

## Three fixes that do not work

**"Wrap it in a transaction."** A database transaction cannot roll back a Redis
command. If the commit fails after a successful enqueue, the worker processes a
document that does not exist.

**"Enqueue first, then insert."** Now the worker can start before the row is visible,
and it fails on a missing document. You have moved the race, not closed it.

**"Retry the enqueue in a loop."** This narrows Window 1 and does nothing for Windows
2 and 3. It also converts a fast failure into a slow one while holding a request
open.

The pattern that works is older than all of them: **write the intent durably, then
attempt delivery, and make undelivered intent discoverable.** It is the outbox
pattern, and it does not need an outbox table when the job row already is one.

## Durable state first

In [`submission.py`](../app/services/submission.py#L86) the document and its job are
built together and committed to PostgreSQL **before** Redis is touched:

```python
job = ProcessingJob(
    id=job_id,
    document_id=document_id,
    queue_job_id=str(job_id),      # the queue identity, decided here
    status=JobStatus.QUEUED,
    attempt_count=0,
    queued_at=now,
)
self.session.add_all([document, job])
await self.session.commit()         # <- durable before delivery
```

Two things are decided at this point, and both matter later:

- `status=QUEUED` together with `queued_at`. This pair is what makes an undelivered
  job findable: a job that is `QUEUED` and old is, by definition, one whose delivery
  did not happen.
- `queue_job_id`, the identity the queue will use, is chosen by the database rather
  than returned by the queue. The consequence shows up in the recovery path below.

Only then does delivery happen
([`submission.py:124`](../app/services/submission.py#L124)):

```python
queued = await self.queue.enqueue_processing(job.id, correlation_id=correlation_id)
if not queued:
    raise QueueUnavailableError()
```

Note that `enqueue_processing` returns `bool`
([`ProcessingQueue`](../app/queue/client.py)). A queue client that returns nothing
forces you to treat "no exception" as "delivered", which is not the same statement.

## Failure is deferred, not lost

When delivery fails the request still fails — the client is told the truth. But the
state left behind is deliberate
([`submission.py:131`](../app/services/submission.py#L131)):

```python
document.status = DocumentStatus.RECEIVED
job.status = JobStatus.QUEUED
job.error_code = "QUEUE_ENQUEUE_DEFERRED"
job.error_message = "Queue delivery will be retried by stale-job recovery."
```

The job stays `QUEUED`. It is not marked `FAILED`, because nothing about the document
failed — only its delivery did, and delivery is retryable by someone other than the
caller. The `error_code` exists so an operator reading the row knows which of the two
reasons put it there.

Test:
[`test_enqueue_failure_remains_recoverable_in_database`](../tests/test_submission.py#L86).

## Recovery: two kinds of stale, and they are not the same

[`recovery.py:33`](../app/services/recovery.py#L33) sweeps with two independent
cutoffs:

```python
queued_cutoff     = now - timedelta(seconds=settings.job_queued_stale_after_seconds)
processing_cutoff = now - timedelta(seconds=settings.job_stale_after_seconds)
stale_queued     = await repository.stale_queued(queued_cutoff)
stale_processing = await repository.stale_processing(processing_cutoff)
```

- **Stale `QUEUED`** means *delivery never happened*. Windows 1 and 3 both land here,
  and they are indistinguishable from the database — which is fine, because the
  remedy is identical: deliver it now.
- **Stale `PROCESSING`** means *a worker took it and died*. A different question with
  a different answer, because an attempt was already consumed.

Collapsing these into one "stale job" sweep is a common mistake. It leads to either
re-delivering in-flight work, or refusing to re-deliver work that was never
delivered.

Configuration enforces the relationship that makes the distinction meaningful:
`JOB_STALE_AFTER_SECONDS` must exceed `JOB_TIMEOUT_SECONDS`
([`config.py`](../app/core/config.py#L107)) — otherwise recovery reclaims jobs that
are merely slow.

## Recovery races itself

The interesting failure is not Redis. It is two recovery sweeps running at once — two
replicas, or a cron overlapping its previous run.

The fix is a conditional update whose `WHERE` clause carries the state the caller
believed ([`recovery.py:69`](../app/services/recovery.py#L69)):

```python
result = await self.session.execute(
    update(ProcessingJob)
    .where(
        ProcessingJob.id == job.id,
        ProcessingJob.status == JobStatus.QUEUED,
        ProcessingJob.queued_at == previous_queued_at,        # compare
        ProcessingJob.queue_job_id == previous_queue_job_id,  # compare
    )
    .values(queued_at=claim_time, queue_job_id=queue_job_id)  # and swap
)
if result.rowcount != 1:
    await self.session.rollback()
    return False
```

`rowcount != 1` is the whole concurrency control. The loser of the race observes zero
updated rows and withdraws — no lock, no advisory lock, no leader election. The
database's row-level serialisation is already the arbiter; you only have to ask it a
question whose answer distinguishes winner from loser.

Test:
[`test_concurrent_queued_recovery_enqueues_only_once`](../tests/test_recovery.py#L145).

## The queue identity is derived from database state

This is the part that is easy to miss, and it is what makes the two systems agree.

```python
@staticmethod
def _queued_recovery_id(job_id, previous_queue_job_id) -> str:
    seed = previous_queue_job_id or str(job_id)
    return f"queued-recovery:{uuid.uuid5(job_id, seed)}"
```

The new queue job id is a **deterministic function of the previous database state**.
Two concurrent recoverers that read the same `previous_queue_job_id` compute the
*same* id. So even in the window where both attempt an enqueue, the queue's own
job-id deduplication rejects the second one.

That gives two independent guards over one invariant:

| Guard | Mechanism | Catches |
| --- | --- | --- |
| PostgreSQL | compare-and-swap, `rowcount == 1` | the second recoverer, before it acts |
| Redis / ARQ | deduplication on job id | the second recoverer, if it acts anyway |

Neither is redundant, because they fail differently. A random UUID here would have
left the second guard useless, and the bug would only appear under concurrency in
production.

## When re-delivery fails, undo the claim

Having claimed the job by moving `queued_at` forward, a failed enqueue must move it
back — otherwise the job looks freshly queued and the next sweep skips it for another
full interval ([`recovery.py:98`](../app/services/recovery.py#L98)):

```python
if not queued:
    restored = await self.session.execute(
        update(ProcessingJob)
        .where(
            ProcessingJob.id == job.id,
            ProcessingJob.queued_at == claim_time,       # only if still ours
            ProcessingJob.queue_job_id == queue_job_id,
        )
        .values(
            queued_at=previous_queued_at,                # give the staleness back
            error_code="QUEUED_RECOVERY_ENQUEUE_FAILED",
        )
    )
```

The compensating update is itself conditional. If something else has since touched
the row, this one does not stomp it.

Test:
[`test_queued_recovery_redis_failure_remains_recoverable`](../tests/test_recovery.py#L166).

## The invariant: attempts belong to workers

None of the above touches `attempt_count`. It moves in exactly one place: the
worker's conditional claim
([`processing.py:160`](../app/services/processing.py#L160)).

The reason is a budget. `max_attempts` exists to stop a document that keeps failing
from being processed forever. A delivery that never reached a worker did not consume
a chance to succeed — charging it to the document's budget means a long Redis outage
can exhaust the retry budget of every queued document without a single provider call
having been made. The documents then fail permanently, for an infrastructure problem
that has since been fixed.

The test name says the invariant out loud:
[`test_stale_queued_job_is_reenqueued_without_starting_attempt`](../tests/test_recovery.py#L71).

The same principle applies at the other end of the pipeline: retryability is a
classification, not a counter
([`retry_policy.py:14`](../app/services/retry_policy.py#L14)). Only provider
timeouts, rate limits, outages, and database operational errors are retried. A
document that cannot succeed — a scanned PDF with no text layer, say — stops at
attempt 1 of 3 rather than burning three paid provider calls to reach the same
answer.

## Testing it without a cluster

The failure modes above are all orderings, and orderings are cheap to test when the
seams are in the right places.

- **Enqueue failure** is a queue double that returns `False` or raises. That is why
  `enqueue_processing` returns `bool` rather than `None`.
- **Concurrency** needs two sessions and one row, not two machines. The assertion is
  on the *count* of successful enqueues, not on timing.
- **Staleness** is a settings value, so a test moves a cutoff instead of sleeping.

CI runs this twice: a deterministic offline job with mocked HTTP, a fake Redis, and an
in-memory OpenTelemetry exporter
([`ci.yml:11`](../.github/workflows/ci.yml#L11)), and an integration job against real
PostgreSQL 16 and Redis 7 that exercises migrations, refresh-token concurrency, Lua
scripts, and TTLs ([`ci.yml:39`](../.github/workflows/ci.yml#L39)). No test calls an
AI provider, so the suite is reproducible.

The offline job is the one that runs on every push. The integration job is the one
that catches the difference between what SQLite tolerates and what PostgreSQL
enforces.

## What this does not solve

Being explicit about the edges, because a pattern presented as complete is a pattern
that will surprise someone:

- **Exactly-once processing.** This is at-least-once with idempotent re-delivery. A
  worker that crashes after calling a provider but before committing will call it
  again.
- **Redis durability.** Nothing here makes Redis durable. It makes Redis
  *disposable*, which is the more useful property: losing the queue costs one
  recovery interval, not the work.
- **Provider-side duplicates.** If the provider charges per call, at-least-once means
  you can be charged twice for one document. The terminal-vs-retryable classification
  bounds that cost; it does not eliminate it.
- **Ordering.** Jobs are not delivered in submission order, and recovery makes that
  more visible.

## The shape, without the code

1. Commit the work item and its `QUEUED` state to a durable store first.
2. Decide the queue's identity for that item in the durable store, deterministically.
3. Attempt delivery. Return a boolean, not silence.
4. On failure, leave the item discoverable and say why in a field an operator reads.
5. Sweep for undelivered items on a different clock from crashed ones.
6. Claim with compare-and-swap; let `rowcount` pick the winner.
7. Undo the claim conditionally if delivery fails again.
8. Never charge an attempt for a delivery that no worker saw.

Steps 2, 6, and 8 are the ones usually missing. They are also the three that only
fail under concurrency or during an outage — which is to say, never in development.

---

Implementation: [architecture](architecture.md) ·
[asynchronous processing](async-processing.md) · [operations](operations.md) ·
[end-to-end demo](demo.md)

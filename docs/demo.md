# End-to-end demo

A full run against the `docker-compose` stack: PostgreSQL, Redis, the API, and the
ARQ worker. The `mock` provider is used, so the run needs **no API key and costs
nothing**, and anyone who clones the repository gets the same output.

Reproduce it with:

```bash
docker compose up -d --build
./scripts/demo.sh
```

The transcript below is a real run, not an illustration.

## 0. The stack

```
$ docker compose ps
api       running   healthy
postgres  running   healthy
redis     running   healthy
worker    running   healthy
```

## 1-3. Migrations, admin user, token

There is no public registration endpoint by design; the first administrator is
created through the CLI after migrations.

```
$ docker compose exec -T api alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.

$ docker compose exec -T api python -m app.cli create-user --email admin@example.com --role admin
Created admin user admin@example.com (e22acad5-93bb-4cc9-bf92-a58f3ee90da9).

$ curl -X POST .../auth/token -d "username=...&password=..."
acquired (388 chars): eyJhbGciOiJIUzI1NiIs...
```

## 4. Three PDFs, each with a real text layer

```
  ok.pdf        %PDF-  636 bytes
  mismatch.pdf  %PDF-  632 bytes
  scan.pdf      %PDF-  575 bytes   <- valid PDF, zero glyphs: what a scan looks like
```

## 5. Submit

```
$ curl -F "file=@ok.pdf;type=application/pdf" -H "X-Correlation-ID: demo-ok-001" .../documents
HTTP/1.1 202 Accepted
x-correlation-id: demo-ok-001

{
    "document_id": "4eaa7ba7-4a0f-43a5-8dca-6760764369a8",
    "job_id": "c9f06fb6-cd30-45e3-a935-4a011e2e41dd",
    "status": "QUEUED",
    "cached": false
}
```

The correlation ID supplied by the client is echoed back and persisted on the job.

## 6. The job reaches a terminal state

```json
{
  "status": "COMPLETED",
  "attempt_count": 1,
  "max_attempts": 3,
  "error_code": null,
  "started_at": "2026-07-26T13:38:42.706522Z",
  "completed_at": "2026-07-26T13:38:42.719939Z"
}
```

## 7. Stored result: extraction plus deterministic validation

```json
{
  "status": "COMPLETED",
  "content_type": "application/pdf",
  "size_bytes": 636,
  "provider": "mock",
  "extraction_result": {
    "document_type": "invoice",
    "invoice_number": "INV-SYNTH-001",
    "invoice_date": "2026-01-15",
    "supplier": "Synthetic Supplier Ltd",
    "currency": "EUR",
    "subtotal": "100.00",
    "tax": "22.00",
    "total": "122.00",
    "line_items": [
      {
        "description": "Synthetic consulting service",
        "quantity": "2",
        "unit_price": "50.00",
        "total": "100.00"
      }
    ],
    "confidence": "0.99"
  },
  "validation_result": {
    "is_valid": true,
    "checks": [
      { "code": "LINE_ITEMS_SUM",       "passed": true, "expected": "100.00", "actual": "100.00" },
      { "code": "LINE_ITEM_1_TOTAL",    "passed": true, "expected": "100.00", "actual": "100.00" },
      { "code": "TOTAL_MISMATCH",       "passed": true, "expected": "122.00", "actual": "122.00" },
      { "code": "NON_NEGATIVE_AMOUNTS", "passed": true },
      { "code": "VALID_CURRENCY",       "passed": true, "actual": "EUR" },
      { "code": "REQUIRED_FIELDS",      "passed": true }
    ]
  }
}
```

The `mock` provider returns fixed field values, so `Synthetic Supplier Ltd` is
expected here — the mock does not read the invoice contents to build a result.
Which raises the fair question the next step answers.

## 8. Proof that the PDF text layer really was parsed

`mismatch.pdf` carries the string `INVALID_TOTAL` **inside its text layer** and
nowhere else — not in the filename, not in a header, not in the request. The `mock`
provider changes the total it returns only when it sees that string in the document
text. If the PDF were still being decoded as UTF-8, the marker would be unreachable
and nothing would change.

```json
{
  "document_status": "NEEDS_REVIEW",
  "total_returned": "125.00",
  "is_valid": false,
  "failed_checks": [
    {
      "code": "TOTAL_MISMATCH",
      "passed": false,
      "expected": "122.00",
      "actual": "125.00",
      "message": "Total does not match subtotal plus tax."
    }
  ]
}
```

Two things are demonstrated at once: the text layer was extracted, and the
deterministic validator catches a provider result that does not add up. Note the
document is `NEEDS_REVIEW`, not `FAILED` — the pipeline succeeded, the *content*
did not validate. Those are deliberately different states.

## 9. A scan fails fast and terminally

```json
{
  "status": "FAILED",
  "attempt_count": 1,
  "max_attempts": 3,
  "error_code": "TEXT_EXTRACTION_FAILED",
  "error_message": "No machine-readable text could be extracted from the document. Scanned documents are not supported.",
  "next_retry_at": null
}
```

`attempt_count` stays at 1 of 3 and `next_retry_at` is null: the failure is
terminal, because no retry can create a text layer. A retryable classification here
would burn paid provider calls on a document that can never succeed.

## 10. Audit trail and readiness

Audit events are append-only:

```json
[
  { "action": "document.submit", "created_at": "2026-07-26T13:38:44.924901Z" },
  { "action": "document.submit", "created_at": "2026-07-26T13:38:43.762421Z" },
  { "action": "document.submit", "created_at": "2026-07-26T13:38:42.557564Z" },
  { "action": "auth.login",      "created_at": "2026-07-26T13:38:42.507200Z" }
]
```

```json
{
  "status": "ready",
  "components": { "database": { "status": "ok" }, "redis": { "status": "ok" } }
}
```

## What this run does not show

- **Real AI extraction.** The `mock` provider returns fixed values. Point
  `AI_PROVIDER` at `anthropic`, `openai`, or `gemini` with a key to see a real
  extraction; the PDF text layer reaches all of them through the same code path.
- **OCR.** Out of scope — see the input table in the [README](../README.md).
- **Retry and recovery behaviour.** Covered by the integration job in CI against
  real PostgreSQL and Redis, and by `tests/test_recovery.py`.

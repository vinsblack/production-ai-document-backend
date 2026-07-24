# Webhooks

Webhook delivery is optional and disabled globally by default. Enable
`WEBHOOKS_ENABLED=true` and submit a multipart `webhook_url` with a document.

Terminal events are:

- `document.completed`;
- `document.needs_review`;
- `document.failed`.

Example payload:

```json
{
  "event": "document.completed",
  "document_id": "731ca492-42c4-4a9a-8682-ae2286f40e1d",
  "job_id": "67c73c75-9fbc-474c-a9f2-f3833f111ea7",
  "status": "COMPLETED",
  "timestamp": "2026-07-24T12:00:00+00:00"
}
```

Delivery is a separate ARQ task with its own timeout and bounded exponential retry.
A delivery failure increments webhook metrics and is logged without the URL; it
never changes a completed document or job to `FAILED`.

`X-Correlation-ID` follows the document job into the webhook request. When tracing
is enabled, the ARQ payload also carries W3C trace context and HTTPX emits the
outbound client span. Trace URL attributes retain only the network origin.

URLs must use HTTP or HTTPS, include a hostname, and contain no embedded username or
password. Redirects are disabled. These are baseline protections, not complete SSRF
defense. Production needs a destination allowlist or egress proxy, IP/range controls,
DNS rebinding defenses, TLS policy, and HMAC request signatures. Avoid query-string
secrets; the service intentionally never logs the destination URL.

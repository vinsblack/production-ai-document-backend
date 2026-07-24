# Security

## Identity controls

Passwords use pwdlib's recommended Argon2 configuration. Request-time hashing and
verification run in AnyIO's bounded worker-thread pool so the asynchronous API
event loop remains responsive; malformed hashes still produce the same generic
authentication failure. There is no public registration endpoint; an initial user
is created interactively with:

```bash
python -m app.cli create-user --email admin@example.com --role admin
```

JWT access tokens are short-lived. Refresh tokens are longer-lived, stored only as
SHA-256 digests, rotated at use, and rejected after revocation, expiry, subject
deactivation, or replay. Token validation requires signature, algorithm, issuer,
audience, subject, role, type, JTI, issued-at time, and expiry.

API keys are intended for trusted machine clients. The complete key is returned
once; PostgreSQL stores only an indexed prefix and an HMAC-SHA256 digest keyed by
`API_KEY_PEPPER`. Keys have an owner, role, active flag, revocation timestamp, and
last-used timestamp. Disabling the owner also denies the key.

Protected document/job routes accept either Bearer JWT or `X-API-Key`, but reject
ambiguous dual credentials. Administrative key management and audit reads require
`admin`; manual retry accepts `admin` or `operator`. Health and metrics remain
public for infrastructure.

## Abuse controls

Login and refresh are rate-limited by source IP. Protected endpoints are
rate-limited by the authenticated user or API-key identifier. Redis keys include
the deployment environment and a one-way identity hash. The fixed-window limiter
returns HTTP 429 and `Retry-After`.

The default is intentionally fail-open when Redis is unavailable: availability is
preserved, a structured warning is logged, and readiness reports failure. This is
a portfolio backend trade-off, not a substitute for edge rate limiting or a WAF.

## Audit and redaction

The append-only `audit_events` table records actor type/ID, authentication method,
action, target, result, timestamp, correlation ID, source IP, and bounded metadata.
Covered actions include login success/failure, refresh, API-key create/revoke,
document submit/retry, and stale-job recovery.

Audit writes are best effort in a transaction after the corresponding business
commit. An audit database failure cannot undo durable business state; it emits
`audit_write_failed` and increments `audit_write_failures_total`. Deployments that
require non-repudiation should additionally stream events to an immutable external
ledger.

The JSON formatter redacts Bearer tokens, application API-key formats, and common
password/token/key assignments. Code does not log authorization headers, raw API
keys, provider keys, database/Redis URLs, document bodies, provider payloads, or
webhook URLs. Gemini credentials use `x-goog-api-key`, not a URL query parameter.
Trace URL attributes discard query strings, and instrumentors do not enable
sensitive-header capture.

## Data and network protections

The service bounds uploads, checks accepted media types/PDF signatures, rejects NUL
text, validates provider output as untrusted data, sanitizes client errors, caps
timeouts/retries, and uses database constraints plus conditional updates for
idempotency. Document content never enters Redis.

Webhook URLs require HTTP(S), a hostname, and no embedded credentials; redirects
are disabled. This is not complete SSRF prevention. Production needs an egress
allowlist/proxy, private/metadata-range blocking, DNS rebinding defenses, TLS
policy, and HMAC webhook signatures.

## Production requirements and known limits

Pydantic settings reject insecure production defaults, including SQLite, debug,
development JWT/API-key secrets, mock providers, and missing provider credentials.
Use a secret manager, TLS termination, least-privilege PostgreSQL/Redis accounts,
credential rotation, encrypted storage, and an approved data retention policy.

Current limits include symmetric JWT signing, fixed-window fail-open rate limiting,
best-effort local audit persistence, PostgreSQL document-byte storage, and no
malware scanning, OCR, object storage, webhook signing, full SSRF allowlist, or
Kubernetes.

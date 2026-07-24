# Security

Secrets are read by `pydantic-settings` from the environment or an ignored `.env`.
Only blank or demonstrative configuration belongs in `.env.example`.

The service:

- never puts document content in Redis or logs document bodies, provider payloads,
  extracted personal data, API keys, authorization headers, or webhook query tokens;
- emits opaque request/job identifiers and structured operational metadata;
- caps upload size and accepts only supported media types;
- validates PDF magic bytes and rejects NUL-containing plain text;
- treats all provider output as untrusted and validates it with Pydantic plus
  deterministic business checks;
- returns uniform, sanitized errors without client-facing stack traces;
- caps provider, job, and webhook timeouts and retry counts;
- uses database constraints and conditional updates to prevent duplicate active jobs;
- exposes only controlled-cardinality metric labels;
- keeps PostgreSQL and Redis off public host ports in Docker Compose;
- accepts webhook URLs only with HTTP(S), a hostname, and no embedded credentials,
  and refuses redirects during delivery.

Basic URL validation does not fully prevent SSRF. Production must add an explicit
destination allowlist or controlled egress proxy, DNS/IP checks that remain valid
after resolution, and network policy blocking private/metadata ranges. Webhook HMAC
signatures and secret rotation are also deferred.

Production deployments should additionally use a secret manager, TLS termination,
authentication and role-based authorization, upload rate limits, malware scanning,
encrypted storage, retention/deletion controls, least-privilege database accounts,
Redis authentication/TLS where required, and centralized audit logs.

Outside Sprint 2: malware scanning, OCR, authentication/authorization, complete
distributed tracing, advanced dead-letter queues, HMAC webhook signing, complete
SSRF allowlisting, object storage, and Kubernetes.

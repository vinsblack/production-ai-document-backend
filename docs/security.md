# Security

Secrets are read by `pydantic-settings` from the environment or an ignored `.env`.
Only blank or demonstrative configuration belongs in `.env.example`.

The service:

- never logs API keys, document bodies, extracted fields, or environment dumps;
- emits opaque request IDs and structured operational metadata;
- caps upload size before processing;
- accepts only `text/plain` and `application/pdf`;
- validates the PDF magic header and rejects NUL-containing plain text;
- returns uniform error bodies without stack traces.

Production deployments should use a secret manager, TLS termination, authentication,
rate limiting, malware scanning, strict network egress rules, encrypted storage,
retention controls, and a dedicated database account. Compose credentials are local
examples and must not be reused in a deployed environment.


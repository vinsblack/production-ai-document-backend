# Provider integration

Every provider implements `DocumentAIProvider.extract_document(...)` and returns an
`ExtractionCandidate`. The pipeline never imports or calls a provider directly.

Set `AI_PROVIDER` to `mock`, `openai`, `anthropic`, or `gemini`. For a remote
provider, also set the matching API key and model variables. Missing keys produce
a configuration error; credentials are never included in logs.

`PROVIDER_TIMEOUT_SECONDS` controls the HTTP timeout passed explicitly to every
remote adapter (default: 60 seconds, allowed range: greater than 0 through 300).
Provider modules do not read environment variables directly.

The built-in mock is deterministic and offline:

- `VALID_INVOICE` produces a consistent invoice that becomes `COMPLETED`;
- `INVALID_TOTAL` preserves an inconsistent total and becomes `NEEDS_REVIEW`;
- `PROVIDER_ERROR` produces a persisted `FAILED` document.

Remote adapters use HTTPX and official HTTP endpoints so SDK details do not leak into
application code. They are intentionally minimal Sprint 1 integrations: production
hardening should add typed response adapters, retry policy, rate-limit handling,
PDF-native or OCR input, telemetry, and provider contract tests.

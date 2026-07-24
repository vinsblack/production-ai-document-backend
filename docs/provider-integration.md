# Provider integration

Every provider implements `DocumentAIProvider.extract_document(...)` and returns an
`ExtractionCandidate`. The worker depends on this protocol, not on a provider SDK.
Provider modules receive settings through construction and never read environment
variables directly.

Set `AI_PROVIDER` to `mock`, `openai`, `anthropic`, or `gemini`. Remote providers
also require the matching key and model. Missing keys produce a sanitized
configuration error; credentials and complete payloads are never logged.

`PROVIDER_TIMEOUT_SECONDS` limits a single HTTP request. `JOB_TIMEOUT_SECONDS`
separately limits the complete worker attempt. HTTP adapters use HTTPX with explicit
timeouts and map outcomes into retry policy:

- timeouts, 429, and 500/502/503/504 are temporary and retryable;
- 401/403, invalid JSON/schema, missing response fields, and other permanent
  provider failures are not retried;
- every persisted public message is sanitized and contains no response body.

Outbound requests propagate `X-Correlation-ID` when one is active and are
automatically traced when OpenTelemetry is enabled. Provider keys are sent only in
headers (including Gemini's `x-goog-api-key`); outbound trace URLs retain only
network origins, and authentication headers are not captured.

The offline mock supports:

- `VALID_INVOICE`: deterministic `COMPLETED`;
- `INVALID_TOTAL`: deterministic `NEEDS_REVIEW`;
- `TRANSIENT_ERROR_THEN_SUCCESS`: one retry, then `COMPLETED`;
- `PROVIDER_TIMEOUT`: retryable timeout;
- `PERMANENT_PROVIDER_ERROR` and legacy `PROVIDER_ERROR`: terminal provider error.

Remote adapters intentionally remain compact. A production integration should add
provider contract tests, model/version governance, token and cost accounting,
provider-specific rate-limit telemetry, PDF-native input or OCR, and an approved
data-processing/retention policy.

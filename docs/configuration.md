# Configuration reference

Settings are loaded case-insensitively from environment variables and an optional
ignored `.env` file. Application services receive validated settings through
dependency injection; they do not read environment variables directly.

| Variable | Default | Purpose |
|---|---:|---|
| `APP_NAME` | `Production AI Document Backend` | OpenAPI/service display name |
| `APP_VERSION` | `0.1.0` | OpenAPI/service version |
| `ENVIRONMENT` | `development` | `development`, `test`, `staging`, or `production`; namespaces rate-limit keys |
| `DEBUG` | `false` | FastAPI debug mode; forbidden in production |
| `API_PREFIX` | `/api/v1` | Versioned application route prefix |
| `DATABASE_URL` | SQLite development URL | Async SQLAlchemy SQLite or PostgreSQL URL; production requires PostgreSQL |
| `HEALTH_POSTGRES_TIMEOUT_SECONDS` | `2` | PostgreSQL readiness-probe deadline; greater than 0 and at most 30 seconds |
| `HEALTH_REDIS_TIMEOUT_SECONDS` | `2` | Redis readiness-probe deadline; greater than 0 and at most 30 seconds |
| `LOG_LEVEL` | `INFO` | Root structured-log severity |
| `JWT_SECRET` | development-only value | HMAC signing secret; production requires a unique value of at least 32 characters |
| `JWT_ALGORITHM` | `HS256` | Allowed JWT signing algorithm |
| `JWT_ISSUER` | repository name | Required JWT issuer |
| `JWT_AUDIENCE` | `production-ai-document-api` | Required JWT audience |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Access-token lifetime, 1–60 minutes |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh-token lifetime, 1–90 days and longer than access lifetime |
| `API_KEY_PEPPER` | development-only value | HMAC secret for stored API-key digests; unique 32+ character value in production |
| `RATE_LIMIT_ANONYMOUS_REQUESTS` | `10` | Per-IP, per-auth-route requests in one window |
| `RATE_LIMIT_AUTHENTICATED_REQUESTS` | `120` | Per-identity requests across protected routes in one window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Fixed-window duration |
| `RATE_LIMIT_FAIL_OPEN` | `true` | Allow (`true`) or reject (`false`) when Redis rate limiting fails |
| `OTEL_TRACING_ENABLED` | `false` | Enables tracing and automatic instrumentation |
| `OTEL_SERVICE_NAME` | repository name | OpenTelemetry `service.name` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | Optional OTLP/HTTP trace endpoint, including `/v1/traces` when required |
| `MAX_UPLOAD_SIZE_MB` | `10` | Maximum accepted upload, 1–100 MiB |
| `VALIDATION_TOLERANCE` | `0.01` | Decimal total-validation tolerance |
| `PROVIDER_TIMEOUT_SECONDS` | `60` | Individual outbound provider request timeout |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis/ARQ/rate-limit connection URL |
| `JOB_QUEUE_NAME` | `document-processing` | ARQ queue name |
| `JOB_MAX_ATTEMPTS` | `3` | Maximum actual worker claims |
| `JOB_TIMEOUT_SECONDS` | `120` | Whole worker-attempt timeout |
| `JOB_RETRY_BASE_SECONDS` | `5` | Exponential retry base |
| `JOB_QUEUED_STALE_AFTER_SECONDS` | `60` | Orphaned `QUEUED` handoff threshold |
| `JOB_STALE_AFTER_SECONDS` | `300` | Stale `PROCESSING` heartbeat threshold; must exceed job timeout |
| `WORKER_HEALTH_TTL_SECONDS` | `60` | Per-worker Redis heartbeat TTL |
| `WEBHOOKS_ENABLED` | `false` | Enables terminal webhook enqueue |
| `WEBHOOK_TIMEOUT_SECONDS` | `10` | Outbound webhook timeout |
| `WEBHOOK_MAX_ATTEMPTS` | `3` | Bounded ARQ webhook attempts |
| `AI_PROVIDER` | `mock` | `mock`, `openai`, `anthropic`, or `gemini`; mock is forbidden in production |
| `ANTHROPIC_API_KEY` | empty | Anthropic credential, required when selected in production |
| `ANTHROPIC_MODEL` | `claude-sonnet-4-20250514` | Anthropic model identifier |
| `OPENAI_API_KEY` | empty | OpenAI credential, required when selected in production |
| `OPENAI_MODEL` | `gpt-4.1-mini` | OpenAI model identifier |
| `GEMINI_API_KEY` | empty | Gemini credential, required when selected in production |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model identifier |

Production validation rejects debug mode, SQLite, demonstrative JWT/API-key
secrets, mock providers, missing selected-provider credentials, malformed URLs,
invalid numeric bounds, and inconsistent token/job lifetimes. Secret values belong
in a deployment secret manager and must never be committed.

The two health deadlines are validated identically in development, test, staging,
and production. Keep them short enough for the platform readiness deadline; a
timeout is reported as an unavailable component without exposing the connection
URL or the underlying exception.

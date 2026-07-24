# Production AI Document Backend

A production-oriented FastAPI service for deterministic invoice extraction and
validation. Documents pass through a provider-independent pipeline and are persisted
with their extraction, validation checks, and lifecycle status.

## Architecture

```mermaid
flowchart LR
    C[Client] --> A[FastAPI]
    A --> F[File validation and SHA-256]
    F --> D[(PostgreSQL or SQLite)]
    F --> P[Provider protocol]
    P --> M[Mock]
    P --> O[OpenAI]
    P --> N[Anthropic]
    P --> G[Gemini]
    P --> V[Deterministic validator]
    V --> D
```

The API layer delegates to services; services depend on the `DocumentAIProvider`
protocol and repositories, not provider SDKs. See [architecture](docs/architecture.md).

## Quick start

Requires Python 3.12.

```bash
python -m venv .venv
# activate the virtual environment
python -m pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload
```

Swagger is available at <http://localhost:8000/docs>. The default `AI_PROVIDER=mock`
works offline and requires no API key.

## Docker

```bash
docker compose up --build
```

This starts the API and PostgreSQL, runs migrations, and exposes port 8000.
Compose credentials are intentionally local demonstration values; production
deployments must inject unique secrets.

## Configuration and providers

All configuration is read centrally from environment variables or `.env`.
Copy `.env.example`; never commit `.env`. Choose `mock`, `openai`, `anthropic`, or
`gemini` with `AI_PROVIDER`. Remote providers require their matching API key and
model. Their HTTP adapters are optional runtime integrations and are not exercised
by offline CI. `PROVIDER_TIMEOUT_SECONDS` configures their explicit HTTP timeout.
Details: [provider integration](docs/provider-integration.md).

## API examples

```bash
curl http://localhost:8000/api/v1/health
curl -F "file=@examples/valid_invoice.txt;type=text/plain" \
  http://localhost:8000/api/v1/documents
curl http://localhost:8000/api/v1/documents
curl http://localhost:8000/api/v1/documents/00000000-0000-0000-0000-000000000000
```

The mock understands `VALID_INVOICE`, `INVALID_TOTAL`, and `PROVIDER_ERROR`.

## Status semantics

- `COMPLETED`: extraction schema and deterministic checks passed.
- `NEEDS_REVIEW`: schema is valid but one or more deterministic checks failed.
- `FAILED`: provider execution, parsing, or extraction schema validation failed.
- `RECEIVED` and `PROCESSING`: transient lifecycle states.

Numeric mismatches are recorded and never silently corrected.

## Quality and tests

```bash
make check
```

CI uses Python 3.12, Ruff, Pytest, and coverage with synthetic data and the mock
provider. Tests run against temporary SQLite databases and need no external service.

## Security

The service never logs document bodies, extracted personal data, keys, or environment
contents. It enforces upload size and verifies PDF signatures instead of trusting
extensions alone. Review the [security guide](docs/security.md).

## Current limits and roadmap

Sprint 1 processes requests synchronously, stores JSON in the database, recognizes
plain text and basic PDF signatures, and sends text-oriented payloads to remote
providers. It does not yet perform PDF OCR, malware scanning, authentication,
background processing, distributed locking for simultaneous duplicate uploads,
or provider retry/rate-limit orchestration.

Next steps: object storage, OCR, asynchronous jobs, authentication/RBAC, observability
export, concurrent deduplication conflict recovery, and provider contract tests.

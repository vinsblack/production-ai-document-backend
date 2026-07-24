# Production AI Document Backend

A production-oriented FastAPI reference project for AI-assisted document processing, structured extraction, deterministic validation and automation.

This repository demonstrates how to build an AI backend where model output is never accepted blindly. Every extraction is schema-validated, reconciled with deterministic checks and assigned an explicit processing state.

## Why this project exists

Many AI demos stop after sending a document to a model and returning JSON. Real systems need stronger guarantees:

- repeatable API contracts;
- validation of untrusted model output;
- deterministic business checks;
- caching and duplicate detection;
- explicit failure and manual-review states;
- persistence, testing and deployment support.

DocFlow AI implements those foundations in a compact, readable codebase.

## Main capabilities

- FastAPI REST API
- PDF and text upload
- SHA-256 content fingerprinting
- extraction-result cache
- provider abstraction for Anthropic, OpenAI, Gemini and custom integrations
- deterministic mock provider
- Pydantic validation
- invoice reconciliation checks
- SQLModel persistence
- SQLite for local development
- PostgreSQL-ready configuration
- Docker and Docker Compose
- Pytest suite
- GitHub Actions CI
- OpenAPI and Swagger documentation

## Processing flow

```text
Upload
  |
  v
Content fingerprint
  |
  +---- cached result found ----> Return previous result
  |
  v
AI extraction provider
  |
  v
Pydantic schema validation
  |
  v
Deterministic reconciliation
  |
  +---- valid ---------> COMPLETED
  |
  +---- inconsistent --> NEEDS_REVIEW
  |
  +---- exception -----> FAILED
```

## Project structure

```text
app/
  api/          HTTP routes
  core/         configuration and logging
  db/           database engine and sessions
  models/       persistence models
  schemas/      API and extraction contracts
  services/     orchestration, AI provider and validation
tests/          API and processing tests
docs/           architecture notes
examples/       safe synthetic examples
```

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Open:

- Swagger UI: `http://localhost:8000/docs`
- Health endpoint: `http://localhost:8000/api/v1/health`

## Try the API

Create a small text file:

```bash
echo "VALID" > invoice.txt
```

Upload it:

```bash
curl -X POST "http://localhost:8000/api/v1/documents" \
  -H "accept: application/json" \
  -H "Content-Type: multipart/form-data" \
  -F "file=@invoice.txt;type=text/plain"
```

To demonstrate manual review:

```bash
echo "INVALID_TOTAL" > inconsistent-invoice.txt
```

The mock provider intentionally returns an inconsistent total and the system responds with `NEEDS_REVIEW`.

## Test

```bash
pytest
ruff check .
```

## Docker

```bash
docker compose up --build
```

## Bring your own AI provider

The repository never contains an API key. Each developer chooses the provider at runtime through environment variables:

```env
AI_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-own-key
```

Supported providers:

| Provider | `AI_PROVIDER` value | Required variable |
|---|---|---|
| Built-in deterministic demo | `mock` | none |
| Anthropic Claude | `anthropic` | `ANTHROPIC_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` |

Copy `.env.example` to `.env`, select one provider and add only your own key. The `.env` file is excluded by `.gitignore` and must never be committed.

```bash
cp .env.example .env
```

The provider boundary is intentionally replaceable, so Azure OpenAI, AWS Bedrock, local models or other services can be added without changing the validation and persistence pipeline.

## AI provider integration

`app/services/ai_provider.py` defines the provider boundary. The included mock provider is deterministic and does not require an API key.

Anthropic, OpenAI and Gemini adapters are included. A custom provider can implement:

```python
class AIProvider:
    def extract_invoice(self, content: bytes) -> dict:
        ...
```

The remaining pipeline does not need to know whether the result came from OpenAI, Anthropic, Gemini or a local model.

## Engineering decisions

### AI output is untrusted

The provider returns a candidate payload. Pydantic validates its structure and the validation service independently checks mathematical consistency.

### Duplicate work is avoided

The document content is hashed before extraction. Identical files reuse the existing persisted result.

### Manual review is a first-class state

An inconsistent result is not silently corrected and is not treated as a technical failure. It becomes `NEEDS_REVIEW`.

### Routes stay thin

HTTP handlers validate transport concerns and delegate processing to services. This keeps the domain logic testable and replaceable.

## Roadmap

- asynchronous queue worker;
- PostgreSQL migrations with Alembic;
- object storage;
- authentication and rate limiting;
- OpenTelemetry tracing;
- webhook delivery;
- human review workflow.

## Privacy and provenance

This is an original demonstration project built with synthetic data. It does not contain customer code, production prompts, private schemas, credentials or proprietary business rules from any external project.

## License

MIT

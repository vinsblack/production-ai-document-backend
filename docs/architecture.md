# Architecture

The backend follows a small layered architecture:

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant Files
    participant Repository
    participant Provider
    participant Validator
    Client->>API: multipart upload
    API->>Files: size, media, signature validation
    Files-->>API: bytes
    API->>Repository: lookup SHA-256
    alt cache hit
        Repository-->>Client: existing document
    else new content
        API->>Provider: extract_document
        Provider-->>API: ExtractionCandidate
        API->>Validator: deterministic checks
        Validator-->>API: ValidationResult
        API->>Repository: persist status and results
        Repository-->>Client: document
    end
```

`app/api` owns HTTP concerns, `services` owns orchestration and validation,
`providers` isolates external APIs, and `repositories` isolates SQLAlchemy queries.
Alembic is the authoritative schema evolution mechanism. SQLite supports local
development and isolated tests; PostgreSQL is the production target.


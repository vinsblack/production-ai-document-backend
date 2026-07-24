from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class ProcessingMetrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.documents_uploaded = Counter(
            "documents_uploaded_total",
            "Documents submitted to the API.",
            registry=self.registry,
        )
        self.documents_deduplicated = Counter(
            "documents_deduplicated_total",
            "Document submissions resolved by SHA-256 deduplication.",
            registry=self.registry,
        )
        self.jobs_queued = Counter(
            "document_jobs_queued_total",
            "Processing jobs accepted by the queue.",
            registry=self.registry,
        )
        self.jobs_completed = Counter(
            "document_jobs_completed_total",
            "Processing jobs completed successfully.",
            ["status"],
            registry=self.registry,
        )
        self.jobs_failed = Counter(
            "document_jobs_failed_total",
            "Processing jobs that failed permanently.",
            ["error_type"],
            registry=self.registry,
        )
        self.jobs_retried = Counter(
            "document_jobs_retried_total",
            "Processing attempts scheduled for retry.",
            ["error_type"],
            registry=self.registry,
        )
        self.jobs_processing = Gauge(
            "document_jobs_processing",
            "Processing jobs currently executing in this process.",
            registry=self.registry,
            multiprocess_mode="livesum",
        )
        self.processing_duration = Histogram(
            "document_processing_duration_seconds",
            "End-to-end document processing duration.",
            registry=self.registry,
        )
        self.provider_requests = Counter(
            "provider_requests_total",
            "AI provider requests.",
            ["provider"],
            registry=self.registry,
        )
        self.provider_failures = Counter(
            "provider_failures_total",
            "AI provider failures.",
            ["provider", "error_type"],
            registry=self.registry,
        )
        self.webhook_deliveries = Counter(
            "webhook_deliveries_total",
            "Successful webhook deliveries.",
            registry=self.registry,
        )
        self.webhook_failures = Counter(
            "webhook_failures_total",
            "Failed webhook delivery attempts.",
            ["error_type"],
            registry=self.registry,
        )
        self.authentication_failures = Counter(
            "authentication_failures_total",
            "Failed JWT or password authentication attempts.",
            ["reason"],
            registry=self.registry,
        )
        self.api_key_authentication_failures = Counter(
            "api_key_authentication_failures_total",
            "Failed API-key authentication attempts.",
            ["reason"],
            registry=self.registry,
        )
        self.rate_limit_rejections = Counter(
            "rate_limit_rejections_total",
            "Requests rejected by the Redis rate limiter.",
            ["identity_type"],
            registry=self.registry,
        )
        self.readiness_failures = Counter(
            "readiness_failures_total",
            "Readiness dependency failures.",
            ["dependency"],
            registry=self.registry,
        )
        self.audit_write_failures = Counter(
            "audit_write_failures_total",
            "Audit records that could not be persisted.",
            registry=self.registry,
        )
        self.request_duration = Histogram(
            "http_request_duration_seconds",
            "HTTP request duration by method and status code.",
            ["method", "status_code"],
            registry=self.registry,
        )


metrics = ProcessingMetrics()

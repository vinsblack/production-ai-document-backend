from unittest.mock import AsyncMock, Mock

from prometheus_client import generate_latest

from app.services.audit import AuditRecord, AuditService


async def test_audit_failure_is_best_effort_and_measured(test_metrics) -> None:
    session = Mock()
    session.commit = AsyncMock(side_effect=ConnectionError("database unavailable"))
    session.rollback = AsyncMock()
    written = await AuditService(session, test_metrics).record(
        AuditRecord(
            actor_type="system",
            action="test.action",
            result="failure",
            metadata={"reason": "synthetic"},
        )
    )
    assert written is False
    session.rollback.assert_awaited_once()
    rendered = generate_latest(test_metrics.registry).decode()
    assert "audit_write_failures_total 1.0" in rendered


async def test_document_audit_event_is_queryable_and_contains_no_payload(
    client,
) -> None:
    submitted = await client.post(
        "/api/v1/documents",
        headers={"X-Correlation-ID": "audit-correlation"},
        files={"file": ("invoice.txt", b"audit-document-secret", "text/plain")},
    )
    assert submitted.status_code == 202
    response = await client.get(
        "/api/v1/audit-events",
        params={"action": "document.submit"},
    )
    assert response.status_code == 200
    event = response.json()["items"][0]
    assert event["action"] == "document.submit"
    assert event["result"] == "success"
    assert event["correlation_id"] == "audit-correlation"
    assert event["event_metadata"] == {"cached": False}
    assert "audit-document-secret" not in response.text

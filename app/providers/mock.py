from datetime import date
from decimal import Decimal

from app.core.exceptions import (
    ProviderInvalidResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.schemas.extraction import ExtractionCandidate, LineItem
from app.services.text_extraction import document_text


class MockDocumentAIProvider:
    name = "mock"

    def __init__(self) -> None:
        self._calls: dict[bytes, int] = {}

    async def extract_document(
        self, content: bytes, filename: str, content_type: str
    ) -> ExtractionCandidate:
        del filename, content_type
        # Same text the HTTP providers see, so a PDF behaves identically here.
        marker = document_text(content).upper()
        self._calls[content] = self._calls.get(content, 0) + 1
        if "TRANSIENT_ERROR_THEN_SUCCESS" in marker and self._calls[content] == 1:
            raise ProviderUnavailableError()
        if "PROVIDER_TIMEOUT" in marker:
            raise ProviderTimeoutError()
        if "PERMANENT_PROVIDER_ERROR" in marker or "PROVIDER_ERROR" in marker:
            raise ProviderInvalidResponseError()

        total = Decimal("125.00") if "INVALID_TOTAL" in marker else Decimal("122.00")
        return ExtractionCandidate(
            document_type="invoice",
            invoice_number="INV-SYNTH-001",
            invoice_date=date(2026, 1, 15),
            supplier="Synthetic Supplier Ltd",
            customer="Synthetic Customer Ltd",
            currency="EUR",
            subtotal=Decimal("100.00"),
            tax=Decimal("22.00"),
            total=total,
            line_items=[
                LineItem(
                    description="Synthetic consulting service",
                    quantity=Decimal("2"),
                    unit_price=Decimal("50.00"),
                    total=Decimal("100.00"),
                )
            ],
            confidence=Decimal("0.99"),
        )

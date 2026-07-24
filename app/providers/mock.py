from datetime import date
from decimal import Decimal

from app.core.exceptions import ProviderExecutionError
from app.schemas.extraction import ExtractionCandidate, LineItem


class MockDocumentAIProvider:
    name = "mock"

    async def extract_document(
        self, content: bytes, filename: str, content_type: str
    ) -> ExtractionCandidate:
        del filename, content_type
        marker = content.decode("utf-8", errors="ignore").upper()
        if "PROVIDER_ERROR" in marker:
            raise ProviderExecutionError("Synthetic provider failure.")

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


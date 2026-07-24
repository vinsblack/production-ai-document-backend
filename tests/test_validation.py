from datetime import date
from decimal import Decimal

from app.schemas.extraction import ExtractionCandidate, LineItem
from app.services.validation import validate_extraction


def candidate(**changes: object) -> ExtractionCandidate:
    values = {
        "document_type": "invoice",
        "invoice_number": "SYN-1",
        "invoice_date": date(2026, 1, 1),
        "supplier": "Synthetic Supplier",
        "customer": "Synthetic Customer",
        "currency": "EUR",
        "subtotal": Decimal("10.00"),
        "tax": Decimal("2.20"),
        "total": Decimal("12.20"),
        "line_items": [
            LineItem(
                description="Synthetic item",
                quantity=Decimal("2"),
                unit_price=Decimal("5.00"),
                total=Decimal("10.00"),
            )
        ],
        "confidence": Decimal("0.90"),
    }
    values.update(changes)
    return ExtractionCandidate.model_validate(values)


def test_valid_document_passes_all_checks() -> None:
    result = validate_extraction(candidate())
    assert result.is_valid
    assert all(check.passed for check in result.checks)


def test_validator_does_not_correct_total() -> None:
    result = validate_extraction(candidate(total=Decimal("99.00")))
    total_check = next(check for check in result.checks if check.code == "TOTAL_MISMATCH")
    assert not result.is_valid
    assert total_check.expected == "12.20"
    assert total_check.actual == "99.00"


def test_tolerance_is_applied() -> None:
    result = validate_extraction(
        candidate(total=Decimal("12.205")), tolerance=Decimal("0.01")
    )
    assert result.is_valid


def test_negative_and_invalid_currency_are_rejected() -> None:
    result = validate_extraction(
        candidate(currency="ZZZ", tax=Decimal("-1.00"), total=Decimal("9.00"))
    )
    failed = {check.code for check in result.checks if not check.passed}
    assert {"NON_NEGATIVE_AMOUNTS", "VALID_CURRENCY"} <= failed


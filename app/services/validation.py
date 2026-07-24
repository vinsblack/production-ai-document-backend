from decimal import Decimal

from app.schemas.extraction import ExtractionCandidate, ValidationCheck, ValidationResult

VALID_CURRENCIES = {"EUR", "USD", "GBP", "CHF", "JPY", "CAD", "AUD"}


def validate_extraction(
    candidate: ExtractionCandidate, tolerance: Decimal = Decimal("0.01")
) -> ValidationResult:
    checks: list[ValidationCheck] = []

    def add(
        code: str,
        passed: bool,
        expected: Decimal | str | None,
        actual: Decimal | str | None,
        message: str,
    ) -> None:
        checks.append(
            ValidationCheck(
                code=code,
                passed=passed,
                expected=str(expected) if expected is not None else None,
                actual=str(actual) if actual is not None else None,
                message=message,
            )
        )

    computed_lines = sum((item.total for item in candidate.line_items), Decimal("0"))
    add(
        "LINE_ITEMS_SUM",
        abs(computed_lines - candidate.subtotal) <= tolerance,
        candidate.subtotal,
        computed_lines,
        "Line item totals must equal subtotal.",
    )
    for index, item in enumerate(candidate.line_items):
        computed = item.quantity * item.unit_price
        add(
            f"LINE_ITEM_{index + 1}_TOTAL",
            abs(computed - item.total) <= tolerance,
            computed,
            item.total,
            "Line item total must equal quantity times unit price.",
        )
    expected_total = candidate.subtotal + candidate.tax
    add(
        "TOTAL_MISMATCH",
        abs(expected_total - candidate.total) <= tolerance,
        expected_total,
        candidate.total,
        "Total does not match subtotal plus tax.",
    )
    amounts = [candidate.subtotal, candidate.tax, candidate.total] + [
        value
        for item in candidate.line_items
        for value in (item.quantity, item.unit_price, item.total)
    ]
    add(
        "NON_NEGATIVE_AMOUNTS",
        all(value >= 0 for value in amounts),
        "all values >= 0",
        "all values >= 0" if all(value >= 0 for value in amounts) else "negative value",
        "Invoice amounts must not be negative.",
    )
    currency = candidate.currency.upper()
    add(
        "VALID_CURRENCY",
        currency in VALID_CURRENCIES,
        "supported ISO 4217 currency",
        currency,
        "Currency must be supported.",
    )
    required = [
        candidate.document_type,
        candidate.invoice_number,
        str(candidate.invoice_date),
        candidate.supplier,
        candidate.customer,
    ]
    add(
        "REQUIRED_FIELDS",
        all(value.strip() for value in required),
        "all required fields populated",
        "all populated" if all(value.strip() for value in required) else "missing field",
        "Required invoice fields must be populated.",
    )
    return ValidationResult(is_valid=all(check.passed for check in checks), checks=checks)


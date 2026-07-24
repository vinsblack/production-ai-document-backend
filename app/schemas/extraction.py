from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str = Field(min_length=1)
    quantity: Decimal
    unit_price: Decimal
    total: Decimal


class ExtractionCandidate(BaseModel):
    document_type: str
    invoice_number: str
    invoice_date: date
    supplier: str
    customer: str
    currency: str = Field(min_length=3, max_length=3)
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    line_items: list[LineItem] = Field(min_length=1)
    confidence: Decimal = Field(ge=0, le=1)


class ValidationCheck(BaseModel):
    code: str
    passed: bool
    expected: str | None = None
    actual: str | None = None
    message: str


class ValidationResult(BaseModel):
    is_valid: bool
    checks: list[ValidationCheck]

"""Remittance payment events associated with source ECR rows."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Remittance:
    """One identifiable payment event for one source ECR row.

    Partial payments are representable as events, but BR-08 assessment does
    not support them until an explicit allocation policy is supplied.
    """

    remittance_event_id: str
    source_record_id: str
    uan: str
    wage_month: date
    remittance_date: date
    amount_paid: Decimal

    def __post_init__(self) -> None:
        for field_name in (
            "remittance_event_id",
            "source_record_id",
            "uan",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be blank")

        if type(self.wage_month) is not date:
            raise TypeError("wage_month must be a datetime.date")
        if self.wage_month.day != 1:
            raise ValueError("wage_month must be the first day of its month")
        if type(self.remittance_date) is not date:
            raise TypeError("remittance_date must be a datetime.date")

        if not isinstance(self.amount_paid, Decimal):
            raise TypeError("amount_paid must be a Decimal")
        if not self.amount_paid.is_finite():
            raise ValueError("amount_paid must be finite")
        if self.amount_paid < Decimal("0"):
            raise ValueError("amount_paid cannot be negative")

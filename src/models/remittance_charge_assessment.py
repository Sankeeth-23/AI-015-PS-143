"""Auditable damages and Section 7Q assessment, separate from PF ledgers."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class RemittanceChargeAssessment:
    """Unrounded BR-08 calculation for one full-settlement payment event."""

    assessment_id: str
    source_record_id: str
    remittance_event_id: str
    uan: str
    wage_month: date
    statutory_due_date: date
    remittance_date: date
    original_amount_due: Decimal
    amount_settled: Decimal
    outstanding_principal: Decimal
    assessed_principal: Decimal
    delay_days: int
    section_7q_delay_days: int
    damages_rate: Decimal
    section_7q_rate: Decimal
    day_count_basis: int
    damages_amount: Decimal
    section_7q_interest_amount: Decimal
    calculation_basis: str

    def __post_init__(self) -> None:
        for field_name in (
            "assessment_id",
            "source_record_id",
            "remittance_event_id",
            "uan",
            "calculation_basis",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be blank")

        for field_name in (
            "wage_month",
            "statutory_due_date",
            "remittance_date",
        ):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")
        if self.wage_month.day != 1:
            raise ValueError("wage_month must be the first day of its month")
        if self.statutory_due_date != _due_date(self.wage_month):
            raise ValueError(
                "statutory_due_date must be the 15th of the following month"
            )

        for field_name in (
            "original_amount_due",
            "amount_settled",
            "outstanding_principal",
            "assessed_principal",
            "damages_rate",
            "section_7q_rate",
            "damages_amount",
            "section_7q_interest_amount",
        ):
            _validate_nonnegative_decimal(
                field_name, getattr(self, field_name)
            )

        for field_name in ("delay_days", "section_7q_delay_days", "day_count_basis"):
            value = getattr(self, field_name)
            if type(value) is not int:
                raise TypeError(f"{field_name} must be an integer")
            if value < 0:
                raise ValueError(f"{field_name} cannot be negative")
        if self.day_count_basis == 0:
            raise ValueError("day_count_basis must be greater than zero")

        if self.amount_settled > self.original_amount_due:
            raise ValueError("amount_settled cannot exceed original_amount_due")
        if (
            self.original_amount_due - self.amount_settled
            != self.outstanding_principal
        ):
            raise ValueError(
                "outstanding_principal must equal amount due minus amount settled"
            )
        if self.remittance_date <= self.statutory_due_date and (
            self.delay_days != 0
            or self.section_7q_delay_days != 0
            or self.damages_amount != Decimal("0")
            or self.section_7q_interest_amount != Decimal("0")
        ):
            raise ValueError("on-time remittances cannot have delay charges")
        if self.remittance_date > self.statutory_due_date and self.delay_days <= 0:
            raise ValueError("late remittances must have a positive delay_days")


def _validate_nonnegative_decimal(field_name: str, amount: Decimal) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if amount < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative")


def _due_date(wage_month: date) -> date:
    if wage_month.month == 12:
        return date(wage_month.year + 1, 1, 15)
    return date(wage_month.year, wage_month.month + 1, 15)

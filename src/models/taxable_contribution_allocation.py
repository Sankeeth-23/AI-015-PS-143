"""Audit record for how one employee contribution uses the annual threshold."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.models.ledger_transaction import TransactionType


@dataclass(frozen=True)
class TaxableContributionAllocation:
    """Split an employee EPF or VPF transaction into covered and excess parts."""

    transaction_id: str
    transaction_type: TransactionType
    posting_month: date
    source_wage_month: date
    contribution_amount: Decimal
    covered_amount: Decimal
    excess_amount: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.transaction_id, str) or not self.transaction_id.strip():
            raise ValueError("transaction_id must be nonblank")
        if self.transaction_type not in {
            TransactionType.EMPLOYEE_EPF_CREDIT,
            TransactionType.VPF_CREDIT,
        }:
            raise ValueError(
                "transaction_type must be an employee EPF or VPF credit"
            )
        for field_name in ("posting_month", "source_wage_month"):
            value = getattr(self, field_name)
            if type(value) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")
            if value.day != 1:
                raise ValueError(f"{field_name} must be the first day of its month")
        for field_name in ("contribution_amount", "covered_amount", "excess_amount"):
            amount = getattr(self, field_name)
            if not isinstance(amount, Decimal):
                raise TypeError(f"{field_name} must be a Decimal")
            if not amount.is_finite() or amount < Decimal("0"):
                raise ValueError(f"{field_name} must be finite and nonnegative")
        if self.covered_amount + self.excess_amount != self.contribution_amount:
            raise ValueError(
                "covered_amount and excess_amount must equal contribution_amount"
            )

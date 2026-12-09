"""Immutable withdrawal claim request and lifecycle metadata."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class WithdrawalCategory(str, Enum):
    """Supported BR-09 withdrawal claim categories."""

    ILLNESS = "ILLNESS"
    MARRIAGE = "MARRIAGE"
    EDUCATION = "EDUCATION"
    HOUSE_PURCHASE = "HOUSE_PURCHASE"
    PRE_RETIREMENT = "PRE_RETIREMENT"


class WithdrawalClaimStatus(str, Enum):
    """Lifecycle states relevant to claim audit and usage tracking."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    PAID = "PAID"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class WithdrawalClaim:
    """One identified request to withdraw from the EPF ledgers."""

    claim_id: str
    uan: str
    category: WithdrawalCategory
    claim_date: date
    effective_withdrawal_date: date
    requested_amount: Decimal
    status: WithdrawalClaimStatus
    source_reference: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("claim_id", "uan"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be blank")

        if not isinstance(self.category, WithdrawalCategory):
            raise TypeError("category must be a WithdrawalCategory")
        if not isinstance(self.status, WithdrawalClaimStatus):
            raise TypeError("status must be a WithdrawalClaimStatus")

        for field_name in ("claim_date", "effective_withdrawal_date"):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")

        if not isinstance(self.requested_amount, Decimal):
            raise TypeError("requested_amount must be a Decimal")
        if not self.requested_amount.is_finite():
            raise ValueError("requested_amount must be finite")
        if self.requested_amount <= Decimal("0"):
            raise ValueError("requested_amount must be greater than zero")

        if self.source_reference is not None:
            if not isinstance(self.source_reference, str):
                raise TypeError("source_reference must be a string or None")
            if not self.source_reference.strip():
                raise ValueError("source_reference cannot be blank")

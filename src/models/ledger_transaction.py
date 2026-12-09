"""Individual credit and debit transactions for the monthly ledgers."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class LedgerType(str, Enum):
    """The three independently maintained member ledger balances."""

    EMPLOYEE_EPF = "EMPLOYEE_EPF"
    EMPLOYER_EPF = "EMPLOYER_EPF"
    EPS = "EPS"


class TransactionType(str, Enum):
    """Supported credit, withdrawal, and interest transaction kinds."""

    EMPLOYEE_EPF_CREDIT = "EMPLOYEE_EPF_CREDIT"
    VPF_CREDIT = "VPF_CREDIT"
    EMPLOYER_EPF_CREDIT = "EMPLOYER_EPF_CREDIT"
    EPS_CREDIT = "EPS_CREDIT"
    WITHDRAWAL_DEBIT = "WITHDRAWAL_DEBIT"
    INTEREST_CREDIT = "INTEREST_CREDIT"


CONTRIBUTION_TYPES = {
    TransactionType.EMPLOYEE_EPF_CREDIT,
    TransactionType.VPF_CREDIT,
    TransactionType.EMPLOYER_EPF_CREDIT,
    TransactionType.EPS_CREDIT,
}

ALLOWED_TRANSACTION_TYPES = {
    LedgerType.EMPLOYEE_EPF: {
        TransactionType.EMPLOYEE_EPF_CREDIT,
        TransactionType.VPF_CREDIT,
        TransactionType.WITHDRAWAL_DEBIT,
        TransactionType.INTEREST_CREDIT,
    },
    LedgerType.EMPLOYER_EPF: {
        TransactionType.EMPLOYER_EPF_CREDIT,
        TransactionType.WITHDRAWAL_DEBIT,
        TransactionType.INTEREST_CREDIT,
    },
    LedgerType.EPS: {
        TransactionType.EPS_CREDIT,
        TransactionType.INTEREST_CREDIT,
    },
}


@dataclass(frozen=True)
class LedgerTransaction:
    """One identifiable transaction posted to exactly one ledger.

    Zero-value transactions are allowed consistently because the amount
    validation accepts all finite, nonnegative Decimal values.
    """

    transaction_id: str
    uan: str
    ledger_type: LedgerType
    transaction_type: TransactionType
    posting_date: date
    posting_month: date
    amount: Decimal
    source_wage_month: date | None = None
    claim_id: str | None = None

    def __post_init__(self) -> None:
        """Validate identifiers, dates, amount, and ledger/type compatibility."""
        for field_name in ("transaction_id", "uan"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be empty")

        if self.claim_id is not None:
            if not isinstance(self.claim_id, str):
                raise TypeError("claim_id must be a string or None")
            if not self.claim_id.strip():
                raise ValueError("claim_id cannot be empty")
            if self.transaction_type is not TransactionType.WITHDRAWAL_DEBIT:
                raise ValueError(
                    "claim_id is only valid for withdrawal debit transactions"
                )

        if not isinstance(self.ledger_type, LedgerType):
            raise TypeError("ledger_type must be a LedgerType")
        if not isinstance(self.transaction_type, TransactionType):
            raise TypeError("transaction_type must be a TransactionType")

        for field_name in ("posting_date", "posting_month"):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")

        if self.posting_month.day != 1:
            raise ValueError("posting_month must be the first day of its month")
        if (
            self.posting_date.year != self.posting_month.year
            or self.posting_date.month != self.posting_month.month
        ):
            raise ValueError("posting_month must contain posting_date")

        if self.source_wage_month is not None and type(self.source_wage_month) is not date:
            raise TypeError("source_wage_month must be a datetime.date or None")
        if (
            self.transaction_type in CONTRIBUTION_TYPES
            and self.source_wage_month is None
        ):
            raise ValueError("contribution transactions require source_wage_month")

        if self.transaction_type in CONTRIBUTION_TYPES:
            if self.source_wage_month.day != 1:
                raise ValueError(
                    "source_wage_month must be the first day of its month"
                )
            if self.source_wage_month.month == 12:
                expected_posting_month = date(
                    self.source_wage_month.year + 1, 1, 1
                )
            else:
                expected_posting_month = date(
                    self.source_wage_month.year,
                    self.source_wage_month.month + 1,
                    1,
                )
            if self.posting_month != expected_posting_month:
                raise ValueError(
                    "contribution posting_month must be the month after "
                    "source_wage_month"
                )

        if self.transaction_type is TransactionType.INTEREST_CREDIT:
            expected_interest_date = date(self.posting_date.year, 3, 31)
            expected_interest_month = date(self.posting_date.year, 3, 1)
            if (
                self.posting_date != expected_interest_date
                or self.posting_month != expected_interest_month
            ):
                raise ValueError(
                    "interest transactions must be posted on 31 March "
                    "with posting_month set to 1 March"
                )

        if not isinstance(self.amount, Decimal):
            raise TypeError("amount must be a Decimal")
        if not self.amount.is_finite():
            raise ValueError("amount must be finite")
        if self.amount < Decimal("0"):
            raise ValueError("amount cannot be negative")

        allowed_types = ALLOWED_TRANSACTION_TYPES[self.ledger_type]
        if self.transaction_type not in allowed_types:
            raise ValueError(
                f"{self.transaction_type.value} is not valid for "
                f"{self.ledger_type.value}"
            )

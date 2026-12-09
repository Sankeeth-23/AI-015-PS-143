"""Monthly snapshots for employee EPF, employer EPF, and EPS balances."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


def _validate_money(
    field_name: str, amount: Decimal, *, allow_negative: bool = False
) -> None:
    """Require a finite Decimal amount, optionally allowing negatives."""
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if not allow_negative and amount < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative")


@dataclass(frozen=True)
class MonthlyLedgerRecord(ABC):
    """Common balances and dates shared by each monthly ledger snapshot."""

    uan: str
    posting_month: date
    opening_balance: Decimal
    withdrawal_debit: Decimal
    interest_credit: Decimal
    closing_balance: Decimal

    def __post_init__(self) -> None:
        """Validate common identifiers, month convention, and balance fields."""
        if not isinstance(self.uan, str):
            raise TypeError("uan must be a string")
        if not self.uan.strip():
            raise ValueError("uan cannot be empty")
        if type(self.posting_month) is not date:
            raise TypeError("posting_month must be a datetime.date")
        if self.posting_month.day != 1:
            raise ValueError("posting_month must be the first day of its month")

        _validate_money(
            "opening_balance", self.opening_balance, allow_negative=True
        )
        for field_name in ("withdrawal_debit", "interest_credit"):
            _validate_money(field_name, getattr(self, field_name))
        _validate_money(
            "closing_balance", self.closing_balance, allow_negative=True
        )

    def _validate_closing_balance(self, contribution_credit: Decimal) -> None:
        """Check the balance equation without imposing an overdraw policy."""
        expected_closing_balance = (
            self.opening_balance
            + contribution_credit
            - self.withdrawal_debit
            + self.interest_credit
        )
        if self.closing_balance != expected_closing_balance:
            raise ValueError(
                "closing_balance must equal opening balance plus contribution "
                "credits minus withdrawal debit plus interest credit"
            )

    @property
    @abstractmethod
    def contribution_credit(self) -> Decimal:
        """Return the contribution credit represented by this snapshot."""
        raise NotImplementedError


@dataclass(frozen=True)
class EmployeeEPFMonthlyLedgerRecord(MonthlyLedgerRecord):
    """Snapshot of the combined employee EPF and VPF share."""

    employee_epf_credit: Decimal
    vpf_credit: Decimal

    def __post_init__(self) -> None:
        """Validate both employee credit components and the combined balance."""
        super().__post_init__()
        _validate_money("employee_epf_credit", self.employee_epf_credit)
        _validate_money("vpf_credit", self.vpf_credit)
        self._validate_closing_balance(
            self.employee_epf_credit + self.vpf_credit
        )

    @property
    def contribution_credit(self) -> Decimal:
        """Combine employee EPF and VPF credits once for balance arithmetic."""
        return self.employee_epf_credit + self.vpf_credit


@dataclass(frozen=True)
class EmployerEPFMonthlyLedgerRecord(MonthlyLedgerRecord):
    """Snapshot of the employer EPF share."""

    employer_epf_credit: Decimal

    def __post_init__(self) -> None:
        """Validate the employer credit and closing balance."""
        super().__post_init__()
        _validate_money("employer_epf_credit", self.employer_epf_credit)
        self._validate_closing_balance(self.contribution_credit)

    @property
    def contribution_credit(self) -> Decimal:
        """Return the employer EPF contribution credit."""
        return self.employer_epf_credit


@dataclass(frozen=True)
class EPSMonthlyLedgerRecord(MonthlyLedgerRecord):
    """Snapshot of the separate EPS share, which cannot be withdrawn."""

    eps_credit: Decimal

    def __post_init__(self) -> None:
        """Validate EPS credit, prohibit withdrawals, and check its balance."""
        super().__post_init__()
        _validate_money("eps_credit", self.eps_credit)
        if self.withdrawal_debit != Decimal("0"):
            raise ValueError("EPS withdrawal_debit must be zero")
        self._validate_closing_balance(self.contribution_credit)

    @property
    def contribution_credit(self) -> Decimal:
        """Return the EPS contribution credit."""
        return self.eps_credit

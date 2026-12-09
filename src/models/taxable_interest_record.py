"""Immutable result and audit details for BR-07 taxable-interest tracking."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from src.models.taxable_contribution_allocation import (
    TaxableContributionAllocation,
)


@dataclass(frozen=True)
class TaxableInterestRecord:
    """Tax classification tied to an existing BR-06 employee interest credit."""

    uan: str
    financial_year_start: int
    financial_year_end: int
    applicable: bool
    threshold: Decimal | None
    employer_contributions_exist: bool | None
    employee_contribution_total: Decimal
    covered_contribution_total: Decimal
    excess_contribution_total: Decimal
    excess_balance_sum: Decimal
    annual_interest_rate: Decimal | None
    br06_employee_balance_sum: Decimal | None
    br06_employee_interest: Decimal
    taxable_interest: Decimal
    non_taxable_interest: Decimal
    br06_interest_transaction_id: str | None
    monthly_excess_balances: tuple[tuple[date, Decimal], ...]
    allocations: tuple[TaxableContributionAllocation, ...]
    ending_excess_contribution_balance: Decimal
    already_processed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.uan, str):
            raise TypeError("uan must be a string")
        if not self.uan.strip():
            raise ValueError("uan cannot be blank")
        if type(self.financial_year_start) is not int:
            raise TypeError("financial_year_start must be an integer")
        if self.financial_year_end != self.financial_year_start + 1:
            raise ValueError("financial_year_end must follow financial_year_start")
        if type(self.applicable) is not bool:
            raise TypeError("applicable must be a boolean")
        if type(self.already_processed) is not bool:
            raise TypeError("already_processed must be a boolean")

        for field_name in (
            "employee_contribution_total",
            "covered_contribution_total",
            "excess_contribution_total",
            "excess_balance_sum",
            "br06_employee_interest",
            "taxable_interest",
            "non_taxable_interest",
            "ending_excess_contribution_balance",
        ):
            _validate_nonnegative_decimal(field_name, getattr(self, field_name))

        if self.taxable_interest + self.non_taxable_interest != self.br06_employee_interest:
            raise ValueError(
                "taxable and non-taxable interest must reconcile to BR-06 interest"
            )
        if self.covered_contribution_total + self.excess_contribution_total != self.employee_contribution_total:
            raise ValueError(
                "covered and excess contributions must reconcile to the employee total"
            )

        if self.applicable:
            if self.threshold is None or self.annual_interest_rate is None:
                raise ValueError(
                    "applicable records require a threshold and annual rate"
                )
            _validate_nonnegative_decimal("threshold", self.threshold)
            _validate_nonnegative_decimal(
                "annual_interest_rate", self.annual_interest_rate
            )
            if self.br06_employee_balance_sum is None:
                raise ValueError(
                    "applicable records require the BR-06 balance sum"
                )
            _validate_nonnegative_decimal(
                "br06_employee_balance_sum", self.br06_employee_balance_sum
            )
            if not self.br06_interest_transaction_id:
                raise ValueError(
                    "applicable records require a BR-06 transaction reference"
                )
        elif (
            self.threshold is not None
            or self.annual_interest_rate is not None
            or self.br06_employee_balance_sum is not None
            or self.br06_interest_transaction_id is not None
            or self.allocations
        ):
            raise ValueError(
                "not-applicable records cannot contain tax calculation details"
            )

        for month, balance in self.monthly_excess_balances:
            if type(month) is not date or month.day != 1:
                raise ValueError(
                    "monthly excess balance dates must be first-of-month dates"
                )
            _validate_nonnegative_decimal("monthly excess balance", balance)


def _validate_nonnegative_decimal(field_name: str, amount: Decimal) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if amount < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative")

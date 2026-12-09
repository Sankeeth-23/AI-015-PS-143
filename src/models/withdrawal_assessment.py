"""Immutable eligibility, calculation, and allocation audit for a claim."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from src.models.withdrawal_claim import WithdrawalCategory


class WithdrawalAssessmentOutcome(str, Enum):
    """Assessment result states; only approved results carry debit amounts."""

    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True)
class WithdrawalAssessment:
    """Auditable facts and monetary outcome for one withdrawal claim."""

    claim_id: str
    uan: str
    category: WithdrawalCategory
    outcome: WithdrawalAssessmentOutcome
    reason: str | None
    calculation_basis: str
    rule_references: tuple[str, ...]
    claim_date: date
    effective_withdrawal_date: date
    posting_month: date
    membership_start_date: date | None
    membership_duration_days: int | None
    date_of_birth: date | None
    age_as_of_date: date | None
    age_years: int | None
    historical_claim_counts: tuple[tuple[WithdrawalCategory, int], ...]
    employee_epf_balance: Decimal
    employer_epf_balance: Decimal
    total_drawable_balance: Decimal
    category_ceiling: Decimal | None
    ceiling_components: tuple[tuple[str, Decimal], ...]
    requested_amount: Decimal
    available_balance: Decimal
    approved_amount: Decimal | None
    employee_debit: Decimal
    employer_debit: Decimal
    source_transaction_ids: tuple[str, ...]
    audit_references: tuple[str, ...]

    def __post_init__(self) -> None:
        for field_name in ("claim_id", "uan", "calculation_basis"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be blank")

        if not isinstance(self.category, WithdrawalCategory):
            raise TypeError("category must be a WithdrawalCategory")
        if not isinstance(self.outcome, WithdrawalAssessmentOutcome):
            raise TypeError(
                "outcome must be a WithdrawalAssessmentOutcome"
            )

        for field_name in (
            "claim_date",
            "effective_withdrawal_date",
            "posting_month",
        ):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")
        if self.posting_month.day != 1:
            raise ValueError("posting_month must be the first day of its month")
        if (
            self.posting_month.year != self.effective_withdrawal_date.year
            or self.posting_month.month != self.effective_withdrawal_date.month
        ):
            raise ValueError(
                "posting_month must contain effective_withdrawal_date"
            )

        for field_name in ("membership_start_date", "date_of_birth", "age_as_of_date"):
            value = getattr(self, field_name)
            if value is not None and type(value) is not date:
                raise TypeError(f"{field_name} must be a datetime.date or None")
        if self.membership_start_date is not None and (
            self.membership_start_date > self.claim_date
        ):
            raise ValueError("membership_start_date cannot follow claim_date")
        if self.age_as_of_date is not None and self.age_as_of_date != self.claim_date:
            raise ValueError("age_as_of_date must equal claim_date")

        self._validate_optional_count(
            "membership_duration_days", self.membership_duration_days
        )
        self._validate_optional_count("age_years", self.age_years)
        if self.membership_duration_days is not None and (
            self.membership_start_date is None
        ):
            raise ValueError(
                "membership_start_date is required when membership duration is recorded"
            )
        if self.age_years is not None and (
            self.date_of_birth is None or self.age_as_of_date is None
        ):
            raise ValueError(
                "date_of_birth and age_as_of_date are required when age is recorded"
            )

        self._validate_string_tuple("rule_references", self.rule_references)
        self._validate_string_tuple(
            "source_transaction_ids", self.source_transaction_ids
        )
        self._validate_string_tuple("audit_references", self.audit_references)

        if self.reason is not None:
            if not isinstance(self.reason, str):
                raise TypeError("reason must be a string or None")
            if not self.reason.strip():
                raise ValueError("reason cannot be blank")
        if (
            self.outcome
            in {
                WithdrawalAssessmentOutcome.REJECTED,
                WithdrawalAssessmentOutcome.INCOMPLETE,
            }
            and self.reason is None
        ):
            raise ValueError("rejected and incomplete assessments require a reason")

        self._validate_claim_counts()
        self._validate_ceiling_components()

        for field_name in (
            "employee_epf_balance",
            "employer_epf_balance",
            "total_drawable_balance",
            "requested_amount",
            "available_balance",
            "employee_debit",
            "employer_debit",
        ):
            self._validate_money(field_name, getattr(self, field_name))
        if self.category_ceiling is not None:
            self._validate_money("category_ceiling", self.category_ceiling)
        if self.approved_amount is not None:
            self._validate_money(
                "approved_amount", self.approved_amount, positive=True
            )

        if (
            self.employee_epf_balance + self.employer_epf_balance
            != self.total_drawable_balance
        ):
            raise ValueError(
                "total_drawable_balance must equal employee plus employer EPF balances"
            )
        if self.available_balance > self.total_drawable_balance:
            raise ValueError(
                "available_balance cannot exceed total_drawable_balance"
            )

        if self.outcome is WithdrawalAssessmentOutcome.APPROVED:
            self._validate_approved_amounts()
        elif (
            self.approved_amount is not None
            or self.employee_debit != Decimal("0")
            or self.employer_debit != Decimal("0")
        ):
            raise ValueError(
                "rejected or incomplete assessments cannot contain approved debits"
            )

    @staticmethod
    def _validate_optional_count(field_name: str, value: int | None) -> None:
        if value is not None and type(value) is not int:
            raise TypeError(f"{field_name} must be an integer or None")
        if value is not None and value < 0:
            raise ValueError(f"{field_name} cannot be negative")

    @staticmethod
    def _validate_string_tuple(field_name: str, values: tuple[str, ...]) -> None:
        if not isinstance(values, tuple):
            raise TypeError(f"{field_name} must be a tuple")
        for value in values:
            if not isinstance(value, str):
                raise TypeError(f"{field_name} entries must be strings")
            if not value.strip():
                raise ValueError(f"{field_name} entries cannot be blank")

    def _validate_claim_counts(self) -> None:
        if not isinstance(self.historical_claim_counts, tuple):
            raise TypeError("historical_claim_counts must be a tuple")
        seen_categories: set[WithdrawalCategory] = set()
        for category, count in self.historical_claim_counts:
            if not isinstance(category, WithdrawalCategory):
                raise TypeError(
                    "historical claim count categories must be WithdrawalCategory values"
                )
            if category in seen_categories:
                raise ValueError(
                    "historical_claim_counts cannot repeat a category"
                )
            seen_categories.add(category)
            if type(count) is not int:
                raise TypeError("historical claim counts must be integers")
            if count < 0:
                raise ValueError("historical claim counts cannot be negative")

    def _validate_ceiling_components(self) -> None:
        if not isinstance(self.ceiling_components, tuple):
            raise TypeError("ceiling_components must be a tuple")
        for name, amount in self.ceiling_components:
            if not isinstance(name, str):
                raise TypeError("ceiling component names must be strings")
            if not name.strip():
                raise ValueError("ceiling component names cannot be blank")
            self._validate_money(f"ceiling component {name}", amount)

    def _validate_approved_amounts(self) -> None:
        if self.approved_amount is None:
            raise ValueError("approved assessments require approved_amount")
        if self.category_ceiling is None:
            raise ValueError("approved assessments require category_ceiling")
        if self.approved_amount != self.requested_amount:
            raise ValueError(
                "approved_amount must equal requested_amount; requests are not reduced"
            )
        if self.approved_amount > self.category_ceiling:
            raise ValueError("approved_amount cannot exceed category_ceiling")
        if self.approved_amount > self.available_balance:
            raise ValueError("approved_amount cannot exceed available_balance")
        expected_employee_debit = min(
            self.approved_amount, self.employee_epf_balance
        )
        expected_employer_debit = self.approved_amount - expected_employee_debit
        if (
            self.employee_debit != expected_employee_debit
            or self.employer_debit != expected_employer_debit
        ):
            raise ValueError(
                "approved debits must allocate employee EPF first, then employer EPF"
            )
        if self.employee_debit + self.employer_debit != self.approved_amount:
            raise ValueError(
                "employee and employer debits must equal approved_amount"
            )
        if self.employer_debit > self.employer_epf_balance:
            raise ValueError("employer_debit cannot exceed employer EPF balance")

    @staticmethod
    def _validate_money(
        field_name: str, amount: Decimal, *, positive: bool = False
    ) -> None:
        if not isinstance(amount, Decimal):
            raise TypeError(f"{field_name} must be a Decimal")
        if not amount.is_finite():
            raise ValueError(f"{field_name} must be finite")
        if amount < Decimal("0") or (positive and amount == Decimal("0")):
            qualifier = "greater than zero" if positive else "nonnegative"
            raise ValueError(f"{field_name} must be {qualifier}")

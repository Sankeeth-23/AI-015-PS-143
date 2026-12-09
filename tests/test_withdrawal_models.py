from dataclasses import FrozenInstanceError, fields
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.models.withdrawal_assessment import (
    WithdrawalAssessment,
    WithdrawalAssessmentOutcome,
)
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)


def make_claim(**overrides) -> WithdrawalClaim:
    values = {
        "claim_id": "CLAIM-001",
        "uan": "001234567890",
        "category": WithdrawalCategory.ILLNESS,
        "claim_date": date(2025, 6, 10),
        "effective_withdrawal_date": date(2025, 6, 12),
        "requested_amount": Decimal("100.00"),
        "status": WithdrawalClaimStatus.PENDING,
        "source_reference": "FORM-001",
    }
    values.update(overrides)
    return WithdrawalClaim(**values)


def make_assessment(**overrides) -> WithdrawalAssessment:
    values = {
        "claim_id": "CLAIM-001",
        "uan": "001234567890",
        "category": WithdrawalCategory.ILLNESS,
        "outcome": WithdrawalAssessmentOutcome.APPROVED,
        "reason": None,
        "calculation_basis": "Recorded basis; no eligibility calculation performed.",
        "rule_references": ("BR-09", "BR-12"),
        "claim_date": date(2025, 6, 10),
        "effective_withdrawal_date": date(2025, 6, 12),
        "posting_month": date(2025, 6, 1),
        "membership_start_date": date(2020, 6, 10),
        "membership_duration_days": 1830,
        "date_of_birth": date(1990, 1, 1),
        "age_as_of_date": date(2025, 6, 10),
        "age_years": 35,
        "historical_claim_counts": (
            (WithdrawalCategory.ILLNESS, 1),
            (WithdrawalCategory.MARRIAGE, 0),
        ),
        "employee_epf_balance": Decimal("1000.000"),
        "employer_epf_balance": Decimal("500.000"),
        "total_drawable_balance": Decimal("1500.000"),
        "category_ceiling": Decimal("800.000"),
        "ceiling_components": (
            ("employee_share", Decimal("700.000")),
            ("attributable_interest", Decimal("100.000")),
        ),
        "requested_amount": Decimal("600.125"),
        "available_balance": Decimal("1200.000"),
        "approved_amount": Decimal("600.125"),
        "employee_debit": Decimal("600.125"),
        "employer_debit": Decimal("0"),
        "source_transaction_ids": ("TX-EMP-1",),
        "audit_references": ("AUDIT-1",),
    }
    values.update(overrides)
    return WithdrawalAssessment(**values)


def test_withdrawal_claim_accepts_valid_claim_and_is_immutable() -> None:
    claim = make_claim()

    assert claim.claim_id == "CLAIM-001"
    assert claim.category is WithdrawalCategory.ILLNESS
    assert claim.status is WithdrawalClaimStatus.PENDING
    assert claim.requested_amount == Decimal("100.00")
    with pytest.raises(FrozenInstanceError):
        claim.claim_id = "CHANGED"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("claim_id", " ", ValueError),
        ("uan", "", ValueError),
        ("claim_date", "2025-06-10", TypeError),
        ("claim_date", datetime(2025, 6, 10), TypeError),
        ("effective_withdrawal_date", None, TypeError),
        ("category", "ILLNESS", TypeError),
        ("status", "PENDING", TypeError),
        ("requested_amount", Decimal("0"), ValueError),
        ("requested_amount", Decimal("-1"), ValueError),
        ("requested_amount", 100.0, TypeError),
        ("requested_amount", Decimal("NaN"), ValueError),
        ("requested_amount", Decimal("Infinity"), ValueError),
        ("source_reference", " ", ValueError),
    ],
)
def test_withdrawal_claim_rejects_invalid_values(
    field: str, value: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        make_claim(**{field: value})


def test_withdrawal_claim_accepts_all_categories_and_lifecycle_statuses() -> None:
    for category in WithdrawalCategory:
        assert make_claim(category=category).category is category
    for status in WithdrawalClaimStatus:
        assert make_claim(status=status).status is status


def test_approved_assessment_accepts_auditable_balances_and_allocation() -> None:
    assessment = make_assessment(
        requested_amount=Decimal("1200"),
        category_ceiling=Decimal("1200"),
        approved_amount=Decimal("1200"),
        employee_debit=Decimal("1000"),
        employer_debit=Decimal("200"),
    )

    assert assessment.total_drawable_balance == Decimal("1500.000")
    assert assessment.employee_debit + assessment.employer_debit == Decimal(
        "1200"
    )
    assert assessment.posting_month == date(2025, 6, 1)


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (WithdrawalAssessmentOutcome.REJECTED, "exceeds permitted limit"),
        (WithdrawalAssessmentOutcome.INCOMPLETE, "history is incomplete"),
    ],
)
def test_rejected_or_incomplete_assessment_has_reason_and_no_approved_debits(
    outcome: WithdrawalAssessmentOutcome, reason: str
) -> None:
    assessment = make_assessment(
        outcome=outcome,
        reason=reason,
        approved_amount=None,
        employee_debit=Decimal("0"),
        employer_debit=Decimal("0"),
    )

    assert assessment.outcome is outcome
    assert assessment.approved_amount is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"approved_amount": None},
        {"requested_amount": Decimal("700"), "approved_amount": Decimal("600")},
        {"category_ceiling": Decimal("500")},
        {"available_balance": Decimal("500")},
        {"employee_debit": Decimal("500"), "employer_debit": Decimal("100.125")},
        {
            "employee_epf_balance": Decimal("100"),
            "employer_epf_balance": Decimal("500"),
            "total_drawable_balance": Decimal("600"),
            "requested_amount": Decimal("150"),
            "approved_amount": Decimal("150"),
            "employee_debit": Decimal("100"),
            "employer_debit": Decimal("50"),
        },
    ],
)
def test_approved_assessment_rejects_inconsistent_debits_or_limits(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        make_assessment(**overrides)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("claim_id", "", ValueError),
        ("uan", 123, TypeError),
        ("category", "ILLNESS", TypeError),
        ("outcome", "APPROVED", TypeError),
        ("claim_date", datetime(2025, 6, 10), TypeError),
        ("posting_month", date(2025, 6, 2), ValueError),
        ("reason", " ", ValueError),
        ("employee_epf_balance", Decimal("-1"), ValueError),
        ("employer_epf_balance", Decimal("NaN"), ValueError),
        ("available_balance", 1.0, TypeError),
        ("approved_amount", Decimal("Infinity"), ValueError),
    ],
)
def test_assessment_rejects_invalid_ids_dates_enums_and_money(
    field: str, value: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        make_assessment(**{field: value})


def test_rejected_and_incomplete_assessments_cannot_contain_debits() -> None:
    with pytest.raises(ValueError, match="cannot contain approved debits"):
        make_assessment(
            outcome=WithdrawalAssessmentOutcome.REJECTED,
            reason="Rejected",
            approved_amount=None,
            employee_debit=Decimal("1"),
        )
    with pytest.raises(ValueError, match="require a reason"):
        make_assessment(
            outcome=WithdrawalAssessmentOutcome.INCOMPLETE,
            approved_amount=None,
        )


def test_assessment_does_not_expose_eps_as_drawable_or_debit_allocation() -> None:
    assessment_fields = {field.name for field in fields(WithdrawalAssessment)}
    assert "eps_balance" not in assessment_fields
    assert "eps_debit" not in assessment_fields
    assessment = make_assessment()
    assert assessment.total_drawable_balance == (
        assessment.employee_epf_balance + assessment.employer_epf_balance
    )


def test_assessment_preserves_decimal_precision() -> None:
    precise = Decimal("123.456789012345678901")
    assessment = make_assessment(
        employee_epf_balance=Decimal("500.000000000000000000"),
        employer_epf_balance=Decimal("100.000000000000000000"),
        total_drawable_balance=Decimal("600.000000000000000000"),
        category_ceiling=Decimal("200.000000000000000000"),
        requested_amount=precise,
        available_balance=Decimal("600.000000000000000000"),
        approved_amount=precise,
        employee_debit=precise,
        employer_debit=Decimal("0"),
    )

    assert assessment.requested_amount is precise
    assert assessment.approved_amount is precise
    assert assessment.employee_debit == precise

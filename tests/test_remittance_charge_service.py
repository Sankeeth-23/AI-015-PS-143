from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src.models.remittance import Remittance
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
    PartialRemittanceUnsupportedError,
    RemittanceAssessmentConflictError,
    RemittanceCalculationConfigurationError,
    RemittanceChargeService,
    RemittanceEventConflictError,
    applicable_damages_rate,
    statutory_due_date,
)


def make_remittance(
    *,
    event_id: str = "PAYMENT-1",
    source_id: str = "ECR-ROW-1",
    wage_month: date = date(2025, 1, 1),
    remittance_date: date = date(2025, 2, 15),
    amount: Decimal = Decimal("1000"),
) -> Remittance:
    return Remittance(
        remittance_event_id=event_id,
        source_record_id=source_id,
        uan="001234567890",
        wage_month=wage_month,
        remittance_date=remittance_date,
        amount_paid=amount,
    )


def assess(
    service: RemittanceChargeService,
    remittance: Remittance,
    amount_due: Decimal = Decimal("1000"),
    *,
    day_count_basis: int = 365,
    section_7q_delay_days: int | None = None,
):
    return service.assess_remittance(
        remittance,
        amount_due,
        day_count_basis=day_count_basis,
        section_7q_delay_days=section_7q_delay_days,
    )


def test_due_date_for_february_wage_month_in_leap_and_non_leap_years() -> None:
    assert statutory_due_date(date(2024, 2, 1)) == date(2024, 3, 15)
    assert statutory_due_date(date(2025, 2, 1)) == date(2025, 3, 15)


def test_december_wage_month_due_date_rolls_into_january() -> None:
    assert statutory_due_date(date(2025, 12, 1)) == date(2026, 1, 15)


def test_payment_on_due_date_has_no_charges() -> None:
    result = assess(
        RemittanceChargeService(),
        make_remittance(remittance_date=date(2025, 2, 15)),
    )

    assert result.assessment.delay_days == 0
    assert result.assessment.damages_rate == Decimal("0")
    assert result.assessment.damages_amount == Decimal("0")
    assert result.assessment.section_7q_interest_amount == Decimal("0")
    assert result.assessment.outstanding_principal == Decimal("0")


def test_payment_on_sixteenth_is_late_by_one_elapsed_day() -> None:
    result = assess(
        RemittanceChargeService(),
        make_remittance(remittance_date=date(2025, 2, 16)),
        section_7q_delay_days=1,
    )

    assert result.assessment.delay_days == 1
    assert result.assessment.damages_rate == Decimal("5")
    assert result.assessment.damages_amount == (
        Decimal("1000") * Decimal("5") / Decimal("100") / Decimal("365")
    )
    assert result.assessment.section_7q_rate == Decimal("12")
    assert result.assessment.section_7q_interest_amount == (
        Decimal("1000") * Decimal("12") / Decimal("100") / Decimal("365")
    )


@pytest.mark.parametrize(
    ("remittance_date", "expected_rate"),
    [
        (date(2025, 4, 15), Decimal("5")),  # exactly 2 calendar months
        (date(2025, 4, 16), Decimal("10")),  # one day beyond 2 months
        (date(2025, 6, 15), Decimal("10")),  # exactly 4 calendar months
        (date(2025, 6, 16), Decimal("15")),  # one day beyond 4 months
        (date(2025, 8, 15), Decimal("15")),  # exactly 6 calendar months
        (date(2025, 8, 16), Decimal("25")),  # one day beyond 6 months
    ],
)
def test_calendar_month_damages_rate_boundaries(
    remittance_date: date, expected_rate: Decimal
) -> None:
    assert applicable_damages_rate(
        date(2025, 2, 15), remittance_date
    ) == expected_rate


def test_section_7q_delay_must_be_explicit_for_late_payment() -> None:
    with pytest.raises(
        RemittanceCalculationConfigurationError,
        match="section_7q_delay_days must be supplied",
    ):
        assess(
            RemittanceChargeService(),
            make_remittance(remittance_date=date(2025, 2, 16)),
        )


def test_section_7q_uses_explicit_delay_days_and_same_day_count_basis() -> None:
    due = date(2025, 2, 15)
    paid = date(2025, 2, 20)
    result = assess(
        RemittanceChargeService(),
        make_remittance(remittance_date=paid),
        day_count_basis=366,
        section_7q_delay_days=3,
    )

    assert result.assessment.delay_days == 5
    assert result.assessment.section_7q_delay_days == 3
    assert result.assessment.day_count_basis == 366
    assert result.assessment.section_7q_interest_amount == (
        Decimal("1000") * Decimal("12") / Decimal("100") * Decimal("3")
        / Decimal("366")
    )
    assert due == result.assessment.statutory_due_date


def test_zero_contribution_creates_zero_charge_assessment() -> None:
    result = assess(
        RemittanceChargeService(),
        make_remittance(
            remittance_date=date(2025, 3, 1),
            amount=Decimal("0"),
        ),
        amount_due=Decimal("0"),
        section_7q_delay_days=14,
    )

    assert result.assessment.damages_amount == Decimal("0")
    assert result.assessment.section_7q_interest_amount == Decimal("0")
    assert result.assessment.assessed_principal == Decimal("0")


@pytest.mark.parametrize(
    ("amount", "error"),
    [
        (Decimal("-1"), ValueError),
        (1000.0, TypeError),
        (Decimal("NaN"), ValueError),
        (Decimal("Infinity"), ValueError),
        (Decimal("-Infinity"), ValueError),
    ],
)
def test_remittance_rejects_invalid_payment_amount(
    amount: Decimal | float, error: type[Exception]
) -> None:
    with pytest.raises(error):
        make_remittance(amount=amount)  # type: ignore[arg-type]


def test_service_rejects_invalid_amount_due() -> None:
    remittance = make_remittance()
    service = RemittanceChargeService()

    with pytest.raises(TypeError, match="amount_due must be a Decimal"):
        assess(service, remittance, 1000.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="amount_due cannot be negative"):
        assess(service, remittance, Decimal("-1"))
    with pytest.raises(ValueError, match="amount_due must be finite"):
        assess(service, remittance, Decimal("Infinity"))


def test_partial_payment_is_explicitly_unsupported_without_allocation() -> None:
    repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(repository)
    previous_state = repository.state

    with pytest.raises(PartialRemittanceUnsupportedError, match="partial remittance"):
        assess(
            service,
            make_remittance(
                remittance_date=date(2025, 2, 20),
                amount=Decimal("400"),
            ),
            amount_due=Decimal("1000"),
            section_7q_delay_days=5,
        )

    assert repository.state is previous_state
    assert repository.state.remittances == {}
    assert repository.state.assessments == {}


def test_overpayment_is_rejected_for_single_row_assessment() -> None:
    with pytest.raises(ValueError, match="cannot exceed amount_due"):
        assess(
            RemittanceChargeService(),
            make_remittance(amount=Decimal("1100")),
            amount_due=Decimal("1000"),
        )


def test_duplicate_identical_event_is_idempotent() -> None:
    repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(repository)
    payment = make_remittance(remittance_date=date(2025, 2, 16))
    first = assess(service, payment, section_7q_delay_days=1)
    committed_state = repository.state

    retry = assess(service, payment, section_7q_delay_days=1)

    assert first.already_assessed is False
    assert retry.already_assessed is True
    assert retry.assessment == first.assessment
    assert repository.state is committed_state
    assert len(repository.state.assessments) == 1


def test_conflicting_reuse_of_event_id_is_rejected() -> None:
    repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(repository)
    payment = make_remittance(remittance_date=date(2025, 2, 16))
    assess(service, payment, section_7q_delay_days=1)
    committed_state = repository.state

    conflicting_payment = replace(payment, amount_paid=Decimal("999"))
    with pytest.raises(RemittanceEventConflictError, match="different data"):
        assess(service, conflicting_payment, section_7q_delay_days=1)

    assert repository.state is committed_state


def test_conflicting_calculation_for_same_event_is_rejected() -> None:
    service = RemittanceChargeService()
    payment = make_remittance(remittance_date=date(2025, 2, 16))
    assess(service, payment, section_7q_delay_days=1, day_count_basis=365)

    with pytest.raises(RemittanceAssessmentConflictError, match="conflicts"):
        assess(service, payment, section_7q_delay_days=1, day_count_basis=366)


def test_multiple_source_rows_for_same_uan_and_wage_month_are_separate() -> None:
    repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(repository)
    first = make_remittance(
        event_id="PAYMENT-A",
        source_id="ECR-ROW-A",
        remittance_date=date(2025, 2, 16),
    )
    second = make_remittance(
        event_id="PAYMENT-B",
        source_id="ECR-ROW-B",
        remittance_date=date(2025, 2, 17),
    )

    first_result = assess(service, first, section_7q_delay_days=1)
    second_result = assess(service, second, section_7q_delay_days=2)

    assert first_result.assessment.source_record_id == "ECR-ROW-A"
    assert second_result.assessment.source_record_id == "ECR-ROW-B"
    assert len(repository.state.assessments) == 2


def test_multiple_events_for_same_source_row_are_rejected_without_policy() -> None:
    repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(repository)
    first = make_remittance(
        event_id="PAYMENT-A",
        source_id="SAME-ECR-ROW",
        remittance_date=date(2025, 2, 16),
    )
    second = make_remittance(
        event_id="PAYMENT-B",
        source_id="SAME-ECR-ROW",
        remittance_date=date(2025, 2, 20),
    )
    assess(service, first, section_7q_delay_days=1)
    previous_state = repository.state

    with pytest.raises(PartialRemittanceUnsupportedError, match="multiple"):
        assess(service, second, section_7q_delay_days=5)

    assert repository.state is previous_state


def test_assessments_remain_separate_from_pf_ledger_state() -> None:
    ledger_repository = InMemoryLedgerRepository()
    ledger_state_before = ledger_repository.state
    charge_repository = InMemoryRemittanceChargeRepository()
    service = RemittanceChargeService(charge_repository)

    assess(
        service,
        make_remittance(remittance_date=date(2025, 2, 16)),
        section_7q_delay_days=1,
    )

    assert ledger_repository.state is ledger_state_before
    assert ledger_repository.state.transactions == {}
    assert ledger_repository.state.employee_snapshots == {}
    assert ledger_repository.state.employer_snapshots == {}
    assert ledger_repository.state.eps_snapshots == {}
    assert len(charge_repository.state.assessments) == 1


@pytest.mark.parametrize(
    "event_id,source_id,uan",
    [
        (" ", "ECR-1", "UAN-1"),
        ("PAY-1", " ", "UAN-1"),
        ("PAY-1", "ECR-1", " "),
    ],
)
def test_remittance_rejects_blank_identifiers(
    event_id: str, source_id: str, uan: str
) -> None:
    with pytest.raises(ValueError):
        Remittance(
            remittance_event_id=event_id,
            source_record_id=source_id,
            uan=uan,
            wage_month=date(2025, 1, 1),
            remittance_date=date(2025, 2, 15),
            amount_paid=Decimal("1"),
        )


def test_remittance_rejects_invalid_dates() -> None:
    with pytest.raises(ValueError, match="wage_month must be the first day"):
        make_remittance(wage_month=date(2025, 1, 2))
    with pytest.raises(TypeError, match="remittance_date must be a datetime.date"):
        Remittance(
            remittance_event_id="PAY",
            source_record_id="ECR",
            uan="UAN",
            wage_month=date(2025, 1, 1),
            remittance_date="2025-02-15",  # type: ignore[arg-type]
            amount_paid=Decimal("1"),
        )

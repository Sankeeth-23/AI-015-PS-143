from datetime import date
from decimal import Decimal

import pytest

from src.models.remittance import Remittance
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
    RemittanceEventConflictError,
)
from src.services.remittance_charge_workflow import (
    RemittanceAssessmentRequest,
    RemittanceChargeWorkflow,
    RemittanceChargeWorkflowError,
)


DAY_COUNT_BASIS = 365


def _remittance(
    event_id: str,
    source_id: str,
    *,
    remittance_date: date,
    amount: Decimal = Decimal("1000"),
    wage_month: date = date(2025, 1, 1),
) -> Remittance:
    return Remittance(
        remittance_event_id=event_id,
        source_record_id=source_id,
        uan="UAN-1",
        wage_month=wage_month,
        remittance_date=remittance_date,
        amount_paid=amount,
    )


def _request(
    event_id: str = "PAY-1",
    source_id: str = "ECR-1",
    *,
    remittance_date: date = date(2025, 2, 15),
    amount: Decimal = Decimal("1000"),
    amount_due: Decimal = Decimal("1000"),
    section_7q_delay_days: int | None = None,
) -> RemittanceAssessmentRequest:
    return RemittanceAssessmentRequest(
        remittance=_remittance(
            event_id,
            source_id,
            remittance_date=remittance_date,
            amount=amount,
        ),
        amount_due=amount_due,
        section_7q_delay_days=section_7q_delay_days,
    )


def test_on_time_payment_has_no_charges() -> None:
    repository = InMemoryRemittanceChargeRepository()

    result = RemittanceChargeWorkflow(repository).process(
        [_request()], day_count_basis=DAY_COUNT_BASIS
    )

    assessment = result.assessments[0].assessment
    assert assessment.delay_days == 0
    assert assessment.damages_amount == Decimal("0")
    assert assessment.section_7q_interest_amount == Decimal("0")
    assert assessment.amount_settled == Decimal("1000")


@pytest.mark.parametrize(
    ("paid_date", "section_days", "expected_rate"),
    [
        (date(2025, 4, 15), 59, Decimal("5")),
        (date(2025, 4, 16), 60, Decimal("10")),
        (date(2025, 6, 15), 120, Decimal("10")),
        (date(2025, 6, 16), 121, Decimal("15")),
        (date(2025, 8, 15), 181, Decimal("15")),
        (date(2025, 8, 16), 182, Decimal("25")),
    ],
)
def test_late_payment_boundaries_reuse_assessor_bands(
    paid_date: date,
    section_days: int,
    expected_rate: Decimal,
) -> None:
    result = RemittanceChargeWorkflow(
        InMemoryRemittanceChargeRepository()
    ).process(
        [
            _request(
                remittance_date=paid_date,
                section_7q_delay_days=section_days,
            )
        ],
        day_count_basis=DAY_COUNT_BASIS,
    )

    assert result.assessments[0].assessment.damages_rate == expected_rate


def test_multiple_events_are_assessed_and_kept_separate_from_pf_ledgers() -> None:
    charge_repository = InMemoryRemittanceChargeRepository()
    ledger_repository = InMemoryLedgerRepository()
    ledger_state = ledger_repository.state

    result = RemittanceChargeWorkflow(charge_repository).process(
        [
            _request("PAY-1", "ECR-1"),
            _request(
                "PAY-2",
                "ECR-2",
                remittance_date=date(2025, 2, 16),
                section_7q_delay_days=1,
            ),
        ],
        day_count_basis=DAY_COUNT_BASIS,
    )

    assert len(result.assessments) == 2
    assert len(charge_repository.state.assessments) == 2
    assert ledger_repository.state is ledger_state
    assert ledger_repository.state.transactions == {}


def test_identical_batch_retry_does_not_replace_state() -> None:
    repository = InMemoryRemittanceChargeRepository()
    workflow = RemittanceChargeWorkflow(repository)
    requests = [
        _request(
            remittance_date=date(2025, 2, 16),
            section_7q_delay_days=1,
        )
    ]
    first = workflow.process(requests, day_count_basis=DAY_COUNT_BASIS)
    state_after_first = repository.state

    retry = workflow.process(requests, day_count_basis=DAY_COUNT_BASIS)

    assert first.assessments[0].already_assessed is False
    assert retry.assessments[0].already_assessed is True
    assert repository.state is state_after_first


def test_conflicting_event_id_is_rejected_without_state_change() -> None:
    repository = InMemoryRemittanceChargeRepository()
    workflow = RemittanceChargeWorkflow(repository)
    workflow.process(
        [_request(remittance_date=date(2025, 2, 16), section_7q_delay_days=1)],
        day_count_basis=DAY_COUNT_BASIS,
    )
    previous_state = repository.state

    with pytest.raises(RemittanceChargeWorkflowError) as error:
        workflow.process(
            [
                _request(
                    remittance_date=date(2025, 2, 16),
                    amount=Decimal("999"),
                    amount_due=Decimal("999"),
                    section_7q_delay_days=1,
                )
            ],
            day_count_basis=DAY_COUNT_BASIS,
        )

    assert error.value.event_id == "PAY-1"
    assert isinstance(error.value.__cause__, RemittanceEventConflictError)
    assert repository.state is previous_state


@pytest.mark.parametrize(
    ("assessment_request", "basis", "message"),
    [
        (
            _request(
                remittance_date=date(2025, 2, 16),
                section_7q_delay_days=None,
            ),
            DAY_COUNT_BASIS,
            "section_7q_delay_days must be supplied",
        ),
        (
            _request(amount_due=None),  # type: ignore[arg-type]
            DAY_COUNT_BASIS,
            "amount_due must be a Decimal",
        ),
        (_request(), None, "day_count_basis must be an integer"),  # type: ignore[arg-type]
    ],
)
def test_missing_required_payment_or_convention_inputs_are_rejected(
    assessment_request: RemittanceAssessmentRequest,
    basis: int,
    message: str,
) -> None:
    repository = InMemoryRemittanceChargeRepository()
    previous_state = repository.state

    with pytest.raises(RemittanceChargeWorkflowError, match=message):
        RemittanceChargeWorkflow(repository).process(
            [assessment_request], day_count_basis=basis
        )

    assert repository.state is previous_state
    assert repository.state.assessments == {}


def test_failure_in_later_event_rolls_back_earlier_assessments() -> None:
    repository = InMemoryRemittanceChargeRepository()
    previous_state = repository.state

    with pytest.raises(RemittanceChargeWorkflowError) as error:
        RemittanceChargeWorkflow(repository).process(
            [
                _request("PAY-1", "ECR-1"),
                _request(
                    "PAY-2",
                    "ECR-2",
                    remittance_date=date(2025, 2, 16),
                    section_7q_delay_days=None,
                ),
            ],
            day_count_basis=DAY_COUNT_BASIS,
        )

    assert error.value.event_id == "PAY-2"
    assert repository.state is previous_state
    assert repository.state.assessments == {}
    assert repository.state.remittances == {}


def test_multiple_events_for_one_ecr_row_remain_unsupported() -> None:
    repository = InMemoryRemittanceChargeRepository()

    with pytest.raises(
        RemittanceChargeWorkflowError,
        match="multiple remittance events for one source ECR row",
    ):
        RemittanceChargeWorkflow(repository).process(
            [
                _request("PAY-1", "ECR-1"),
                _request("PAY-2", "ECR-1"),
            ],
            day_count_basis=DAY_COUNT_BASIS,
        )

    assert repository.state.assessments == {}

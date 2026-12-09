import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.member import Member
from src.services.ecr_processing_service import (
    ECRProcessingError,
    ECRProcessingService,
)
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingConflictError,
    LedgerPostingService,
)
from src.services.registration_service import RegistrationService
from src.utils.input_schemas import ECR_HEADERS, ECRInput


def _member(uan: str = "UAN-1") -> Member:
    return Member(
        uan=uan,
        name=f"Member {uan}",
        date_of_birth=date(1990, 1, 1),
        joining_date=date(2020, 1, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-1",
    )


def _establishment() -> Establishment:
    return Establishment("EST-1", "Establishment One", 25, False)


def _input(
    *,
    uan: str = "UAN-1",
    source_record_id: str | None = "ECR-1",
    epf_wages: Decimal = Decimal("1000"),
    wage_month: date = date(2025, 1, 1),
) -> ECRInput:
    return ECRInput(
        contribution=Contribution(
            uan=uan,
            wage_month=wage_month,
            epf_wages=epf_wages,
            eps_wages=Decimal("1000"),
            basic_plus_da=Decimal("1200"),
            vpf_percentage=Decimal("2"),
            remittance_date=date(2025, 2, 15),
        ),
        source_record_id=source_record_id,
    )


def _service() -> tuple[ECRProcessingService, RegistrationService, LedgerPostingService]:
    registrations = RegistrationService()
    registrations.register_batch([_establishment()], [_member()])
    posting = LedgerPostingService(InMemoryLedgerRepository())
    return ECRProcessingService(registrations, posting), registrations, posting


def _wages() -> dict[str, Decimal]:
    return {"UAN-1": Decimal("10000")}


def test_processes_csv_and_posts_calculated_contributions_next_month(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ecr.csv"
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["source_record_id", *ECR_HEADERS])
        writer.writerow(
            [
                "ECR-SOURCE-1",
                "UAN-1",
                "2025-01-01",
                "1000",
                "1000",
                "1200",
                "2",
                "2025-02-15",
            ]
        )
    service, _, posting = _service()

    result = service.process_csv(path, wages_at_joining=_wages())

    assert len(result.postings) == 1
    posted = result.postings[0]
    assert posted.source_record_id == "ECR-SOURCE-1"
    assert posted.posting_month == date(2025, 2, 1)
    assert [transaction.amount for transaction in posted.transactions] == [
        Decimal("120"),
        Decimal("20"),
        Decimal("37"),
        Decimal("83"),
    ]
    assert len(posting.repository.state.transactions) == 4
    assert "ECR-SOURCE-1" in posting.repository.state.wage_records


def test_multiple_rows_are_posted_as_distinct_sources() -> None:
    service, _, posting = _service()

    result = service.process_records(
        [_input(source_record_id="ECR-1"), _input(source_record_id="ECR-2")],
        wages_at_joining=_wages(),
    )

    assert [item.source_record_id for item in result.postings] == [
        "ECR-1",
        "ECR-2",
    ]
    assert len(posting.repository.state.transactions) == 8
    assert posting.repository.state.employee_snapshots[
        ("UAN-1", date(2025, 2, 1))
    ].closing_balance == Decimal("280")


def test_missing_source_id_requires_explicit_batch_id() -> None:
    service, _, posting = _service()
    before = posting.repository.state

    with pytest.raises(ECRProcessingError, match="source_batch_id"):
        service.process_records([_input(source_record_id=None)], wages_at_joining=_wages())

    assert posting.repository.state is before


def test_missing_source_id_uses_documented_batch_and_record_ordinal() -> None:
    service, _, posting = _service()

    result = service.process_records(
        [_input(source_record_id=None), _input(source_record_id=None, wage_month=date(2025, 2, 1))],
        wages_at_joining=_wages(),
        source_batch_id="IMPORT-7",
    )

    assert [item.source_record_id for item in result.postings] == [
        "IMPORT-7-ROW-1",
        "IMPORT-7-ROW-2",
    ]
    assert set(posting.repository.state.source_records) == {
        "IMPORT-7-ROW-1",
        "IMPORT-7-ROW-2",
    }


def test_identical_retry_is_idempotent_and_conflicting_reuse_is_rejected() -> None:
    service, _, posting = _service()
    first = service.process_records([_input()], wages_at_joining=_wages())
    committed_state = posting.repository.state

    retry = service.process_records([_input()], wages_at_joining=_wages())

    assert first.postings[0].already_posted is False
    assert retry.postings[0].already_posted is True
    assert len(posting.repository.state.transactions) == 4

    with pytest.raises(ECRProcessingError) as error:
        service.process_records(
            [_input(epf_wages=Decimal("2000"))],
            wages_at_joining=_wages(),
        )

    assert isinstance(error.value.__cause__, LedgerPostingConflictError)
    assert len(posting.repository.state.transactions) == 4
    assert posting.repository.state.source_records == committed_state.source_records


def test_unknown_member_is_reported_with_record_number_and_batch_rolls_back() -> None:
    service, _, posting = _service()
    before = posting.repository.state

    with pytest.raises(ECRProcessingError, match="record 2: unknown member"):
        service.process_records(
            [
                _input(source_record_id="GOOD"),
                _input(uan="UNKNOWN", source_record_id="BAD"),
            ],
            wages_at_joining=_wages(),
        )

    assert posting.repository.state is before
    assert not posting.repository.state.transactions


def test_missing_establishment_is_rejected_without_committing_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, registrations, posting = _service()
    before = posting.repository.state
    monkeypatch.setattr(registrations, "get_establishment", lambda _: None)

    with pytest.raises(ECRProcessingError, match="missing establishment"):
        service.process_records([_input()], wages_at_joining=_wages())

    assert posting.repository.state is before


def test_invalid_wages_in_later_record_leave_live_ledger_unchanged() -> None:
    service, _, posting = _service()
    invalid = _input(source_record_id="BAD")
    invalid.contribution.epf_wages = Decimal("-1")
    before = posting.repository.state

    with pytest.raises(ECRProcessingError, match="epf_wages cannot be negative"):
        service.process_records(
            [_input(source_record_id="GOOD"), invalid],
            wages_at_joining=_wages(),
        )

    assert posting.repository.state is before
    assert not posting.repository.state.transactions


def test_missing_wages_at_joining_is_explicit_and_does_not_commit() -> None:
    service, _, posting = _service()
    before = posting.repository.state

    with pytest.raises(ECRProcessingError, match="wages_at_joining is required"):
        service.process_records([_input()], wages_at_joining={})

    assert posting.repository.state is before


def test_malformed_csv_is_reported_before_any_posting(tmp_path: Path) -> None:
    path = tmp_path / "ecr.csv"
    path.write_text(
        "uan,wage_month,epf_wages,eps_wages,basic_plus_da,"
        "vpf_percentage,remittance_date\nUAN-1,\"unterminated\n",
        encoding="utf-8",
    )
    service, _, posting = _service()
    before = posting.repository.state

    with pytest.raises(ValueError, match="malformed CSV"):
        service.process_csv(path, wages_at_joining=_wages())

    assert posting.repository.state is before

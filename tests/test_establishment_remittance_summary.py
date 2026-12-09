import csv
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.models.establishment import Establishment
from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.remittance import Remittance
from src.services.ledger_posting_service import (
    ContributionSourceRecord,
    InMemoryLedgerRepository,
)
from src.services.registration_service import RegistrationService
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
    RemittanceChargeService,
)
from src.reports.establishment_remittance_summary import (
    EstablishmentReportIntegrityError,
    EstablishmentRemittanceSummaryService,
    UnknownEstablishmentError,
)


ESTABLISHMENT_ID = "EST-1"
UAN_1 = "UAN-1"
UAN_2 = "UAN-2"
SOURCE_1 = "ECR-1"
SOURCE_2 = "ECR-2"
SOURCE_3 = "ECR-3"
FOUR_TYPES = (
    TransactionType.EMPLOYEE_EPF_CREDIT,
    TransactionType.VPF_CREDIT,
    TransactionType.EMPLOYER_EPF_CREDIT,
    TransactionType.EPS_CREDIT,
)
LEDGERS = {
    TransactionType.EMPLOYEE_EPF_CREDIT: LedgerType.EMPLOYEE_EPF,
    TransactionType.VPF_CREDIT: LedgerType.EMPLOYEE_EPF,
    TransactionType.EMPLOYER_EPF_CREDIT: LedgerType.EMPLOYER_EPF,
    TransactionType.EPS_CREDIT: LedgerType.EPS,
}


def _member(uan: str, establishment_id: str = ESTABLISHMENT_ID) -> Member:
    return Member(
        uan=uan,
        name=f"Member {uan}",
        date_of_birth=date(1990, 1, 1),
        joining_date=date(2020, 1, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id=establishment_id,
    )


def _registration(
    members: tuple[Member, ...] | None = None,
) -> RegistrationService:
    service = RegistrationService()
    service.register_batch(
        establishments=[
            Establishment(
                establishment_id=ESTABLISHMENT_ID,
                establishment_name="Example Works",
                employee_count=25,
                notified_sick_unit_status=False,
            ),
            Establishment(
                establishment_id="OTHER-EST",
                establishment_name="Other Works",
                employee_count=10,
                notified_sick_unit_status=False,
            ),
        ],
        members=list(members or (_member(UAN_1), _member(UAN_2))),
    )
    return service


def _source_record(
    source_id: str,
    uan: str,
    wage_month: date,
    remittance_date: date,
) -> ContributionSourceRecord:
    return ContributionSourceRecord(
        source_record_id=source_id,
        uan=uan,
        wage_month=wage_month,
        remittance_date=remittance_date,
    )


def _transaction(
    source_id: str,
    uan: str,
    wage_month: date,
    transaction_type: TransactionType,
    amount: Decimal,
) -> LedgerTransaction:
    posting_month = _next_month(wage_month)
    return LedgerTransaction(
        transaction_id=(
            f"{len(source_id)}:{source_id}:{transaction_type.value}"
        ),
        uan=uan,
        ledger_type=LEDGERS[transaction_type],
        transaction_type=transaction_type,
        posting_date=posting_month,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=wage_month,
    )


def _populated_data() -> tuple[
    InMemoryLedgerRepository, dict[str, ContributionSourceRecord]
]:
    records = {
        SOURCE_1: _source_record(
            SOURCE_1,
            UAN_1,
            date(2025, 1, 1),
            date(2025, 2, 20),
        ),
        SOURCE_2: _source_record(
            SOURCE_2,
            UAN_1,
            date(2025, 1, 1),
            date(2025, 2, 25),
        ),
        SOURCE_3: _source_record(
            SOURCE_3,
            UAN_2,
            date(2025, 2, 1),
            date(2025, 3, 10),
        ),
    }
    amounts = {
        SOURCE_1: {
            TransactionType.EMPLOYEE_EPF_CREDIT: Decimal("100.125"),
            TransactionType.VPF_CREDIT: Decimal("10.005"),
            TransactionType.EMPLOYER_EPF_CREDIT: Decimal("50.20"),
            TransactionType.EPS_CREDIT: Decimal("25.30"),
        },
        SOURCE_2: {
            TransactionType.EMPLOYEE_EPF_CREDIT: Decimal("20.75"),
            TransactionType.VPF_CREDIT: Decimal("2.25"),
            TransactionType.EMPLOYER_EPF_CREDIT: Decimal("12.50"),
            TransactionType.EPS_CREDIT: Decimal("6.25"),
        },
        SOURCE_3: {
            TransactionType.EMPLOYEE_EPF_CREDIT: Decimal("300.40"),
            TransactionType.VPF_CREDIT: Decimal("0.60"),
            TransactionType.EMPLOYER_EPF_CREDIT: Decimal("160.80"),
            TransactionType.EPS_CREDIT: Decimal("80.40"),
        },
    }
    transaction_map = {}
    uan_by_source = {
        SOURCE_1: UAN_1,
        SOURCE_2: UAN_1,
        SOURCE_3: UAN_2,
    }
    for source_id, source_record in records.items():
        for transaction_type in FOUR_TYPES:
            transaction = _transaction(
                source_id,
                uan_by_source[source_id],
                source_record.wage_month,
                transaction_type,
                amounts[source_id][transaction_type],
            )
            transaction_map[transaction.transaction_id] = transaction

    initial_balances = {
        (uan, ledger_type): Decimal("0")
        for uan in (UAN_1, UAN_2)
        for ledger_type in LedgerType
    }
    repository = InMemoryLedgerRepository(initial_balances=initial_balances)
    snapshots = repository.build_snapshots(transaction_map)
    repository.state = replace(
        repository.state,
        transactions=transaction_map,
        source_records=records,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    return repository, records


def _next_month(month: date) -> date:
    if month.month == 12:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)


def _late_assessment_repository() -> InMemoryRemittanceChargeRepository:
    repository = InMemoryRemittanceChargeRepository()
    event = Remittance(
        remittance_event_id="PAY-1",
        source_record_id=SOURCE_1,
        uan=UAN_1,
        wage_month=date(2025, 1, 1),
        remittance_date=date(2025, 4, 16),
        amount_paid=Decimal("1000.00"),
    )
    RemittanceChargeService(repository).assess_remittance(
        event,
        Decimal("1000.00"),
        day_count_basis=365,
        section_7q_delay_days=30,
    )
    return repository


def test_summarizes_multiple_members_and_records_with_separate_components() -> None:
    ledger, _ = _populated_data()
    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 2, 1),
    )

    january, february = report.monthly_summaries
    assert (
        january.employee_epf_total,
        january.vpf_total,
        january.employer_epf_total,
        january.eps_total,
    ) == (
        Decimal("120.875"),
        Decimal("12.255"),
        Decimal("62.70"),
        Decimal("31.55"),
    )
    assert january.member_count == 1
    assert january.contribution_record_count == 2
    assert january.contribution_transaction_count == 8
    assert january.source_record_ids == (SOURCE_1, SOURCE_2)
    assert february.member_count == 1
    assert february.contribution_record_count == 1
    assert february.contribution_transaction_count == 4
    assert february.employee_epf_total == Decimal("300.40")
    assert february.vpf_total == Decimal("0.60")
    assert february.employer_epf_total == Decimal("160.80")
    assert february.eps_total == Decimal("80.40")
    assert report.period_member_count == 2
    assert report.period_contribution_record_count == 3
    assert report.period_contribution_transaction_count == 12


def test_month_and_period_totals_preserve_exact_decimal_values() -> None:
    ledger, _ = _populated_data()

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 2, 1),
    )

    assert report.period_employee_epf_total == Decimal("421.275")
    assert report.period_vpf_total == Decimal("12.855")
    assert report.period_employer_epf_total == Decimal("223.50")
    assert report.period_eps_total == Decimal("111.95")


def test_remittance_assessments_are_detailed_and_separate_from_pf_totals() -> None:
    ledger, _ = _populated_data()
    charges = _late_assessment_repository()
    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger, charges
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 1, 1),
    )
    assessment = next(iter(charges.state.assessments.values()))

    assert len(report.assessment_details) == 1
    assert report.assessment_details[0].assessment is assessment
    assert report.monthly_summaries[0].assessment_count == 1
    assert report.monthly_summaries[0].damages_amount == assessment.damages_amount
    assert (
        report.monthly_summaries[0].section_7q_interest_amount
        == assessment.section_7q_interest_amount
    )
    assert report.period_employee_epf_total == Decimal("120.875")
    assert report.period_damages_amount == assessment.damages_amount
    assert (
        report.period_section_7q_interest_amount
        == assessment.section_7q_interest_amount
    )


def test_empty_period_produces_zero_monthly_and_period_totals() -> None:
    ledger, _ = _populated_data()

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 4, 1),
        date(2025, 5, 1),
    )

    assert [item.history_status for item in report.monthly_summaries] == [
        "NO_RECORDED_DATA",
        "NO_RECORDED_DATA",
    ]
    assert report.period_member_count == 0
    assert report.period_contribution_record_count == 0
    assert report.period_employee_epf_total == Decimal("0")
    assert report.period_assessment_count == 0
    assert report.assessment_history_status == "NOT_SUPPLIED"
    assert report.history_status == "NO_RECORDED_DATA"


def test_unknown_establishment_is_reported() -> None:
    ledger, _ = _populated_data()

    with pytest.raises(UnknownEstablishmentError, match="not registered"):
        EstablishmentRemittanceSummaryService(
            _registration(), ledger
        ).generate("UNKNOWN", date(2025, 1, 1), date(2025, 1, 1))


def test_missing_source_reference_and_snapshot_are_marked_incomplete() -> None:
    ledger, _ = _populated_data()
    legacy = LedgerTransaction(
        transaction_id="LEGACY-TRANSACTION",
        uan=UAN_1,
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.EMPLOYEE_EPF_CREDIT,
        posting_date=date(2025, 4, 1),
        posting_month=date(2025, 4, 1),
        amount=Decimal("1"),
        source_wage_month=date(2025, 3, 1),
    )
    transactions = dict(ledger.state.transactions)
    transactions[legacy.transaction_id] = legacy
    ledger.state = replace(
        ledger.state,
        transactions=transactions,
        employee_snapshots={
            key: value
            for key, value in ledger.state.employee_snapshots.items()
            if key != (UAN_1, date(2025, 4, 1))
        },
    )

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 3, 1),
        date(2025, 3, 1),
    )

    assert report.monthly_summaries[0].contribution_record_count is None
    assert report.monthly_summaries[0].history_status.startswith("INCOMPLETE:")
    assert "UNKNOWN_RECORD_COUNT" in report.monthly_summaries[0].history_status
    assert "MISSING_SNAPSHOT" in report.monthly_summaries[0].history_status


def test_snapshot_component_mismatch_is_marked_incomplete() -> None:
    ledger, _ = _populated_data()
    snapshots = dict(ledger.state.employee_snapshots)
    key = (UAN_1, date(2025, 2, 1))
    snapshot = snapshots[key]
    snapshots[key] = replace(
        snapshot,
        employee_epf_credit=snapshot.employee_epf_credit + Decimal("1"),
        closing_balance=snapshot.closing_balance + Decimal("1"),
    )
    ledger.state = replace(ledger.state, employee_snapshots=snapshots)

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 1, 1),
    )

    assert "SNAPSHOT_MISMATCH" in report.monthly_summaries[0].history_status


def test_missing_transaction_from_known_ecr_record_is_marked_incomplete() -> None:
    ledger, _ = _populated_data()
    transactions = dict(ledger.state.transactions)
    transactions.pop(f"{len(SOURCE_1)}:{SOURCE_1}:VPF_CREDIT")
    ledger.state = replace(ledger.state, transactions=transactions)

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 1, 1),
    )

    assert report.monthly_summaries[0].contribution_record_count == 2
    assert "INCOMPLETE_SOURCE_RECORD" in report.monthly_summaries[0].history_status


def test_duplicate_transaction_reference_is_rejected_not_double_counted() -> None:
    ledger, _ = _populated_data()
    transactions = dict(ledger.state.transactions)
    transaction = next(iter(transactions.values()))
    transactions["duplicate-alias"] = transaction
    ledger.state = replace(ledger.state, transactions=transactions)

    with pytest.raises(EstablishmentReportIntegrityError, match="does not match"):
        EstablishmentRemittanceSummaryService(
            _registration(), ledger
        ).generate(
            ESTABLISHMENT_ID,
            date(2025, 1, 1),
            date(2025, 1, 1),
        )


def test_csv_export_contains_summary_detail_and_assessment_rows_exactly(
    tmp_path: Path,
) -> None:
    ledger, _ = _populated_data()
    charges = _late_assessment_repository()
    ledger_state = ledger.state
    charge_state = charges.state
    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger, charges
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 1, 1),
    )
    output = tmp_path / "establishment.csv"

    EstablishmentRemittanceSummaryService.export_csv(report, output)

    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    monthly = next(row for row in rows if row["record_type"] == "MONTHLY_TOTAL")
    contribution = next(
        row for row in rows
        if row["record_type"] == "CONTRIBUTION_TRANSACTION"
        and row["transaction_type"] == "EMPLOYEE_EPF_CREDIT"
    )
    assessment_row = next(
        row for row in rows if row["record_type"] == "REMITTANCE_ASSESSMENT"
    )
    period = next(row for row in rows if row["record_type"] == "PERIOD_TOTAL")

    assert monthly["employee_epf_total"] == "120.875"
    assert monthly["vpf_total"] == "12.255"
    assert contribution["source_record_id"] == SOURCE_1
    assert contribution["amount"] == "100.125"
    assert contribution["remittance_date"] == "2025-02-20"
    assert assessment_row["assessment_id"] == next(
        iter(charges.state.assessments)
    )
    assert period["employee_epf_total"] == "120.875"
    assert period["damages_amount"] == str(report.period_damages_amount)
    assert ledger.state is ledger_state
    assert charges.state is charge_state


def test_transactions_without_source_links_can_be_recovered_from_posting_ids() -> None:
    ledger, _ = _populated_data()
    ledger.state = replace(ledger.state, source_records={})

    report = EstablishmentRemittanceSummaryService(
        _registration(), ledger
    ).generate(
        ESTABLISHMENT_ID,
        date(2025, 1, 1),
        date(2025, 1, 1),
    )

    assert report.monthly_summaries[0].contribution_record_count == 2
    assert report.monthly_summaries[0].source_record_ids == (
        SOURCE_1,
        SOURCE_2,
    )
    assert report.monthly_summaries[0].history_status.startswith("INCOMPLETE:")
    assert "MISSING_SOURCE_LINK" in report.monthly_summaries[0].history_status


def test_non_month_start_reporting_period_is_rejected() -> None:
    ledger, _ = _populated_data()

    with pytest.raises(ValueError, match="first day"):
        EstablishmentRemittanceSummaryService(
            _registration(), ledger
        ).generate(
            ESTABLISHMENT_ID,
            date(2025, 1, 2),
            date(2025, 1, 1),
        )

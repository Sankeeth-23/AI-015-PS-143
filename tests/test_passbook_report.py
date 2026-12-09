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
from src.models.taxable_interest_record import TaxableInterestRecord
from src.services.ledger_posting_service import (
    ContributionSourceRecord,
    InMemoryLedgerRepository,
)
from src.services.registration_service import RegistrationService
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
    TaxableInterestState,
)
from src.reports.passbook_report import (
    PassbookReportService,
    PassbookUnknownMemberError,
)


UAN = "001234567890"
SOURCE_ID = "ECR-ROW-1"
INITIAL_BALANCES = {
    (UAN, LedgerType.EMPLOYEE_EPF): Decimal("1000.000"),
    (UAN, LedgerType.EMPLOYER_EPF): Decimal("500.00"),
    (UAN, LedgerType.EPS): Decimal("2000"),
}


def _member() -> Member:
    return Member(
        uan=UAN,
        name="Asha Kumar",
        date_of_birth=date(1995, 4, 12),
        joining_date=date(2020, 6, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-001",
    )


def _registration() -> RegistrationService:
    service = RegistrationService()
    member = _member()
    service.register_batch(
        establishments=[
            Establishment(
                establishment_id="EST-001",
                establishment_name="Example Works",
                employee_count=25,
                notified_sick_unit_status=False,
            )
        ],
        members=[member],
    )
    return service


def _transaction(
    transaction_id: str,
    ledger_type: LedgerType,
    transaction_type: TransactionType,
    amount: Decimal,
    posting_date: date,
    *,
    wage_month: date | None = None,
    claim_id: str | None = None,
) -> LedgerTransaction:
    posting_month = date(posting_date.year, posting_date.month, 1)
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=UAN,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_date,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=wage_month,
        claim_id=claim_id,
    )


def _transactions() -> tuple[LedgerTransaction, ...]:
    wage_month = date(2025, 3, 1)
    return (
        _transaction(
            f"{len(SOURCE_ID)}:{SOURCE_ID}:EMPLOYEE_EPF_CREDIT",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.EMPLOYEE_EPF_CREDIT,
            Decimal("100.123"),
            date(2025, 4, 1),
            wage_month=wage_month,
        ),
        _transaction(
            f"{len(SOURCE_ID)}:{SOURCE_ID}:VPF_CREDIT",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.VPF_CREDIT,
            Decimal("5.005"),
            date(2025, 4, 1),
            wage_month=wage_month,
        ),
        _transaction(
            f"{len(SOURCE_ID)}:{SOURCE_ID}:EMPLOYER_EPF_CREDIT",
            LedgerType.EMPLOYER_EPF,
            TransactionType.EMPLOYER_EPF_CREDIT,
            Decimal("50.20"),
            date(2025, 4, 1),
            wage_month=wage_month,
        ),
        _transaction(
            f"{len(SOURCE_ID)}:{SOURCE_ID}:EPS_CREDIT",
            LedgerType.EPS,
            TransactionType.EPS_CREDIT,
            Decimal("15.10"),
            date(2025, 4, 1),
            wage_month=wage_month,
        ),
        _transaction(
            "INTEREST:EMPLOYEE",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.INTEREST_CREDIT,
            Decimal("1.11"),
            date(2026, 3, 31),
        ),
        _transaction(
            "INTEREST:EMPLOYER",
            LedgerType.EMPLOYER_EPF,
            TransactionType.INTEREST_CREDIT,
            Decimal("2.22"),
            date(2026, 3, 31),
        ),
        _transaction(
            "INTEREST:EPS",
            LedgerType.EPS,
            TransactionType.INTEREST_CREDIT,
            Decimal("3.33"),
            date(2026, 3, 31),
        ),
        _transaction(
            "WITHDRAWAL:CLAIM-1:EMPLOYEE_EPF",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.WITHDRAWAL_DEBIT,
            Decimal("10.00"),
            date(2026, 4, 15),
            claim_id="CLAIM-1",
        ),
        _transaction(
            "WITHDRAWAL:CLAIM-1:EMPLOYER_EPF",
            LedgerType.EMPLOYER_EPF,
            TransactionType.WITHDRAWAL_DEBIT,
            Decimal("5.00"),
            date(2026, 4, 15),
            claim_id="CLAIM-1",
        ),
    )


def _repository(
    transactions: tuple[LedgerTransaction, ...] | None = None,
    *,
    initial_balances: dict[tuple[str, LedgerType], Decimal] | None = None,
) -> InMemoryLedgerRepository:
    repository = InMemoryLedgerRepository(
        initial_balances=(
            dict(INITIAL_BALANCES)
            if initial_balances is None
            else initial_balances
        )
    )
    transaction_map = {
        item.transaction_id: item
        for item in (transactions if transactions is not None else _transactions())
    }
    snapshots = repository.build_snapshots(transaction_map)
    repository.state = replace(
        repository.state,
        transactions=transaction_map,
        source_records={
            SOURCE_ID: ContributionSourceRecord(
                source_record_id=SOURCE_ID,
                uan=UAN,
                wage_month=date(2025, 3, 1),
                remittance_date=date(2025, 4, 20),
            )
        },
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    return repository


def _taxable_record() -> TaxableInterestRecord:
    return TaxableInterestRecord(
        uan=UAN,
        financial_year_start=2025,
        financial_year_end=2026,
        applicable=True,
        threshold=Decimal("250000"),
        employer_contributions_exist=True,
        employee_contribution_total=Decimal("100"),
        covered_contribution_total=Decimal("100"),
        excess_contribution_total=Decimal("0"),
        excess_balance_sum=Decimal("0"),
        annual_interest_rate=Decimal("8.25"),
        br06_employee_balance_sum=Decimal("1000"),
        br06_employee_interest=Decimal("10"),
        taxable_interest=Decimal("3"),
        non_taxable_interest=Decimal("7"),
        br06_interest_transaction_id="INTEREST:EMPLOYEE",
        monthly_excess_balances=(),
        allocations=(),
        ending_excess_contribution_balance=Decimal("0"),
    )


def test_generates_transactions_for_contributions_vpf_interest_and_withdrawals() -> None:
    repository = _repository()
    report = PassbookReportService(_registration(), repository).generate(UAN)

    assert [row.transaction.transaction_type for row in report.transactions] == [
        TransactionType.EMPLOYEE_EPF_CREDIT,
        TransactionType.VPF_CREDIT,
        TransactionType.EMPLOYER_EPF_CREDIT,
        TransactionType.EPS_CREDIT,
        TransactionType.INTEREST_CREDIT,
        TransactionType.INTEREST_CREDIT,
        TransactionType.INTEREST_CREDIT,
        TransactionType.WITHDRAWAL_DEBIT,
        TransactionType.WITHDRAWAL_DEBIT,
    ]
    assert [row.source_record_id for row in report.transactions[:4]] == [
        SOURCE_ID
    ] * 4
    assert [
        row.transaction.source_wage_month for row in report.transactions[:4]
    ] == [date(2025, 3, 1)] * 4
    assert [
        (row.transaction.ledger_type, row.transaction.amount)
        for row in report.transactions[4:7]
    ] == [
        (LedgerType.EMPLOYEE_EPF, Decimal("1.11")),
        (LedgerType.EMPLOYER_EPF, Decimal("2.22")),
        (LedgerType.EPS, Decimal("3.33")),
    ]
    assert all(row.transaction.claim_id == "CLAIM-1" for row in report.transactions[7:])
    assert report.member.name == "Asha Kumar"


def test_reports_separate_ledger_balances_and_exact_running_balances() -> None:
    report = PassbookReportService(
        _registration(), _repository()
    ).generate(UAN)

    balances = {item.ledger_type: item for item in report.ledger_balances}
    assert balances[LedgerType.EMPLOYEE_EPF].opening_balance == Decimal("1000.000")
    assert balances[LedgerType.EMPLOYEE_EPF].closing_balance == Decimal("1096.238")
    assert balances[LedgerType.EMPLOYER_EPF].closing_balance == Decimal("547.42")
    assert balances[LedgerType.EPS].closing_balance == Decimal("2018.43")
    assert all(item.history_status == "COMPLETE" for item in balances.values())

    transactions = {
        item.transaction.transaction_id: item
        for item in report.transactions
    }
    assert transactions[
        f"{len(SOURCE_ID)}:{SOURCE_ID}:VPF_CREDIT"
    ].running_balance == Decimal("1105.128")
    assert transactions["WITHDRAWAL:CLAIM-1:EMPLOYEE_EPF"].running_balance == Decimal(
        "1096.238"
    )


def test_taxable_interest_appears_only_from_existing_br07_record() -> None:
    repository = _repository()
    report_without_tax = PassbookReportService(
        _registration(), repository
    ).generate(UAN)
    assert report_without_tax.taxable_interest == ()

    tax_repository = InMemoryTaxableInterestRepository()
    record = _taxable_record()
    tax_repository.state = TaxableInterestState(
        records={(record.uan, record.financial_year_start): record}
    )
    report = PassbookReportService(
        _registration(), repository, tax_repository
    ).generate(UAN)

    assert report.taxable_interest[0].record is record
    assert report.taxable_interest[0].record.taxable_interest == Decimal("3")
    assert report.taxable_interest[0].record.br06_employee_interest == Decimal("10")


def test_no_transactions_uses_only_explicit_opening_balance() -> None:
    repository = _repository(
        (),
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): Decimal("12.34"),
            (UAN, LedgerType.EMPLOYER_EPF): Decimal("0"),
            (UAN, LedgerType.EPS): Decimal("89.01"),
        },
    )

    report = PassbookReportService(_registration(), repository).generate(UAN)

    assert report.transactions == ()
    assert [
        (item.opening_balance, item.closing_balance, item.history_status)
        for item in report.ledger_balances
    ] == [
        (
            Decimal("12.34"),
            Decimal("12.34"),
            "NO_TRANSACTIONS_WITH_OPENING_BALANCE",
        ),
        (Decimal("0"), Decimal("0"), "NO_TRANSACTIONS_WITH_OPENING_BALANCE"),
        (
            Decimal("89.01"),
            Decimal("89.01"),
            "NO_TRANSACTIONS_WITH_OPENING_BALANCE",
        ),
    ]


def test_missing_opening_history_is_explicit_and_not_reported_as_zero() -> None:
    employee_tx = _transaction(
        f"{len(SOURCE_ID)}:{SOURCE_ID}:EMPLOYEE_EPF_CREDIT",
        LedgerType.EMPLOYEE_EPF,
        TransactionType.EMPLOYEE_EPF_CREDIT,
        Decimal("1.25"),
        date(2025, 4, 1),
        wage_month=date(2025, 3, 1),
    )
    repository = _repository(
        (employee_tx,),
        initial_balances={},
    )

    report = PassbookReportService(_registration(), repository).generate(UAN)
    employee_summary = report.ledger_balances[0]

    assert employee_summary.history_status == "MISSING_OPENING_BALANCE"
    assert employee_summary.opening_balance is None
    assert employee_summary.closing_balance is None
    assert report.transactions[0].running_balance is None


def test_missing_snapshot_history_is_explicit() -> None:
    repository = _repository()
    repository.state = replace(
        repository.state,
        employee_snapshots={},
    )

    report = PassbookReportService(_registration(), repository).generate(UAN)

    assert report.ledger_balances[0].history_status == "INCOMPLETE_SNAPSHOTS"
    assert report.ledger_balances[0].closing_balance is None
    assert report.transactions[0].running_balance is None


def test_snapshot_mismatch_is_not_reported_as_a_valid_balance() -> None:
    repository = _repository()
    employee_snapshots = dict(repository.state.employee_snapshots)
    key = (UAN, date(2025, 4, 1))
    snapshot = employee_snapshots[key]
    employee_snapshots[key] = replace(
        snapshot,
        opening_balance=snapshot.opening_balance + Decimal("1"),
        closing_balance=snapshot.closing_balance + Decimal("1"),
    )
    repository.state = replace(
        repository.state,
        employee_snapshots=employee_snapshots,
    )

    report = PassbookReportService(_registration(), repository).generate(UAN)

    assert report.ledger_balances[0].history_status == "SNAPSHOT_MISMATCH"
    assert report.ledger_balances[0].closing_balance is None
    assert report.transactions[0].running_balance is None


def test_unknown_uan_is_reported() -> None:
    with pytest.raises(PassbookUnknownMemberError, match="not registered"):
        PassbookReportService(_registration(), _repository()).generate("UNKNOWN")


def test_csv_export_is_chronological_exact_and_read_only(tmp_path: Path) -> None:
    repository = _repository()
    tax_repository = InMemoryTaxableInterestRepository()
    record = _taxable_record()
    tax_repository.state = TaxableInterestState(
        records={(record.uan, record.financial_year_start): record}
    )
    original_ledger_state = repository.state
    original_tax_state = tax_repository.state
    report = PassbookReportService(
        _registration(), repository, tax_repository
    ).generate(UAN)
    path = tmp_path / "passbook.csv"

    PassbookReportService.export_csv(report, path)

    with path.open(encoding="utf-8", newline="") as exported:
        rows = list(csv.DictReader(exported))
    transaction_rows = [row for row in rows if row["record_type"] == "TRANSACTION"]
    assert [row["transaction_id"] for row in transaction_rows] == [
        item.transaction.transaction_id for item in report.transactions
    ]
    assert transaction_rows[0]["amount"] == "100.123"
    assert transaction_rows[1]["amount"] == "5.005"
    assert transaction_rows[1]["running_balance"] == "1105.128"
    tax_row = next(row for row in rows if row["record_type"] == "TAXABLE_INTEREST")
    assert tax_row["br06_employee_interest"] == "10"
    assert tax_row["taxable_interest"] == "3"
    assert tax_row["non_taxable_interest"] == "7"
    assert repository.state is original_ledger_state
    assert tax_repository.state is original_tax_state


def test_transaction_order_is_independent_of_repository_insertion_order() -> None:
    transactions = tuple(reversed(_transactions()))
    report = PassbookReportService(
        _registration(), _repository(transactions)
    ).generate(UAN)

    assert [item.transaction.posting_date for item in report.transactions] == sorted(
        item.transaction.posting_date for item in report.transactions
    )

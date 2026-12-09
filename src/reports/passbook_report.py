"""Read-only passbook generation and CSV export."""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Mapping, TextIO

from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.taxable_interest_record import TaxableInterestRecord
from src.models.ledger import MonthlyLedgerRecord
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingState,
)
from src.services.registration_service import RegistrationService
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
)


LEDGER_ORDER = {
    LedgerType.EMPLOYEE_EPF: 0,
    LedgerType.EMPLOYER_EPF: 1,
    LedgerType.EPS: 2,
}

CSV_COLUMNS = (
    "record_type",
    "uan",
    "member_name",
    "date_of_birth",
    "joining_date",
    "establishment_id",
    "eps_membership_status",
    "higher_pension_option",
    "member_actual_wage_option",
    "employer_actual_wage_option",
    "ledger_type",
    "transaction_id",
    "source_record_id",
    "transaction_type",
    "wage_month",
    "posting_month",
    "posting_date",
    "amount",
    "opening_balance",
    "closing_balance",
    "running_balance",
    "claim_id",
    "history_status",
    "financial_year_start",
    "financial_year_end",
    "br06_employee_interest",
    "taxable_interest",
    "non_taxable_interest",
    "br06_interest_transaction_id",
)


class PassbookUnknownMemberError(ValueError):
    """Raised when a requested UAN is absent from the registration service."""


class PassbookIntegrityError(ValueError):
    """Raised when the recorded ledger state is internally inconsistent."""


@dataclass(frozen=True)
class PassbookLedgerBalance:
    """Recorded opening and closing values for one member ledger."""

    ledger_type: LedgerType
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    history_status: str


@dataclass(frozen=True)
class PassbookTransaction:
    """A source ledger transaction and its traceable report details."""

    transaction: LedgerTransaction
    source_record_id: str | None
    running_balance: Decimal | None
    history_status: str


@dataclass(frozen=True)
class PassbookTaxableInterest:
    """An existing BR-07 record; no tax calculation is performed here."""

    record: TaxableInterestRecord


@dataclass(frozen=True)
class PassbookReport:
    """A member's recorded ledger history and available BR-07 details."""

    member: Member
    ledger_balances: tuple[PassbookLedgerBalance, ...]
    transactions: tuple[PassbookTransaction, ...]
    taxable_interest: tuple[PassbookTaxableInterest, ...]


class PassbookReportService:
    """Build read-only passbooks from registered members and recorded state."""

    def __init__(
        self,
        registration_service: RegistrationService,
        ledger_repository: InMemoryLedgerRepository,
        tax_repository: InMemoryTaxableInterestRepository | None = None,
    ) -> None:
        if not isinstance(registration_service, RegistrationService):
            raise TypeError(
                "registration_service must be a RegistrationService"
            )
        if not isinstance(ledger_repository, InMemoryLedgerRepository):
            raise TypeError(
                "ledger_repository must be an InMemoryLedgerRepository"
            )
        if tax_repository is not None and not isinstance(
            tax_repository, InMemoryTaxableInterestRepository
        ):
            raise TypeError(
                "tax_repository must be an InMemoryTaxableInterestRepository"
            )
        self._registration_service = registration_service
        self._ledger_repository = ledger_repository
        self._tax_repository = tax_repository

    def generate(self, uan: str) -> PassbookReport:
        """Return a passbook without changing any source repository state."""
        member = self._registration_service.get_member(uan)
        if member is None:
            raise PassbookUnknownMemberError(
                f"UAN {uan!r} is not registered"
            )

        state = self._ledger_repository.state
        transactions = tuple(
            sorted(
                (
                    transaction
                    for transaction in state.transactions.values()
                    if transaction.uan == uan
                ),
                key=lambda transaction: (
                    transaction.posting_date,
                    LEDGER_ORDER[transaction.ledger_type],
                    transaction.transaction_id,
                ),
            )
        )
        transaction_ids = {transaction.transaction_id for transaction in transactions}
        if len(transaction_ids) != len(transactions):
            raise PassbookIntegrityError(
                f"ledger contains duplicate transaction IDs for UAN {uan!r}"
            )

        balances: list[PassbookLedgerBalance] = []
        running_balances: dict[str, Decimal] = {}
        history_by_ledger: dict[LedgerType, str] = {}
        for ledger_type in LedgerType:
            balance, ledger_running = self._ledger_balance(
                state, uan, ledger_type, transactions
            )
            balances.append(balance)
            running_balances.update(ledger_running)
            history_by_ledger[ledger_type] = balance.history_status

        source_ids = self._transaction_source_ids(
            state, uan, transactions
        )
        transaction_rows = tuple(
            PassbookTransaction(
                transaction=transaction,
                source_record_id=source_ids.get(transaction.transaction_id),
                running_balance=running_balances.get(
                    transaction.transaction_id
                ),
                history_status=history_by_ledger[transaction.ledger_type],
            )
            for transaction in transactions
        )
        tax_records: tuple[PassbookTaxableInterest, ...] = ()
        if self._tax_repository is not None:
            tax_records = tuple(
                PassbookTaxableInterest(record)
                for (record_uan, _), record in sorted(
                    self._tax_repository.state.records.items(),
                    key=lambda item: (item[0][0], item[0][1]),
                )
                if record_uan == uan
            )

        return PassbookReport(
            member=member,
            ledger_balances=tuple(balances),
            transactions=transaction_rows,
            taxable_interest=tax_records,
        )

    @staticmethod
    def export_csv(report: PassbookReport, destination: str | Path) -> None:
        """Write the passbook to a UTF-8 CSV using exact Decimal strings."""
        if not isinstance(report, PassbookReport):
            raise TypeError("report must be a PassbookReport")
        path = Path(destination)
        with path.open("w", encoding="utf-8", newline="") as output:
            PassbookReportService._write_csv(report, output)

    def _ledger_balance(
        self,
        state: LedgerPostingState,
        uan: str,
        ledger_type: LedgerType,
        transactions: tuple[LedgerTransaction, ...],
    ) -> tuple[PassbookLedgerBalance, dict[str, Decimal]]:
        member_transactions = tuple(
            transaction
            for transaction in transactions
            if transaction.uan == uan
        )
        ledger_transactions = tuple(
            transaction
            for transaction in member_transactions
            if transaction.ledger_type is ledger_type
        )
        initial_key = (uan, ledger_type)
        has_opening_balance = initial_key in state.initial_balances
        initial_balance = state.initial_balances.get(initial_key)
        snapshot_map = _snapshot_map(state, ledger_type)

        if not member_transactions:
            status = (
                "NO_TRANSACTIONS_WITH_OPENING_BALANCE"
                if has_opening_balance
                else "NO_RECORDED_HISTORY"
            )
            return (
                PassbookLedgerBalance(
                    ledger_type=ledger_type,
                    opening_balance=initial_balance,
                    closing_balance=initial_balance,
                    history_status=status,
                ),
                {},
            )

        if not has_opening_balance:
            return (
                PassbookLedgerBalance(
                    ledger_type=ledger_type,
                    opening_balance=None,
                    closing_balance=None,
                    history_status="MISSING_OPENING_BALANCE",
                ),
                {},
            )

        first_month = min(
            transaction.posting_month
            for transaction in member_transactions
        )
        last_month = max(
            transaction.posting_month
            for transaction in member_transactions
        )
        expected_months = tuple(_months_inclusive(first_month, last_month))
        snapshots = {
            month: snapshot_map[(uan, month)]
            for month in expected_months
            if (uan, month) in snapshot_map
        }
        if len(snapshots) != len(expected_months):
            return (
                PassbookLedgerBalance(
                    ledger_type=ledger_type,
                    opening_balance=initial_balance,
                    closing_balance=None,
                    history_status="INCOMPLETE_SNAPSHOTS",
                ),
                {},
            )

        running_balances: dict[str, Decimal] = {}
        if initial_balance is None:
            raise PassbookIntegrityError(
                f"initial balance for UAN {uan!r} and "
                f"{ledger_type.value} is missing"
            )
        running = initial_balance
        for month in expected_months:
            snapshot = snapshots[month]
            if snapshot.opening_balance != running:
                return (
                    PassbookLedgerBalance(
                        ledger_type=ledger_type,
                        opening_balance=initial_balance,
                        closing_balance=None,
                        history_status="SNAPSHOT_MISMATCH",
                    ),
                    {},
                )
            month_transactions = sorted(
                (
                    transaction
                    for transaction in ledger_transactions
                    if transaction.posting_month == month
                ),
                key=lambda transaction: (
                    transaction.posting_date,
                    transaction.transaction_id,
                ),
            )
            for transaction in month_transactions:
                if transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT:
                    running -= transaction.amount
                else:
                    running += transaction.amount
                running_balances[transaction.transaction_id] = running
            if running != snapshot.closing_balance:
                return (
                    PassbookLedgerBalance(
                        ledger_type=ledger_type,
                        opening_balance=initial_balance,
                        closing_balance=None,
                        history_status="SNAPSHOT_MISMATCH",
                    ),
                    {},
                )

        return (
            PassbookLedgerBalance(
                ledger_type=ledger_type,
                opening_balance=initial_balance,
                closing_balance=snapshots[last_month].closing_balance,
                history_status="COMPLETE",
            ),
            running_balances,
        )

    @staticmethod
    def _write_csv(report: PassbookReport, output: TextIO) -> None:
        writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        member_values = _member_csv_values(report.member)

        for balance in report.ledger_balances:
            writer.writerow(
                {
                    **member_values,
                    "record_type": "LEDGER_SUMMARY",
                    "ledger_type": balance.ledger_type.value,
                    "opening_balance": _csv_value(balance.opening_balance),
                    "closing_balance": _csv_value(balance.closing_balance),
                    "history_status": balance.history_status,
                }
            )
        for item in report.transactions:
            transaction = item.transaction
            writer.writerow(
                {
                    **member_values,
                    "record_type": "TRANSACTION",
                    "ledger_type": transaction.ledger_type.value,
                    "transaction_id": transaction.transaction_id,
                    "source_record_id": item.source_record_id or "",
                    "transaction_type": transaction.transaction_type.value,
                    "wage_month": _csv_value(transaction.source_wage_month),
                    "posting_month": _csv_value(transaction.posting_month),
                    "posting_date": _csv_value(transaction.posting_date),
                    "amount": str(transaction.amount),
                    "running_balance": _csv_value(item.running_balance),
                    "claim_id": transaction.claim_id or "",
                    "history_status": item.history_status,
                }
            )
        for item in report.taxable_interest:
            record = item.record
            writer.writerow(
                {
                    **member_values,
                    "record_type": "TAXABLE_INTEREST",
                    "financial_year_start": record.financial_year_start,
                    "financial_year_end": record.financial_year_end,
                    "br06_employee_interest": str(
                        record.br06_employee_interest
                    ),
                    "taxable_interest": str(record.taxable_interest),
                    "non_taxable_interest": str(record.non_taxable_interest),
                    "br06_interest_transaction_id": (
                        record.br06_interest_transaction_id or ""
                    ),
                }
            )

    def _transaction_source_ids(
        self,
        state: LedgerPostingState,
        uan: str,
        transactions: tuple[LedgerTransaction, ...],
    ) -> dict[str, str]:
        source_records = state.source_records
        result: dict[str, str] = {}
        for transaction in transactions:
            if transaction.transaction_type not in {
                TransactionType.EMPLOYEE_EPF_CREDIT,
                TransactionType.VPF_CREDIT,
                TransactionType.EMPLOYER_EPF_CREDIT,
                TransactionType.EPS_CREDIT,
            }:
                continue
            matching_ids = [
                source_id
                for source_id, source_record in source_records.items()
                if source_record.uan == uan
                and source_record.wage_month == transaction.source_wage_month
                and transaction.transaction_id
                == (
                    f"{len(source_id)}:{source_id}:"
                    f"{transaction.transaction_type.value}"
                )
            ]
            if len(matching_ids) > 1:
                raise PassbookIntegrityError(
                    f"transaction {transaction.transaction_id!r} maps to "
                    "multiple source records"
                )
            if matching_ids:
                result[transaction.transaction_id] = matching_ids[0]
        return result


def _member_csv_values(member: Member) -> dict[str, str]:
    return {
        "uan": member.uan,
        "member_name": member.name,
        "date_of_birth": member.date_of_birth.isoformat(),
        "joining_date": member.joining_date.isoformat(),
        "establishment_id": member.establishment_id,
        "eps_membership_status": _csv_value(member.eps_membership_status),
        "higher_pension_option": _csv_value(member.higher_pension_option),
        "member_actual_wage_option": _csv_value(
            member.member_actual_wage_option
        ),
        "employer_actual_wage_option": _csv_value(
            member.employer_actual_wage_option
        ),
    }


def _csv_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, Decimal)):
        return value.isoformat() if isinstance(value, date) else str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _snapshot_map(
    state: LedgerPostingState,
    ledger_type: LedgerType,
) -> Mapping[tuple[str, date], MonthlyLedgerRecord]:
    if ledger_type is LedgerType.EMPLOYEE_EPF:
        return state.employee_snapshots
    if ledger_type is LedgerType.EMPLOYER_EPF:
        return state.employer_snapshots
    return state.eps_snapshots


def _months_inclusive(first_month: date, last_month: date) -> list[date]:
    months = []
    current = first_month
    while current <= last_month:
        months.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return months

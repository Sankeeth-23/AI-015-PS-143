"""Read-only establishment contribution and remittance summary reports."""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from src.models.establishment import Establishment
from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.remittance_charge_assessment import RemittanceChargeAssessment
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingState,
)
from src.services.registration_service import RegistrationService
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
)


ZERO = Decimal("0")
CONTRIBUTION_TYPES = {
    TransactionType.EMPLOYEE_EPF_CREDIT,
    TransactionType.VPF_CREDIT,
    TransactionType.EMPLOYER_EPF_CREDIT,
    TransactionType.EPS_CREDIT,
}
EXPECTED_SOURCE_TYPES = CONTRIBUTION_TYPES
CSV_COLUMNS = (
    "record_type",
    "establishment_id",
    "establishment_name",
    "period_start",
    "period_end",
    "wage_month",
    "uan",
    "member_name",
    "transaction_id",
    "source_record_id",
    "transaction_type",
    "posting_month",
    "posting_date",
    "remittance_date",
    "remittance_dates",
    "amount",
    "employee_epf_total",
    "vpf_total",
    "employer_epf_total",
    "eps_total",
    "member_count",
    "contribution_record_count",
    "contribution_transaction_count",
    "assessment_id",
    "remittance_event_id",
    "statutory_due_date",
    "amount_due",
    "amount_settled",
    "outstanding_principal",
    "delay_days",
    "section_7q_delay_days",
    "damages_rate",
    "section_7q_rate",
    "day_count_basis",
    "damages_amount",
    "section_7q_interest_amount",
    "assessment_count",
    "assessment_history_status",
    "history_status",
)


class EstablishmentRemittanceReportError(ValueError):
    """Base error for establishment remittance report generation."""


class UnknownEstablishmentError(EstablishmentRemittanceReportError):
    """Raised when the requested establishment is not registered."""


class EstablishmentReportIntegrityError(EstablishmentRemittanceReportError):
    """Raised when recorded transactions or remittance data conflict."""


@dataclass(frozen=True)
class EstablishmentMonthlySummary:
    """Contribution and separate remittance-assessment totals for one month."""

    wage_month: date
    employee_epf_total: Decimal
    vpf_total: Decimal
    employer_epf_total: Decimal
    eps_total: Decimal
    member_count: int
    contribution_record_count: int | None
    contribution_transaction_count: int
    source_record_ids: tuple[str, ...]
    remittance_dates: tuple[date, ...]
    assessment_count: int
    damages_amount: Decimal
    section_7q_interest_amount: Decimal
    assessment_history_status: str
    history_status: str


@dataclass(frozen=True)
class EstablishmentContributionDetail:
    """One posted contribution transaction included in a monthly total."""

    transaction: LedgerTransaction
    source_record_id: str | None
    remittance_date: date | None
    member_name: str


@dataclass(frozen=True)
class EstablishmentAssessmentDetail:
    """One stored BR-08 assessment, separate from contribution amounts."""

    assessment: RemittanceChargeAssessment
    member_name: str


@dataclass(frozen=True)
class EstablishmentRemittanceSummaryReport:
    """Monthly totals, period totals, and auditable source detail."""

    establishment: Establishment
    period_start: date
    period_end: date
    monthly_summaries: tuple[EstablishmentMonthlySummary, ...]
    contribution_details: tuple[EstablishmentContributionDetail, ...]
    assessment_details: tuple[EstablishmentAssessmentDetail, ...]
    period_employee_epf_total: Decimal
    period_vpf_total: Decimal
    period_employer_epf_total: Decimal
    period_eps_total: Decimal
    period_member_count: int
    period_contribution_record_count: int | None
    period_contribution_transaction_count: int
    period_assessment_count: int
    period_damages_amount: Decimal
    period_section_7q_interest_amount: Decimal
    assessment_history_status: str
    history_status: str


class EstablishmentRemittanceSummaryService:
    """Generate an establishment summary from stored registries and ledgers."""

    def __init__(
        self,
        registration_service: RegistrationService,
        ledger_repository: InMemoryLedgerRepository,
        remittance_repository: InMemoryRemittanceChargeRepository | None = None,
    ) -> None:
        if not isinstance(registration_service, RegistrationService):
            raise TypeError(
                "registration_service must be a RegistrationService"
            )
        if not isinstance(ledger_repository, InMemoryLedgerRepository):
            raise TypeError(
                "ledger_repository must be an InMemoryLedgerRepository"
            )
        if remittance_repository is not None and not isinstance(
            remittance_repository, InMemoryRemittanceChargeRepository
        ):
            raise TypeError(
                "remittance_repository must be an "
                "InMemoryRemittanceChargeRepository"
            )
        self._registration_service = registration_service
        self._ledger_repository = ledger_repository
        self._remittance_repository = remittance_repository

    def generate(
        self,
        establishment_id: str,
        period_start: date,
        period_end: date,
    ) -> EstablishmentRemittanceSummaryReport:
        """Return totals for inclusive wage months without changing source data."""
        _validate_period(period_start, period_end)
        establishment = self._registration_service.get_establishment(
            establishment_id
        )
        if establishment is None:
            raise UnknownEstablishmentError(
                f"establishment {establishment_id!r} is not registered"
            )

        members = {
            uan: member
            for uan, member in self._registration_service.members.items()
            if member.establishment_id == establishment_id
        }
        state = self._ledger_repository.state
        transactions = _unique_transactions(state, members)
        _validate_source_record_links(state, members)
        source_ids_by_transaction = _resolve_source_ids(state, transactions)
        month_data = {
            month: _MonthAccumulator()
            for month in _months_inclusive(period_start, period_end)
        }
        contribution_details: list[EstablishmentContributionDetail] = []
        included_source_ids: dict[date, set[str]] = {
            month: set() for month in month_data
        }
        unresolved_record_count: set[date] = set()
        completeness: dict[date, set[str]] = {
            month: set() for month in month_data
        }
        snapshot_statuses: dict[
            tuple[str, LedgerType, date], str | None
        ] = {}

        for source_id, source_record in state.source_records.items():
            if (
                source_record.uan not in members
                or source_record.wage_month not in month_data
            ):
                continue
            included_source_ids[source_record.wage_month].add(source_id)
            month_data[source_record.wage_month].members.add(
                source_record.uan
            )
            month_data[source_record.wage_month].remittance_dates.add(
                source_record.remittance_date
            )

        grouped_types: dict[tuple[date, str], set[TransactionType]] = {}
        for transaction in transactions:
            if transaction.transaction_type not in CONTRIBUTION_TYPES:
                continue
            wage_month = transaction.source_wage_month
            if wage_month is None or wage_month not in month_data:
                continue

            source_id = source_ids_by_transaction.get(
                transaction.transaction_id
            )
            if source_id is None:
                unresolved_record_count.add(wage_month)
                completeness[wage_month].add("MISSING_SOURCE_REFERENCE")
            else:
                included_source_ids[wage_month].add(source_id)
                grouped_types.setdefault((wage_month, source_id), set()).add(
                    transaction.transaction_type
                )
                if source_id not in state.source_records:
                    completeness[wage_month].add("MISSING_SOURCE_LINK")

            snapshot_key = (
                transaction.uan,
                transaction.ledger_type,
                transaction.posting_month,
            )
            if snapshot_key not in snapshot_statuses:
                snapshot_statuses[snapshot_key] = _snapshot_issue(
                    state, transaction
                )
            snapshot_issue = snapshot_statuses[snapshot_key]
            if snapshot_issue is not None:
                completeness[wage_month].add(snapshot_issue)

            accumulator = month_data[wage_month]
            accumulator.add_contribution(transaction)
            source_record = (
                state.source_records.get(source_id)
                if source_id is not None
                else None
            )
            contribution_details.append(
                EstablishmentContributionDetail(
                    transaction=transaction,
                    source_record_id=source_id,
                    remittance_date=(
                        source_record.remittance_date
                        if source_record is not None
                        else None
                    ),
                    member_name=members[transaction.uan].name,
                )
            )

        for source_id, source_record in state.source_records.items():
            wage_month = source_record.wage_month
            if (
                source_record.uan not in members
                or wage_month not in month_data
            ):
                continue
            transaction_types = grouped_types.get((wage_month, source_id), set())
            if transaction_types != EXPECTED_SOURCE_TYPES:
                completeness[wage_month].add("INCOMPLETE_SOURCE_RECORD")

        assessment_details: list[EstablishmentAssessmentDetail] = []
        if self._remittance_repository is not None:
            charge_state = self._remittance_repository.state
            for assessment_id, assessment in charge_state.assessments.items():
                member = members.get(assessment.uan)
                if (
                    member is None
                    or assessment.wage_month not in month_data
                ):
                    continue
                if assessment_id != assessment.assessment_id:
                    raise EstablishmentReportIntegrityError(
                        f"assessment key {assessment_id!r} does not match "
                        f"assessment ID {assessment.assessment_id!r}"
                    )
                event = charge_state.remittances.get(
                    assessment.remittance_event_id
                )
                if event is None:
                    completeness[assessment.wage_month].add(
                        "MISSING_REMITTANCE_EVENT"
                    )
                elif (
                    event.remittance_event_id != assessment.remittance_event_id
                    or event.source_record_id != assessment.source_record_id
                    or event.uan != assessment.uan
                    or event.wage_month != assessment.wage_month
                    or event.remittance_date != assessment.remittance_date
                    or event.amount_paid != assessment.amount_settled
                ):
                    raise EstablishmentReportIntegrityError(
                        f"assessment {assessment.assessment_id!r} does not "
                        "match its stored remittance event"
                    )
                month_data[assessment.wage_month].add_assessment(assessment)
                month_data[assessment.wage_month].remittance_dates.add(
                    assessment.remittance_date
                )
                assessment_details.append(
                    EstablishmentAssessmentDetail(
                        assessment=assessment,
                        member_name=member.name,
                    )
                )

        monthly_summaries = tuple(
            _make_month_summary(
                month,
                accumulator,
                included_source_ids[month],
                month in unresolved_record_count,
                completeness[month],
                assessments_available=self._remittance_repository is not None,
            )
            for month, accumulator in month_data.items()
        )
        period_members = {
            detail.transaction.uan for detail in contribution_details
        }
        period_members.update(
            source_record.uan
            for source_record in state.source_records.values()
            if source_record.uan in members
            and period_start <= source_record.wage_month <= period_end
        )
        period_record_count = (
            None
            if unresolved_record_count
            else sum(len(source_ids) for source_ids in included_source_ids.values())
        )
        report_status = _overall_status(monthly_summaries)
        return EstablishmentRemittanceSummaryReport(
            establishment=establishment,
            period_start=period_start,
            period_end=period_end,
            monthly_summaries=monthly_summaries,
            contribution_details=tuple(
                sorted(
                    contribution_details,
                    key=lambda detail: (
                        detail.transaction.source_wage_month or period_start,
                        detail.transaction.posting_date,
                        detail.transaction.transaction_id,
                    ),
                )
            ),
            assessment_details=tuple(
                sorted(
                    assessment_details,
                    key=lambda detail: (
                        detail.assessment.wage_month,
                        detail.assessment.remittance_date,
                        detail.assessment.assessment_id,
                    ),
                )
            ),
            period_employee_epf_total=sum(
                (summary.employee_epf_total for summary in monthly_summaries),
                ZERO,
            ),
            period_vpf_total=sum(
                (summary.vpf_total for summary in monthly_summaries), ZERO
            ),
            period_employer_epf_total=sum(
                (summary.employer_epf_total for summary in monthly_summaries),
                ZERO,
            ),
            period_eps_total=sum(
                (summary.eps_total for summary in monthly_summaries), ZERO
            ),
            period_member_count=len(period_members),
            period_contribution_record_count=period_record_count,
            period_contribution_transaction_count=sum(
                summary.contribution_transaction_count
                for summary in monthly_summaries
            ),
            period_assessment_count=len(assessment_details),
            period_damages_amount=sum(
                (detail.assessment.damages_amount for detail in assessment_details),
                ZERO,
            ),
            period_section_7q_interest_amount=sum(
                (
                    detail.assessment.section_7q_interest_amount
                    for detail in assessment_details
                ),
                ZERO,
            ),
            assessment_history_status=(
                "AVAILABLE"
                if self._remittance_repository is not None
                else "NOT_SUPPLIED"
            ),
            history_status=report_status,
        )

    @staticmethod
    def export_csv(
        report: EstablishmentRemittanceSummaryReport,
        destination: str | Path,
    ) -> None:
        """Write project-defined UTF-8 CSV without rounding Decimal values."""
        if not isinstance(report, EstablishmentRemittanceSummaryReport):
            raise TypeError(
                "report must be an EstablishmentRemittanceSummaryReport"
            )
        path = Path(destination)
        with path.open("w", encoding="utf-8", newline="") as output:
            _write_csv(report, output)


class _MonthAccumulator:
    def __init__(self) -> None:
        self.employee_epf = ZERO
        self.vpf = ZERO
        self.employer_epf = ZERO
        self.eps = ZERO
        self.members: set[str] = set()
        self.transaction_ids: set[str] = set()
        self.remittance_dates: set[date] = set()
        self.assessment_ids: set[str] = set()
        self.damages = ZERO
        self.section_7q = ZERO

    def add_contribution(self, transaction: LedgerTransaction) -> None:
        if transaction.transaction_id in self.transaction_ids:
            return
        self.transaction_ids.add(transaction.transaction_id)
        self.members.add(transaction.uan)
        if transaction.transaction_type is TransactionType.EMPLOYEE_EPF_CREDIT:
            self.employee_epf += transaction.amount
        elif transaction.transaction_type is TransactionType.VPF_CREDIT:
            self.vpf += transaction.amount
        elif transaction.transaction_type is TransactionType.EMPLOYER_EPF_CREDIT:
            self.employer_epf += transaction.amount
        elif transaction.transaction_type is TransactionType.EPS_CREDIT:
            self.eps += transaction.amount

    def add_assessment(
        self, assessment: RemittanceChargeAssessment
    ) -> None:
        if assessment.assessment_id in self.assessment_ids:
            return
        self.assessment_ids.add(assessment.assessment_id)
        self.damages += assessment.damages_amount
        self.section_7q += assessment.section_7q_interest_amount


def _validate_period(period_start: date, period_end: date) -> None:
    for field_name, value in (
        ("period_start", period_start),
        ("period_end", period_end),
    ):
        if type(value) is not date:
            raise TypeError(f"{field_name} must be a datetime.date")
        if value.day != 1:
            raise ValueError(f"{field_name} must be the first day of a month")
    if period_end < period_start:
        raise ValueError("period_end cannot precede period_start")


def _unique_transactions(
    state: LedgerPostingState,
    members: dict[str, Member],
) -> tuple[LedgerTransaction, ...]:
    unique: dict[str, LedgerTransaction] = {}
    for key, transaction in state.transactions.items():
        if transaction.uan not in members:
            continue
        if key != transaction.transaction_id:
            raise EstablishmentReportIntegrityError(
                f"transaction dictionary key {key!r} does not match "
                f"transaction ID {transaction.transaction_id!r}"
            )
        existing = unique.get(transaction.transaction_id)
        if existing is not None and existing != transaction:
            raise EstablishmentReportIntegrityError(
                f"transaction ID {transaction.transaction_id!r} has "
                "conflicting recorded values"
            )
        unique[transaction.transaction_id] = transaction
    return tuple(unique.values())


def _resolve_source_ids(
    state: LedgerPostingState,
    transactions: tuple[LedgerTransaction, ...],
) -> dict[str, str]:
    source_ids: dict[str, str] = {}
    for transaction in transactions:
        if transaction.transaction_type not in CONTRIBUTION_TYPES:
            continue
        matches = [
            source_id
            for source_id, source_record in state.source_records.items()
            if source_record.uan == transaction.uan
            and source_record.wage_month == transaction.source_wage_month
            and transaction.transaction_id
            == _contribution_transaction_id(
                source_id, transaction.transaction_type
            )
        ]
        if len(matches) > 1:
            raise EstablishmentReportIntegrityError(
                f"transaction {transaction.transaction_id!r} maps to "
                "multiple source records"
            )
        if matches:
            source_ids[transaction.transaction_id] = matches[0]
            continue
        parsed_id = _source_id_from_transaction_id(
            transaction.transaction_id, transaction.transaction_type
        )
        if parsed_id is not None:
            source_record = state.source_records.get(parsed_id)
            if source_record is not None and (
                source_record.uan != transaction.uan
                or source_record.wage_month != transaction.source_wage_month
            ):
                raise EstablishmentReportIntegrityError(
                    f"transaction {transaction.transaction_id!r} conflicts "
                    "with its recorded source ECR row"
                )
            source_ids[transaction.transaction_id] = parsed_id
    return source_ids


def _validate_source_record_links(
    state: LedgerPostingState,
    members: dict[str, Member],
) -> None:
    for source_id, source_record in state.source_records.items():
        if source_record.uan in members and (
            source_id != source_record.source_record_id
        ):
            raise EstablishmentReportIntegrityError(
                f"source record key {source_id!r} does not match its "
                f"record ID {source_record.source_record_id!r}"
            )


def _contribution_transaction_id(
    source_id: str,
    transaction_type: TransactionType,
) -> str:
    return f"{len(source_id)}:{source_id}:{transaction_type.value}"


def _source_id_from_transaction_id(
    transaction_id: str,
    transaction_type: TransactionType,
) -> str | None:
    length_text, separator, remainder = transaction_id.partition(":")
    if not separator or not length_text.isdigit():
        return None
    source_length = int(length_text)
    if source_length < 1 or len(remainder) <= source_length:
        return None
    source_id = remainder[:source_length]
    suffix = remainder[source_length:]
    if suffix != f":{transaction_type.value}":
        return None
    return source_id


def _snapshot_issue(
    state: LedgerPostingState,
    transaction: LedgerTransaction,
) -> str | None:
    key = (transaction.uan, transaction.posting_month)
    if transaction.ledger_type.value == "EMPLOYEE_EPF":
        snapshot = state.employee_snapshots.get(key)
        contribution_fields = (
            ("employee_epf_credit", TransactionType.EMPLOYEE_EPF_CREDIT),
            ("vpf_credit", TransactionType.VPF_CREDIT),
        )
    elif transaction.ledger_type.value == "EMPLOYER_EPF":
        snapshot = state.employer_snapshots.get(key)
        contribution_fields = (
            ("employer_epf_credit", TransactionType.EMPLOYER_EPF_CREDIT),
        )
    else:
        snapshot = state.eps_snapshots.get(key)
        contribution_fields = (("eps_credit", TransactionType.EPS_CREDIT),)
    if snapshot is None:
        return "MISSING_SNAPSHOT"

    month_transactions = tuple(
        item
        for item in state.transactions.values()
        if item.uan == transaction.uan
        and item.ledger_type is transaction.ledger_type
        and item.posting_month == transaction.posting_month
    )
    for field_name, transaction_type in contribution_fields:
        expected = sum(
            (
                item.amount
                for item in month_transactions
                if item.transaction_type is transaction_type
            ),
            ZERO,
        )
        if getattr(snapshot, field_name) != expected:
            return "SNAPSHOT_MISMATCH"
    expected_withdrawal = sum(
        (
            item.amount
            for item in month_transactions
            if item.transaction_type is TransactionType.WITHDRAWAL_DEBIT
        ),
        ZERO,
    )
    expected_interest = sum(
        (
            item.amount
            for item in month_transactions
            if item.transaction_type is TransactionType.INTEREST_CREDIT
        ),
        ZERO,
    )
    if (
        snapshot.withdrawal_debit != expected_withdrawal
        or snapshot.interest_credit != expected_interest
    ):
        return "SNAPSHOT_MISMATCH"
    return None


def _make_month_summary(
    month: date,
    accumulator: _MonthAccumulator,
    source_ids: set[str],
    unresolved_record_count: bool,
    completeness: set[str],
    *,
    assessments_available: bool,
) -> EstablishmentMonthlySummary:
    if unresolved_record_count:
        completeness.add("UNKNOWN_RECORD_COUNT")
    status = (
        "INCOMPLETE:" + "|".join(sorted(completeness))
        if completeness
        else (
            "NO_RECORDED_DATA"
            if not accumulator.transaction_ids and not accumulator.assessment_ids
            else (
                "ASSESSMENTS_ONLY"
                if not accumulator.transaction_ids
                else "COMPLETE"
            )
        )
    )
    return EstablishmentMonthlySummary(
        wage_month=month,
        employee_epf_total=accumulator.employee_epf,
        vpf_total=accumulator.vpf,
        employer_epf_total=accumulator.employer_epf,
        eps_total=accumulator.eps,
        member_count=len(accumulator.members),
        contribution_record_count=(
            None if unresolved_record_count else len(source_ids)
        ),
        contribution_transaction_count=len(accumulator.transaction_ids),
        source_record_ids=tuple(sorted(source_ids)),
        remittance_dates=tuple(sorted(accumulator.remittance_dates)),
        assessment_count=len(accumulator.assessment_ids),
        damages_amount=accumulator.damages,
        section_7q_interest_amount=accumulator.section_7q,
        assessment_history_status=(
            "AVAILABLE" if assessments_available else "NOT_SUPPLIED"
        ),
        history_status=status,
    )


def _overall_status(
    summaries: tuple[EstablishmentMonthlySummary, ...],
) -> str:
    incomplete = sorted(
        {
            summary.history_status
            for summary in summaries
            if summary.history_status.startswith("INCOMPLETE")
        }
    )
    if incomplete:
        return "INCOMPLETE"
    if all(summary.history_status == "NO_RECORDED_DATA" for summary in summaries):
        return "NO_RECORDED_DATA"
    return "COMPLETE"


def _months_inclusive(first: date, last: date) -> tuple[date, ...]:
    months = []
    current = first
    while current <= last:
        months.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return tuple(months)


def _write_csv(
    report: EstablishmentRemittanceSummaryReport,
    output: TextIO,
) -> None:
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    common = {
        "establishment_id": report.establishment.establishment_id,
        "establishment_name": report.establishment.establishment_name,
        "period_start": report.period_start.isoformat(),
        "period_end": report.period_end.isoformat(),
    }

    for summary in report.monthly_summaries:
        writer.writerow(
            {
                **common,
                "record_type": "MONTHLY_TOTAL",
                "wage_month": summary.wage_month.isoformat(),
                "employee_epf_total": str(summary.employee_epf_total),
                "vpf_total": str(summary.vpf_total),
                "employer_epf_total": str(summary.employer_epf_total),
                "eps_total": str(summary.eps_total),
                "member_count": summary.member_count,
                "contribution_record_count": (
                    "" if summary.contribution_record_count is None
                    else summary.contribution_record_count
                ),
                "contribution_transaction_count": (
                    summary.contribution_transaction_count
                ),
                "assessment_count": summary.assessment_count,
                "assessment_history_status": (
                    summary.assessment_history_status
                ),
                "damages_amount": str(summary.damages_amount),
                "section_7q_interest_amount": str(
                    summary.section_7q_interest_amount
                ),
                "remittance_dates": ";".join(
                    item.isoformat() for item in summary.remittance_dates
                ),
                "history_status": summary.history_status,
            }
        )
        for detail in report.contribution_details:
            transaction = detail.transaction
            if transaction.source_wage_month != summary.wage_month:
                continue
            writer.writerow(
                {
                    **common,
                    "record_type": "CONTRIBUTION_TRANSACTION",
                    "wage_month": summary.wage_month.isoformat(),
                    "uan": transaction.uan,
                    "member_name": detail.member_name,
                    "transaction_id": transaction.transaction_id,
                    "source_record_id": detail.source_record_id or "",
                    "transaction_type": transaction.transaction_type.value,
                    "posting_month": transaction.posting_month.isoformat(),
                    "posting_date": transaction.posting_date.isoformat(),
                    "remittance_date": (
                        detail.remittance_date.isoformat()
                        if detail.remittance_date is not None
                        else ""
                    ),
                    "amount": str(transaction.amount),
                }
            )
    for detail in report.assessment_details:
        assessment = detail.assessment
        writer.writerow(
            {
                **common,
                "record_type": "REMITTANCE_ASSESSMENT",
                "wage_month": assessment.wage_month.isoformat(),
                "uan": assessment.uan,
                "member_name": detail.member_name,
                "source_record_id": assessment.source_record_id,
                "remittance_date": assessment.remittance_date.isoformat(),
                "assessment_id": assessment.assessment_id,
                "remittance_event_id": assessment.remittance_event_id,
                "assessment_history_status": "AVAILABLE",
                "statutory_due_date": assessment.statutory_due_date.isoformat(),
                "amount_due": str(assessment.original_amount_due),
                "amount_settled": str(assessment.amount_settled),
                "outstanding_principal": str(assessment.outstanding_principal),
                "delay_days": assessment.delay_days,
                "section_7q_delay_days": assessment.section_7q_delay_days,
                "damages_rate": str(assessment.damages_rate),
                "section_7q_rate": str(assessment.section_7q_rate),
                "day_count_basis": assessment.day_count_basis,
                "damages_amount": str(assessment.damages_amount),
                "section_7q_interest_amount": str(
                    assessment.section_7q_interest_amount
                ),
            }
        )

    writer.writerow(
        {
            **common,
            "record_type": "PERIOD_TOTAL",
            "employee_epf_total": str(report.period_employee_epf_total),
            "vpf_total": str(report.period_vpf_total),
            "employer_epf_total": str(report.period_employer_epf_total),
            "eps_total": str(report.period_eps_total),
            "member_count": report.period_member_count,
            "contribution_record_count": (
                "" if report.period_contribution_record_count is None
                else report.period_contribution_record_count
            ),
            "contribution_transaction_count": (
                report.period_contribution_transaction_count
            ),
            "assessment_count": report.period_assessment_count,
            "assessment_history_status": report.assessment_history_status,
            "damages_amount": str(report.period_damages_amount),
            "section_7q_interest_amount": str(
                report.period_section_7q_interest_amount
            ),
            "history_status": report.history_status,
        }
    )

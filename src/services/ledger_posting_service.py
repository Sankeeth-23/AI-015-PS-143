"""Post calculated contribution credits into separate monthly ledgers."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Mapping

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.ledger import (
    EPSMonthlyLedgerRecord,
    EmployeeEPFMonthlyLedgerRecord,
    EmployerEPFMonthlyLedgerRecord,
)
from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.member_wage_record import MemberWageRecord
from src.models.withdrawal_assessment import WithdrawalAssessment
from src.models.withdrawal_claim import WithdrawalClaim
from src.services.contribution_service import ContributionCalculationResult


@dataclass(frozen=True)
class ContributionSourceRecord:
    """Durable link to the source ECR row, including its remittance date."""

    source_record_id: str
    uan: str
    wage_month: date
    remittance_date: date


@dataclass(frozen=True)
class LedgerPostingState:
    """All in-memory ledger data replaced together after successful staging."""

    transactions: dict[str, LedgerTransaction] = field(default_factory=dict)
    source_records: dict[str, ContributionSourceRecord] = field(default_factory=dict)
    wage_records: dict[str, MemberWageRecord] = field(default_factory=dict)
    withdrawal_claims: dict[str, WithdrawalClaim] = field(default_factory=dict)
    withdrawal_assessments: dict[str, WithdrawalAssessment] = field(
        default_factory=dict
    )
    withdrawal_claim_history_complete: dict[str, bool] = field(
        default_factory=dict
    )
    initial_balances: dict[tuple[str, LedgerType], Decimal] = field(
        default_factory=dict
    )
    employee_snapshots: dict[
        tuple[str, date], EmployeeEPFMonthlyLedgerRecord
    ] = field(default_factory=dict)
    employer_snapshots: dict[
        tuple[str, date], EmployerEPFMonthlyLedgerRecord
    ] = field(default_factory=dict)
    eps_snapshots: dict[tuple[str, date], EPSMonthlyLedgerRecord] = field(
        default_factory=dict
    )


class InMemoryLedgerRepository:
    """Small in-memory store for transactions, source links, and snapshots."""

    def __init__(
        self,
        *,
        initial_balances: Mapping[tuple[str, LedgerType], Decimal] | None = None,
    ) -> None:
        balances = dict(initial_balances or {})
        for (uan, ledger_type), amount in balances.items():
            if not isinstance(uan, str) or not uan.strip():
                raise ValueError("initial balance UAN must be nonblank")
            if not isinstance(ledger_type, LedgerType):
                raise TypeError("initial balance ledger_type must be a LedgerType")
            _validate_amount(f"initial balance for {uan}", amount, allow_negative=True)
        self.state = LedgerPostingState(initial_balances=balances)

    def wage_records_for_month(
        self, uan: str, wage_month: date
    ) -> tuple[MemberWageRecord, ...]:
        """Return every retained source record for a member and wage month."""
        return tuple(
            sorted(
                (
                    record
                    for record in self.state.wage_records.values()
                    if record.uan == uan and record.wage_month == wage_month
                ),
                key=lambda record: record.source_record_id,
            )
        )

    def conflicting_wage_months(self) -> tuple[tuple[str, date], ...]:
        """Identify member-months with differing reported Basic + DA amounts."""
        amounts_by_month: dict[tuple[str, date], set[Decimal]] = {}
        for record in self.state.wage_records.values():
            key = (record.uan, record.wage_month)
            amounts_by_month.setdefault(key, set()).add(record.basic_plus_da)
        return tuple(
            sorted(
                (
                    key
                    for key, amounts in amounts_by_month.items()
                    if len(amounts) > 1
                ),
                key=lambda key: (key[0], key[1]),
            )
        )

    def build_snapshots(
        self,
        transactions: Mapping[str, LedgerTransaction],
    ) -> tuple[
        dict[tuple[str, date], EmployeeEPFMonthlyLedgerRecord],
        dict[tuple[str, date], EmployerEPFMonthlyLedgerRecord],
        dict[tuple[str, date], EPSMonthlyLedgerRecord],
    ]:
        """Rebuild snapshots chronologically from the staged transactions."""
        all_transactions = list(transactions.values())
        if not all_transactions:
            return {}, {}, {}

        members = {transaction.uan for transaction in all_transactions}
        transactions_by_month: dict[
            tuple[str, LedgerType, date], dict[str, Decimal]
        ] = {}
        months_by_member: dict[str, set[date]] = {uan: set() for uan in members}

        for transaction in all_transactions:
            key = (
                transaction.uan,
                transaction.ledger_type,
                transaction.posting_month,
            )
            totals = transactions_by_month.setdefault(
                key,
                {
                    "employee_epf_credit": Decimal("0"),
                    "vpf_credit": Decimal("0"),
                    "employer_epf_credit": Decimal("0"),
                    "eps_credit": Decimal("0"),
                    "withdrawal_debit": Decimal("0"),
                    "interest_credit": Decimal("0"),
                },
            )
            months_by_member[transaction.uan].add(transaction.posting_month)
            if transaction.transaction_type is TransactionType.EMPLOYEE_EPF_CREDIT:
                totals["employee_epf_credit"] += transaction.amount
            elif transaction.transaction_type is TransactionType.VPF_CREDIT:
                totals["vpf_credit"] += transaction.amount
            elif transaction.transaction_type is TransactionType.EMPLOYER_EPF_CREDIT:
                totals["employer_epf_credit"] += transaction.amount
            elif transaction.transaction_type is TransactionType.EPS_CREDIT:
                totals["eps_credit"] += transaction.amount
            elif transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT:
                totals["withdrawal_debit"] += transaction.amount
            elif transaction.transaction_type is TransactionType.INTEREST_CREDIT:
                totals["interest_credit"] += transaction.amount

        employee_snapshots: dict[
            tuple[str, date], EmployeeEPFMonthlyLedgerRecord
        ] = {}
        employer_snapshots: dict[
            tuple[str, date], EmployerEPFMonthlyLedgerRecord
        ] = {}
        eps_snapshots: dict[tuple[str, date], EPSMonthlyLedgerRecord] = {}

        for uan, transaction_months in months_by_member.items():
            first_month = min(transaction_months)
            last_month = max(transaction_months)
            months = _months_inclusive(first_month, last_month)

            employee_balance = self.state.initial_balances.get(
                (uan, LedgerType.EMPLOYEE_EPF), Decimal("0")
            )
            employer_balance = self.state.initial_balances.get(
                (uan, LedgerType.EMPLOYER_EPF), Decimal("0")
            )
            eps_balance = self.state.initial_balances.get(
                (uan, LedgerType.EPS), Decimal("0")
            )

            for posting_month in months:
                employee_totals = transactions_by_month.get(
                    (uan, LedgerType.EMPLOYEE_EPF, posting_month),
                    _empty_month_totals(),
                )
                employee_closing = (
                    employee_balance
                    + employee_totals["employee_epf_credit"]
                    + employee_totals["vpf_credit"]
                    - employee_totals["withdrawal_debit"]
                    + employee_totals["interest_credit"]
                )
                employee_record = EmployeeEPFMonthlyLedgerRecord(
                    uan=uan,
                    posting_month=posting_month,
                    opening_balance=employee_balance,
                    employee_epf_credit=employee_totals["employee_epf_credit"],
                    vpf_credit=employee_totals["vpf_credit"],
                    withdrawal_debit=employee_totals["withdrawal_debit"],
                    interest_credit=employee_totals["interest_credit"],
                    closing_balance=employee_closing,
                )
                employee_snapshots[(uan, posting_month)] = employee_record
                employee_balance = employee_record.closing_balance

                employer_totals = transactions_by_month.get(
                    (uan, LedgerType.EMPLOYER_EPF, posting_month),
                    _empty_month_totals(),
                )
                employer_closing = (
                    employer_balance
                    + employer_totals["employer_epf_credit"]
                    - employer_totals["withdrawal_debit"]
                    + employer_totals["interest_credit"]
                )
                employer_record = EmployerEPFMonthlyLedgerRecord(
                    uan=uan,
                    posting_month=posting_month,
                    opening_balance=employer_balance,
                    employer_epf_credit=employer_totals["employer_epf_credit"],
                    withdrawal_debit=employer_totals["withdrawal_debit"],
                    interest_credit=employer_totals["interest_credit"],
                    closing_balance=employer_closing,
                )
                employer_snapshots[(uan, posting_month)] = employer_record
                employer_balance = employer_record.closing_balance

                eps_totals = transactions_by_month.get(
                    (uan, LedgerType.EPS, posting_month),
                    _empty_month_totals(),
                )
                eps_closing = (
                    eps_balance
                    + eps_totals["eps_credit"]
                    + eps_totals["interest_credit"]
                )
                eps_record = EPSMonthlyLedgerRecord(
                    uan=uan,
                    posting_month=posting_month,
                    opening_balance=eps_balance,
                    eps_credit=eps_totals["eps_credit"],
                    withdrawal_debit=Decimal("0"),
                    interest_credit=eps_totals["interest_credit"],
                    closing_balance=eps_closing,
                )
                eps_snapshots[(uan, posting_month)] = eps_record
                eps_balance = eps_record.closing_balance

        return employee_snapshots, employer_snapshots, eps_snapshots


@dataclass(frozen=True)
class LedgerPostingResult:
    """Transactions and snapshots resulting from one source ECR row."""

    source_record_id: str
    posting_month: date
    transactions: tuple[LedgerTransaction, ...]
    employee_snapshot: EmployeeEPFMonthlyLedgerRecord
    employer_snapshot: EmployerEPFMonthlyLedgerRecord
    eps_snapshot: EPSMonthlyLedgerRecord
    already_posted: bool


class LedgerPostingConflictError(ValueError):
    """Raised when an existing transaction ID has different source data."""


class LedgerPostingService:
    """Stage and post calculated contributions to the three ledger balances."""

    def __init__(
        self, repository: InMemoryLedgerRepository | None = None
    ) -> None:
        self.repository = repository or InMemoryLedgerRepository()

    def post_contribution(
        self,
        member: Member,
        establishment: Establishment,
        contribution: Contribution,
        calculation_result: ContributionCalculationResult,
        source_record_id: str,
        *,
        correction_of_source_record_id: str | None = None,
    ) -> LedgerPostingResult:
        """Post one source row, atomically rebuilding all affected snapshots."""
        self._validate_inputs(
            member,
            establishment,
            contribution,
            calculation_result,
            source_record_id,
        )

        posting_month = _next_month(contribution.wage_month)
        posting_date = posting_month
        source_record = ContributionSourceRecord(
            source_record_id=source_record_id,
            uan=member.uan,
            wage_month=contribution.wage_month,
            remittance_date=contribution.remittance_date,
        )
        wage_record = MemberWageRecord(
            uan=member.uan,
            wage_month=contribution.wage_month,
            basic_plus_da=contribution.basic_plus_da,
            source_record_id=source_record_id,
            correction_of_source_record_id=correction_of_source_record_id,
        )
        transactions = self._make_transactions(
            member,
            contribution,
            calculation_result,
            source_record_id,
            posting_date,
            posting_month,
        )

        current_state = self.repository.state
        existing_transactions = [
            current_state.transactions.get(transaction.transaction_id)
            for transaction in transactions
        ]
        existing_source = current_state.source_records.get(source_record_id)
        existing_wage_record = current_state.wage_records.get(source_record_id)
        if any(existing is not None for existing in existing_transactions):
            if (
                all(
                    existing == transaction
                    for existing, transaction in zip(
                        existing_transactions, transactions
                    )
                )
                and existing_source == source_record
                and existing_wage_record == wage_record
            ):
                return self._posting_result(
                    source_record_id,
                    posting_month,
                    transactions,
                    current_state,
                    already_posted=True,
                )
            raise LedgerPostingConflictError(
                f"source record {source_record_id!r} conflicts with an "
                "existing transaction"
            )
        if existing_source is not None:
            raise LedgerPostingConflictError(
                f"source record {source_record_id!r} already exists with "
                "different transaction data"
            )

        staged_transactions = dict(current_state.transactions)
        for transaction in transactions:
            existing = staged_transactions.get(transaction.transaction_id)
            if existing is not None and existing != transaction:
                raise LedgerPostingConflictError(
                    f"transaction ID {transaction.transaction_id!r} is already "
                    "used for different data"
                )
            staged_transactions[transaction.transaction_id] = transaction

        staged_sources = dict(current_state.source_records)
        staged_sources[source_record_id] = source_record
        staged_wage_records = dict(current_state.wage_records)
        existing_wage_record = staged_wage_records.get(source_record_id)
        if existing_wage_record is not None and existing_wage_record != wage_record:
            raise LedgerPostingConflictError(
                f"source record {source_record_id!r} already has different "
                "wage data"
            )
        staged_wage_records[source_record_id] = wage_record
        staged_employee, staged_employer, staged_eps = (
            self.repository.build_snapshots(staged_transactions)
        )
        staged_state = LedgerPostingState(
            transactions=staged_transactions,
            source_records=staged_sources,
            wage_records=staged_wage_records,
            withdrawal_claims=dict(current_state.withdrawal_claims),
            withdrawal_assessments=dict(
                current_state.withdrawal_assessments
            ),
            withdrawal_claim_history_complete=dict(
                current_state.withdrawal_claim_history_complete
            ),
            initial_balances=dict(current_state.initial_balances),
            employee_snapshots=staged_employee,
            employer_snapshots=staged_employer,
            eps_snapshots=staged_eps,
        )

        # A single state replacement keeps the in-memory commit all-or-nothing.
        self.repository.state = staged_state
        return self._posting_result(
            source_record_id,
            posting_month,
            transactions,
            staged_state,
            already_posted=False,
        )

    def _validate_inputs(
        self,
        member: Member,
        establishment: Establishment,
        contribution: Contribution,
        calculation_result: ContributionCalculationResult,
        source_record_id: str,
    ) -> None:
        if contribution.uan != member.uan:
            raise ValueError("contribution UAN must match member UAN")
        if member.establishment_id != establishment.establishment_id:
            raise ValueError(
                "member establishment_id must match establishment ID"
            )
        if not isinstance(source_record_id, str):
            raise TypeError("source_record_id must be a string")
        if not source_record_id.strip():
            raise ValueError("source_record_id cannot be blank")
        if type(contribution.wage_month) is not date:
            raise TypeError("contribution wage_month must be a datetime.date")
        if contribution.wage_month.day != 1:
            raise ValueError(
                "contribution wage_month must be the first day of its month"
            )
        if type(contribution.remittance_date) is not date:
            raise TypeError("contribution remittance_date must be a datetime.date")

        amount_fields = (
            "contributory_wages",
            "employee_rate",
            "employee_epf",
            "employer_total",
            "employer_epf",
            "eps_contribution",
            "vpf_contribution",
            "total_employee_contribution",
            "total_employer_contribution",
        )
        for field_name in amount_fields:
            if not hasattr(calculation_result, field_name):
                raise TypeError(
                    f"calculation_result is missing {field_name}"
                )
            _validate_amount(
                f"calculation_result.{field_name}",
                getattr(calculation_result, field_name),
            )

        if (
            calculation_result.total_employee_contribution
            != calculation_result.employee_epf
            + calculation_result.vpf_contribution
        ):
            raise ValueError(
                "total_employee_contribution must equal employee_epf plus VPF"
            )
        if (
            calculation_result.employer_total
            != calculation_result.total_employer_contribution
            or calculation_result.employer_total
            != calculation_result.employer_epf
            + calculation_result.eps_contribution
        ):
            raise ValueError(
                "employer totals must equal employer EPF plus EPS"
            )

    def _make_transactions(
        self,
        member: Member,
        contribution: Contribution,
        calculation_result: ContributionCalculationResult,
        source_record_id: str,
        posting_date: date,
        posting_month: date,
    ) -> tuple[LedgerTransaction, ...]:
        transaction_details = (
            (
                LedgerType.EMPLOYEE_EPF,
                TransactionType.EMPLOYEE_EPF_CREDIT,
                calculation_result.employee_epf,
            ),
            (
                LedgerType.EMPLOYEE_EPF,
                TransactionType.VPF_CREDIT,
                calculation_result.vpf_contribution,
            ),
            (
                LedgerType.EMPLOYER_EPF,
                TransactionType.EMPLOYER_EPF_CREDIT,
                calculation_result.employer_epf,
            ),
            (
                LedgerType.EPS,
                TransactionType.EPS_CREDIT,
                calculation_result.eps_contribution,
            ),
        )
        return tuple(
            LedgerTransaction(
                transaction_id=_transaction_id(source_record_id, transaction_type),
                uan=member.uan,
                ledger_type=ledger_type,
                transaction_type=transaction_type,
                posting_date=posting_date,
                posting_month=posting_month,
                amount=amount,
                source_wage_month=contribution.wage_month,
            )
            for ledger_type, transaction_type, amount in transaction_details
        )

    @staticmethod
    def _posting_result(
        source_record_id: str,
        posting_month: date,
        transactions: tuple[LedgerTransaction, ...],
        state: LedgerPostingState,
        *,
        already_posted: bool,
    ) -> LedgerPostingResult:
        snapshot_key = (transactions[0].uan, posting_month)
        return LedgerPostingResult(
            source_record_id=source_record_id,
            posting_month=posting_month,
            transactions=transactions,
            employee_snapshot=state.employee_snapshots[snapshot_key],
            employer_snapshot=state.employer_snapshots[snapshot_key],
            eps_snapshot=state.eps_snapshots[snapshot_key],
            already_posted=already_posted,
        )


def _validate_amount(
    field_name: str, amount: Decimal, *, allow_negative: bool = False
) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if not allow_negative and amount < Decimal("0"):
        raise ValueError(f"{field_name} cannot be negative")


def _transaction_id(source_record_id: str, transaction_type: TransactionType) -> str:
    """Length-prefix the source ID to keep the deterministic ID unambiguous."""
    return f"{len(source_record_id)}:{source_record_id}:{transaction_type.value}"


def _next_month(month: date) -> date:
    if month.month == 12:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)


def _months_inclusive(first_month: date, last_month: date) -> list[date]:
    months = []
    current_month = first_month
    while current_month <= last_month:
        months.append(current_month)
        current_month = _next_month(current_month)
    return months


def _empty_month_totals() -> dict[str, Decimal]:
    return {
        "employee_epf_credit": Decimal("0"),
        "vpf_credit": Decimal("0"),
        "employer_epf_credit": Decimal("0"),
        "eps_credit": Decimal("0"),
        "withdrawal_debit": Decimal("0"),
        "interest_credit": Decimal("0"),
    }

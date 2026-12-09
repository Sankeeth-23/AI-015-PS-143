"""Calculate and post annual interest to the three EPF ledger balances."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from typing import Mapping

from src.models.ledger import (
    EPSMonthlyLedgerRecord,
    EmployeeEPFMonthlyLedgerRecord,
    EmployerEPFMonthlyLedgerRecord,
    MonthlyLedgerRecord,
)
from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingState,
)


ZERO = Decimal("0")
RUPEE = Decimal("1")
LEDGER_TYPES = (
    LedgerType.EMPLOYEE_EPF,
    LedgerType.EMPLOYER_EPF,
    LedgerType.EPS,
)
SnapshotMap = Mapping[tuple[str, date], MonthlyLedgerRecord]


@dataclass(frozen=True)
class LedgerInterestResult:
    """The April-to-February balance sum and interest for one ledger."""

    ledger_type: LedgerType
    balance_sum: Decimal
    interest_amount: Decimal


@dataclass(frozen=True)
class AnnualInterestResult:
    """Interest calculation details for one member and financial year."""

    uan: str
    financial_year_start: int
    financial_year_end: int
    annual_interest_rate: Decimal
    ledger_results: tuple[LedgerInterestResult, ...]
    credit_date: date
    already_posted: bool

    @property
    def is_idempotent_retry(self) -> bool:
        """Return whether these credits were already present and unchanged."""
        return self.already_posted


class AnnualInterestCalculationError(ValueError):
    """Raised when balances cannot support a valid annual-interest result."""


class AnnualInterestConflictError(ValueError):
    """Raised when an annual-interest transaction ID has different data."""


class AnnualInterestIntegrityError(ValueError):
    """Raised when only part of an annual-interest posting exists."""


class AnnualInterestService:
    """Atomically calculate and post BR-06 interest using the ledger repository."""

    def __init__(self, repository: InMemoryLedgerRepository) -> None:
        if not isinstance(repository, InMemoryLedgerRepository):
            raise TypeError("repository must be an InMemoryLedgerRepository")
        self.repository = repository

    def calculate_and_post(
        self,
        uan: str,
        financial_year_start: int,
        annual_interest_rate: Decimal,
    ) -> AnnualInterestResult:
        """Calculate each ledger's interest and atomically post March credits."""
        self._validate_inputs(uan, financial_year_start, annual_interest_rate)

        try:
            credit_date = date(financial_year_start + 1, 3, 31)
            credit_month = date(financial_year_start + 1, 3, 1)
            first_interest_month = date(financial_year_start, 4, 1)
            last_interest_month = date(financial_year_start + 1, 2, 1)
            months = _months_inclusive(first_interest_month, last_interest_month)
        except ValueError as error:
            raise ValueError(
                "financial_year_start must allow a following calendar year"
            ) from error

        current_state = self.repository.state
        baseline_maps = self.repository.build_snapshots(current_state.transactions)
        current_maps = (
            current_state.employee_snapshots,
            current_state.employer_snapshots,
            current_state.eps_snapshots,
        )
        snapshot_records, sums = self._get_interest_balances(
            uan,
            financial_year_start,
            months,
            current_state,
            baseline_maps,
            current_maps,
        )

        ledger_results = tuple(
            LedgerInterestResult(
                ledger_type=ledger_type,
                balance_sum=sums[ledger_type],
                interest_amount=_calculate_interest(
                    sums[ledger_type], annual_interest_rate
                ),
            )
            for ledger_type in LEDGER_TYPES
        )
        for result in ledger_results:
            if result.interest_amount < ZERO:
                raise AnnualInterestCalculationError(
                    f"negative interest cannot be posted for "
                    f"{result.ledger_type.value}"
                )

        interest_transactions = tuple(
            LedgerTransaction(
                transaction_id=_interest_transaction_id(
                    uan, financial_year_start, result.ledger_type
                ),
                uan=uan,
                ledger_type=result.ledger_type,
                transaction_type=TransactionType.INTEREST_CREDIT,
                posting_date=credit_date,
                posting_month=credit_month,
                amount=result.interest_amount,
                source_wage_month=None,
            )
            for result in ledger_results
        )

        already_posted = self._check_existing_transactions(
            current_state.transactions, interest_transactions
        )
        if not already_posted:
            staged_transactions = dict(current_state.transactions)
            for transaction in interest_transactions:
                staged_transactions[transaction.transaction_id] = transaction

            staged_maps = self.repository.build_snapshots(staged_transactions)
            staged_state = self._stage_state(
                current_state,
                staged_transactions,
                staged_maps,
                snapshot_records,
            )
            self.repository.state = staged_state

        return AnnualInterestResult(
            uan=uan,
            financial_year_start=financial_year_start,
            financial_year_end=financial_year_start + 1,
            annual_interest_rate=annual_interest_rate,
            ledger_results=ledger_results,
            credit_date=credit_date,
            already_posted=already_posted,
        )

    @staticmethod
    def _validate_inputs(
        uan: str,
        financial_year_start: int,
        annual_interest_rate: Decimal,
    ) -> None:
        if not isinstance(uan, str):
            raise TypeError("uan must be a string")
        if not uan.strip():
            raise ValueError("uan cannot be blank")
        if type(financial_year_start) is not int:
            raise TypeError("financial_year_start must be an integer year")
        if not 1 <= financial_year_start <= 9998:
            raise ValueError(
                "financial_year_start must allow a following calendar year"
            )
        if not isinstance(annual_interest_rate, Decimal):
            raise TypeError("annual_interest_rate must be a Decimal")
        if not annual_interest_rate.is_finite():
            raise ValueError("annual_interest_rate must be finite")
        if annual_interest_rate < ZERO:
            raise ValueError("annual_interest_rate cannot be negative")

    def _get_interest_balances(
        self,
        uan: str,
        financial_year_start: int,
        months: list[date],
        state: LedgerPostingState,
        baseline_maps: tuple[SnapshotMap, SnapshotMap, SnapshotMap],
        current_maps: tuple[SnapshotMap, SnapshotMap, SnapshotMap],
    ) -> tuple[
        dict[LedgerType, dict[date, MonthlyLedgerRecord]],
        dict[LedgerType, Decimal],
    ]:
        """Read or carry forward every required month-end balance."""
        prior_march = date(financial_year_start, 3, 1)
        records_by_ledger: dict[LedgerType, dict[date, MonthlyLedgerRecord]] = {}
        sums: dict[LedgerType, Decimal] = {}
        transactions_by_month: dict[date, bool] = {}
        for transaction in state.transactions.values():
            if transaction.uan == uan:
                transactions_by_month[transaction.posting_month] = True

        for index, ledger_type in enumerate(LEDGER_TYPES):
            baseline = baseline_maps[index]
            current = current_maps[index]
            prior_key = (uan, prior_march)
            prior_snapshot = baseline.get(prior_key)
            if prior_snapshot is None:
                prior_snapshot = current.get(prior_key)

            has_initial_balance = (uan, ledger_type) in state.initial_balances
            if prior_snapshot is not None:
                if prior_key not in baseline:
                    raise AnnualInterestCalculationError(
                        f"the prior March {ledger_type.value} snapshot cannot "
                        "be reconstructed from the repository transactions"
                    )
                previous_balance = prior_snapshot.closing_balance
            elif has_initial_balance:
                previous_balance = state.initial_balances[(uan, ledger_type)]
            else:
                raise AnnualInterestCalculationError(
                    f"no known opening balance is available for "
                    f"{ledger_type.value} before April {financial_year_start}"
                )

            ledger_records: dict[date, MonthlyLedgerRecord] = {}
            for posting_month in months:
                key = (uan, posting_month)
                snapshot = baseline.get(key)
                if snapshot is None:
                    snapshot = current.get(key)

                if snapshot is None:
                    if transactions_by_month.get(posting_month, False):
                        raise AnnualInterestCalculationError(
                            f"missing {ledger_type.value} snapshot for "
                            f"{posting_month:%B %Y} despite transactions"
                        )
                    snapshot = _empty_snapshot(
                        ledger_type, uan, posting_month, previous_balance
                    )
                else:
                    if key not in baseline and posting_month in transactions_by_month:
                        raise AnnualInterestCalculationError(
                            f"the {ledger_type.value} snapshot for "
                            f"{posting_month:%B %Y} cannot be reconstructed"
                        )
                    if snapshot.opening_balance != previous_balance:
                        raise AnnualInterestCalculationError(
                            f"untrusted opening balance in "
                            f"{ledger_type.value} snapshot for "
                            f"{posting_month:%B %Y}"
                        )

                ledger_records[posting_month] = snapshot
                previous_balance = snapshot.closing_balance

            records_by_ledger[ledger_type] = ledger_records
            sums[ledger_type] = sum(
                (record.closing_balance for record in ledger_records.values()),
                ZERO,
            )

        return records_by_ledger, sums

    @staticmethod
    def _check_existing_transactions(
        transactions: dict[str, LedgerTransaction],
        expected: tuple[LedgerTransaction, ...],
    ) -> bool:
        existing = [
            transactions.get(transaction.transaction_id)
            for transaction in expected
        ]
        for found, wanted in zip(existing, expected):
            if found is not None and found != wanted:
                raise AnnualInterestConflictError(
                    f"transaction ID {wanted.transaction_id!r} already exists "
                    "with different data"
                )
        existing_count = sum(transaction is not None for transaction in existing)
        if existing_count == 0:
            return False
        if existing_count != len(expected):
            raise AnnualInterestIntegrityError(
                "only some ledger interest transactions exist for this "
                "financial year"
            )
        return True

    @staticmethod
    def _stage_state(
        current_state: LedgerPostingState,
        staged_transactions: dict[str, LedgerTransaction],
        staged_maps: tuple[SnapshotMap, SnapshotMap, SnapshotMap],
        period_records: dict[LedgerType, dict[date, MonthlyLedgerRecord]],
    ) -> LedgerPostingState:
        """Build replacement maps without changing any current repository map."""
        employee, employer, eps = (
            dict(current_state.employee_snapshots),
            dict(current_state.employer_snapshots),
            dict(current_state.eps_snapshots),
        )
        snapshot_maps = {
            LedgerType.EMPLOYEE_EPF: employee,
            LedgerType.EMPLOYER_EPF: employer,
            LedgerType.EPS: eps,
        }

        for ledger_type, rebuilt in zip(LEDGER_TYPES, staged_maps):
            destination = snapshot_maps[ledger_type]
            destination.update(rebuilt)
            for key_month, expected_snapshot in period_records[ledger_type].items():
                key = (expected_snapshot.uan, key_month)
                rebuilt_snapshot = destination.get(key)
                if rebuilt_snapshot is None:
                    destination[key] = expected_snapshot
                elif rebuilt_snapshot != expected_snapshot:
                    raise AnnualInterestCalculationError(
                        f"snapshot rebuild changed the April-to-February "
                        f"balance for {ledger_type.value} in "
                        f"{key_month:%B %Y}"
                    )

        return LedgerPostingState(
            transactions=staged_transactions,
            source_records=dict(current_state.source_records),
            wage_records=dict(current_state.wage_records),
            withdrawal_claims=dict(current_state.withdrawal_claims),
            withdrawal_assessments=dict(
                current_state.withdrawal_assessments
            ),
            withdrawal_claim_history_complete=dict(
                current_state.withdrawal_claim_history_complete
            ),
            initial_balances=dict(current_state.initial_balances),
            employee_snapshots=employee,
            employer_snapshots=employer,
            eps_snapshots=eps,
        )


def _calculate_interest(balance_sum: Decimal, rate: Decimal) -> Decimal:
    """Apply BR-06 and round this ledger's interest to a whole rupee."""
    try:
        unrounded_interest = balance_sum * rate / Decimal("1200")
    except DecimalException as error:
        raise AnnualInterestCalculationError(
            "interest calculation exceeded Decimal arithmetic limits"
        ) from error
    if unrounded_interest < ZERO:
        raise AnnualInterestCalculationError(
            "negative interest cannot be represented by an interest credit"
        )
    try:
        return unrounded_interest.quantize(RUPEE, rounding=ROUND_HALF_UP)
    except DecimalException as error:
        raise AnnualInterestCalculationError(
            "interest rounding exceeded Decimal arithmetic limits"
        ) from error


def _interest_transaction_id(
    uan: str, financial_year_start: int, ledger_type: LedgerType
) -> str:
    """Return a deterministic ID unique to the member, year, and ledger."""
    return (
        f"ANNUAL-INTEREST:{len(uan)}:{uan}:"
        f"{financial_year_start}:{ledger_type.value}"
    )


def _empty_snapshot(
    ledger_type: LedgerType,
    uan: str,
    posting_month: date,
    balance: Decimal,
) -> MonthlyLedgerRecord:
    """Create a zero-activity month using the previous known closing balance."""
    common = {
        "uan": uan,
        "posting_month": posting_month,
        "opening_balance": balance,
        "withdrawal_debit": ZERO,
        "interest_credit": ZERO,
        "closing_balance": balance,
    }
    if ledger_type is LedgerType.EMPLOYEE_EPF:
        return EmployeeEPFMonthlyLedgerRecord(
            **common,
            employee_epf_credit=ZERO,
            vpf_credit=ZERO,
        )
    if ledger_type is LedgerType.EMPLOYER_EPF:
        return EmployerEPFMonthlyLedgerRecord(
            **common,
            employer_epf_credit=ZERO,
        )
    return EPSMonthlyLedgerRecord(**common, eps_credit=ZERO)


def _months_inclusive(first_month: date, last_month: date) -> list[date]:
    """Return first-of-month dates from first_month through last_month."""
    months = []
    current = first_month
    while current <= last_month:
        months.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return months

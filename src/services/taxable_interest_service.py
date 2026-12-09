"""Track BR-07 taxable interest separately from the account ledger."""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, DecimalException, ROUND_HALF_UP

from src.models.ledger_transaction import LedgerType, TransactionType
from src.models.taxable_contribution_allocation import (
    TaxableContributionAllocation,
)
from src.models.taxable_interest_record import TaxableInterestRecord
from src.services.annual_interest_service import (
    AnnualInterestResult,
    LedgerInterestResult,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository


ZERO = Decimal("0")
EMPLOYER_THRESHOLD = Decimal("250000")
NO_EMPLOYER_THRESHOLD = Decimal("500000")
RUPEE = Decimal("1")
EMPLOYEE_CONTRIBUTION_TYPES = {
    TransactionType.EMPLOYEE_EPF_CREDIT,
    TransactionType.VPF_CREDIT,
}
EMPLOYER_CONTRIBUTION_TYPES = {
    TransactionType.EMPLOYER_EPF_CREDIT,
    TransactionType.EPS_CREDIT,
}


@dataclass(frozen=True)
class TaxableInterestState:
    """Separate tax metadata; it never changes ledger transactions or balances."""

    records: dict[tuple[str, int], TaxableInterestRecord] = field(
        default_factory=dict
    )


class InMemoryTaxableInterestRepository:
    """Store immutable BR-07 results independently of the ledger repository."""

    def __init__(self) -> None:
        self.state = TaxableInterestState()


class TaxableInterestError(ValueError):
    """Base error for BR-07 processing failures."""


class TaxableInterestIncompleteError(TaxableInterestError):
    """Raised when the available history cannot support a reliable result."""


class TaxableInterestUnsupportedError(TaxableInterestError):
    """Raised for cases whose business policy has not been decided."""


class TaxableInterestConflictError(TaxableInterestError):
    """Raised when a previously stored financial-year result would change."""


class TaxableInterestReconciliationError(TaxableInterestError):
    """Raised when a BR-07 classification cannot reconcile to BR-06 interest."""


class TaxableInterestService:
    """Classify employee interest without creating an additional ledger credit.

    The tax repository is separate from the account ledger. Reuse the same tax
    repository instance when constructing a new service to preserve its
    idempotency records across service instances.
    """

    def __init__(
        self,
        ledger_repository: InMemoryLedgerRepository,
        tax_repository: InMemoryTaxableInterestRepository | None = None,
    ) -> None:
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
        self.ledger_repository = ledger_repository
        self.tax_repository = tax_repository or InMemoryTaxableInterestRepository()

    def calculate_and_record(
        self,
        uan: str,
        financial_year_start: int,
        annual_interest_result: AnnualInterestResult | None = None,
    ) -> TaxableInterestRecord:
        """Allocate employee contributions and classify the existing BR-06 interest."""
        self._validate_identity(uan, financial_year_start)
        if financial_year_start < 2021:
            return _not_applicable_record(uan, financial_year_start)
        if not isinstance(annual_interest_result, AnnualInterestResult):
            raise TypeError(
                "annual_interest_result must be an AnnualInterestResult "
                "for an applicable financial year"
            )
        self._validate_br06_result(
            uan, financial_year_start, annual_interest_result
        )

        ledger_state = self.ledger_repository.state
        transactions = tuple(
            transaction
            for transaction in ledger_state.transactions.values()
            if transaction.uan == uan
        )
        period_start = date(financial_year_start, 4, 1)
        next_year_start = date(financial_year_start + 1, 4, 1)
        period_transactions = tuple(
            transaction
            for transaction in transactions
            if period_start <= transaction.posting_month < next_year_start
        )
        if any(
            transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT
            and transaction.amount > ZERO
            for transaction in period_transactions
        ):
            raise TaxableInterestUnsupportedError(
                "BR-07 withdrawal allocation between covered and excess "
                "contributions is unresolved"
            )

        monthly_snapshots = self._validated_employee_snapshots(
            uan, financial_year_start, annual_interest_result
        )
        april_opening = monthly_snapshots[0].opening_balance
        if april_opening < ZERO:
            raise TaxableInterestIncompleteError(
                "negative employee opening balance cannot be classified safely"
            )

        previous_record = self.tax_repository.state.records.get(
            (uan, financial_year_start - 1)
        )
        if previous_record is not None:
            if not previous_record.applicable:
                raise TaxableInterestIncompleteError(
                    "the prior financial year's tax schedule is not applicable"
                )
            if previous_record.taxable_interest > ZERO:
                raise TaxableInterestUnsupportedError(
                    "tax treatment of interest earned on previously taxable "
                    "interest is unresolved"
                )
            opening_excess_balance = (
                previous_record.ending_excess_contribution_balance
            )
            if opening_excess_balance > april_opening:
                raise TaxableInterestIncompleteError(
                    "prior excess-contribution balance exceeds the current "
                    "employee ledger opening balance"
                )
        elif april_opening != ZERO:
            raise TaxableInterestIncompleteError(
                "historical employee opening balance has no BR-07 contribution "
                "history"
            )
        else:
            opening_excess_balance = ZERO

        allocations, threshold, employer_contributions_exist = (
            self._allocate_contributions(
                period_transactions, financial_year_start
            )
        )
        allocation_by_month: dict[date, Decimal] = {}
        for allocation in allocations:
            if allocation.excess_amount:
                allocation_by_month[allocation.posting_month] = (
                    allocation_by_month.get(allocation.posting_month, ZERO)
                    + allocation.excess_amount
                )

        monthly_excess_balances: list[tuple[date, Decimal]] = []
        current_excess_balance = opening_excess_balance
        for snapshot in monthly_snapshots:
            current_excess_balance += allocation_by_month.get(
                snapshot.posting_month, ZERO
            )
            if snapshot.closing_balance < ZERO:
                raise TaxableInterestIncompleteError(
                    f"negative employee closing balance in "
                    f"{snapshot.posting_month:%B %Y} cannot be classified safely"
                )
            if current_excess_balance > snapshot.closing_balance:
                raise TaxableInterestIncompleteError(
                    f"tracked excess contributions exceed the employee ledger "
                    f"balance in {snapshot.posting_month:%B %Y}"
                )
            monthly_excess_balances.append(
                (snapshot.posting_month, current_excess_balance)
            )

        march_month = date(financial_year_start + 1, 3, 1)
        march_excess_balance = current_excess_balance + allocation_by_month.get(
            march_month, ZERO
        )
        march_snapshot = ledger_state.employee_snapshots.get(
            (uan, march_month)
        )
        if march_snapshot is not None:
            if march_snapshot.closing_balance < ZERO:
                raise TaxableInterestIncompleteError(
                    "negative March employee closing balance cannot be "
                    "classified safely"
                )
            if march_excess_balance > march_snapshot.closing_balance:
                raise TaxableInterestIncompleteError(
                    "tracked excess contributions exceed the March employee "
                    "ledger balance"
                )

        excess_balance_sum = sum(
            (balance for _, balance in monthly_excess_balances), ZERO
        )
        raw_taxable_interest = _calculate_unrounded_interest(
            excess_balance_sum,
            annual_interest_result.annual_interest_rate,
        )
        taxable_interest = _round_interest(raw_taxable_interest)
        employee_interest = _employee_interest_result(
            annual_interest_result
        ).interest_amount
        if taxable_interest > employee_interest:
            raise TaxableInterestReconciliationError(
                "calculated taxable interest exceeds the existing rounded "
                "BR-06 employee interest"
            )
        non_taxable_interest = employee_interest - taxable_interest

        interest_transaction_id = _employee_interest_transaction_id(
            uan, financial_year_start
        )
        record = TaxableInterestRecord(
            uan=uan,
            financial_year_start=financial_year_start,
            financial_year_end=financial_year_start + 1,
            applicable=True,
            threshold=threshold,
            employer_contributions_exist=employer_contributions_exist,
            employee_contribution_total=sum(
                (allocation.contribution_amount for allocation in allocations),
                ZERO,
            ),
            covered_contribution_total=sum(
                (allocation.covered_amount for allocation in allocations),
                ZERO,
            ),
            excess_contribution_total=sum(
                (allocation.excess_amount for allocation in allocations),
                ZERO,
            ),
            excess_balance_sum=excess_balance_sum,
            annual_interest_rate=annual_interest_result.annual_interest_rate,
            br06_employee_balance_sum=_employee_interest_result(
                annual_interest_result
            ).balance_sum,
            br06_employee_interest=employee_interest,
            taxable_interest=taxable_interest,
            non_taxable_interest=non_taxable_interest,
            br06_interest_transaction_id=interest_transaction_id,
            monthly_excess_balances=tuple(monthly_excess_balances),
            allocations=allocations,
            ending_excess_contribution_balance=march_excess_balance,
        )

        record_key = (uan, financial_year_start)
        existing = self.tax_repository.state.records.get(record_key)
        if existing is not None:
            if existing != record:
                raise TaxableInterestConflictError(
                    "BR-07 result conflicts with the previously recorded "
                    "financial-year classification"
                )
            return replace(existing, already_processed=True)

        staged_records = dict(self.tax_repository.state.records)
        staged_records[record_key] = record
        self.tax_repository.state = TaxableInterestState(records=staged_records)
        return record

    def _validated_employee_snapshots(
        self,
        uan: str,
        financial_year_start: int,
        annual_interest_result: AnnualInterestResult,
    ) -> tuple:
        state = self.ledger_repository.state
        snapshots = []
        month = date(financial_year_start, 4, 1)
        for _ in range(11):
            snapshot = state.employee_snapshots.get((uan, month))
            if snapshot is None:
                raise TaxableInterestIncompleteError(
                    f"missing employee ledger snapshot for {month:%B %Y}"
                )
            snapshots.append(snapshot)
            month = _next_month(month)
        actual_balance_sum = sum(
            (snapshot.closing_balance for snapshot in snapshots), ZERO
        )
        expected_balance_sum = _employee_interest_result(
            annual_interest_result
        ).balance_sum
        if actual_balance_sum != expected_balance_sum:
            raise TaxableInterestIncompleteError(
                "employee snapshots do not match the BR-06 April-to-February "
                "calculation basis"
            )
        return tuple(snapshots)

    def _allocate_contributions(
        self,
        transactions: tuple,
        financial_year_start: int,
    ) -> tuple[tuple[TaxableContributionAllocation, ...], Decimal, bool]:
        year_transactions = tuple(
            transaction
            for transaction in transactions
            if date(financial_year_start, 4, 1)
            <= transaction.posting_month
            < date(financial_year_start + 1, 4, 1)
        )
        employer_exists = any(
            transaction.transaction_type in EMPLOYER_CONTRIBUTION_TYPES
            and transaction.amount > ZERO
            for transaction in year_transactions
        )
        threshold = (
            EMPLOYER_THRESHOLD if employer_exists else NO_EMPLOYER_THRESHOLD
        )
        employee_transactions = sorted(
            (
                transaction
                for transaction in year_transactions
                if transaction.transaction_type in EMPLOYEE_CONTRIBUTION_TYPES
            ),
            key=lambda transaction: (
                transaction.posting_month,
                transaction.posting_date,
                transaction.transaction_id,
                transaction.transaction_type.value,
            ),
        )

        remaining_threshold = threshold
        allocations = []
        for transaction in employee_transactions:
            covered = min(transaction.amount, remaining_threshold)
            excess = transaction.amount - covered
            remaining_threshold -= covered
            allocations.append(
                TaxableContributionAllocation(
                    transaction_id=transaction.transaction_id,
                    transaction_type=transaction.transaction_type,
                    posting_month=transaction.posting_month,
                    source_wage_month=transaction.source_wage_month,
                    contribution_amount=transaction.amount,
                    covered_amount=covered,
                    excess_amount=excess,
                )
            )
        return tuple(allocations), threshold, employer_exists

    @staticmethod
    def _validate_identity(uan: str, financial_year_start: int) -> None:
        if not isinstance(uan, str):
            raise TypeError("uan must be a string")
        if not uan.strip():
            raise ValueError("uan cannot be blank")
        if type(financial_year_start) is not int:
            raise TypeError("financial_year_start must be an integer year")
        if not 1 <= financial_year_start <= 9998:
            raise ValueError("financial_year_start must be a valid calendar year")

    def _validate_br06_result(
        self,
        uan: str,
        financial_year_start: int,
        result: AnnualInterestResult,
    ) -> None:
        if (
            result.uan != uan
            or result.financial_year_start != financial_year_start
            or result.financial_year_end != financial_year_start + 1
            or result.credit_date != date(financial_year_start + 1, 3, 31)
        ):
            raise ValueError(
                "AnnualInterestResult member, financial year, and credit date "
                "must match request"
            )
        _validate_decimal(
            "BR-06 annual rate",
            result.annual_interest_rate,
            allow_negative=False,
        )
        employee_result = _employee_interest_result(result)
        _validate_decimal(
            "BR-06 employee balance sum",
            employee_result.balance_sum,
            allow_negative=False,
        )
        _validate_decimal(
            "BR-06 employee interest",
            employee_result.interest_amount,
            allow_negative=False,
        )
        expected_interest = _round_interest(
            _calculate_unrounded_interest(
                employee_result.balance_sum,
                result.annual_interest_rate,
            )
        )
        if expected_interest != employee_result.interest_amount:
            raise TaxableInterestIncompleteError(
                "BR-06 employee interest does not match its stored rate and "
                "balance calculation"
            )
        transaction_id = _employee_interest_transaction_id(
            uan, financial_year_start
        )
        transaction = self.ledger_repository.state.transactions.get(transaction_id)
        if transaction is None:
            raise TaxableInterestIncompleteError(
                "the BR-06 employee interest transaction is missing"
            )
        if (
            transaction.uan != uan
            or transaction.ledger_type is not LedgerType.EMPLOYEE_EPF
            or transaction.transaction_type is not TransactionType.INTEREST_CREDIT
            or transaction.amount != employee_result.interest_amount
            or transaction.posting_date != result.credit_date
            or transaction.posting_month
            != date(financial_year_start + 1, 3, 1)
        ):
            raise TaxableInterestIncompleteError(
                "the BR-06 employee interest transaction does not match its result"
            )


def _employee_interest_result(
    result: AnnualInterestResult,
) -> LedgerInterestResult:
    matches = [
        ledger_result
        for ledger_result in result.ledger_results
        if ledger_result.ledger_type is LedgerType.EMPLOYEE_EPF
    ]
    if len(matches) != 1:
        raise ValueError(
            "AnnualInterestResult must contain exactly one employee EPF result"
        )
    return matches[0]


def _calculate_unrounded_interest(
    excess_balance_sum: Decimal, annual_rate: Decimal
) -> Decimal:
    try:
        return excess_balance_sum * annual_rate / Decimal("1200")
    except DecimalException as error:
        raise TaxableInterestReconciliationError(
            "taxable-interest calculation exceeded Decimal arithmetic limits"
        ) from error


def _round_interest(amount: Decimal) -> Decimal:
    try:
        return amount.quantize(RUPEE, rounding=ROUND_HALF_UP)
    except DecimalException as error:
        raise TaxableInterestReconciliationError(
            "taxable-interest rounding exceeded Decimal arithmetic limits"
        ) from error


def _validate_decimal(
    field_name: str, amount: Decimal, *, allow_negative: bool
) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if not allow_negative and amount < ZERO:
        raise ValueError(f"{field_name} cannot be negative")


def _employee_interest_transaction_id(uan: str, financial_year_start: int) -> str:
    return (
        f"ANNUAL-INTEREST:{len(uan)}:{uan}:"
        f"{financial_year_start}:{LedgerType.EMPLOYEE_EPF.value}"
    )


def _not_applicable_record(
    uan: str, financial_year_start: int
) -> TaxableInterestRecord:
    return TaxableInterestRecord(
        uan=uan,
        financial_year_start=financial_year_start,
        financial_year_end=financial_year_start + 1,
        applicable=False,
        threshold=None,
        employer_contributions_exist=None,
        employee_contribution_total=ZERO,
        covered_contribution_total=ZERO,
        excess_contribution_total=ZERO,
        excess_balance_sum=ZERO,
        annual_interest_rate=None,
        br06_employee_balance_sum=None,
        br06_employee_interest=ZERO,
        taxable_interest=ZERO,
        non_taxable_interest=ZERO,
        br06_interest_transaction_id=None,
        monthly_excess_balances=(),
        allocations=(),
        ending_excess_contribution_balance=ZERO,
    )


def _next_month(month: date) -> date:
    if month.month == 12:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)

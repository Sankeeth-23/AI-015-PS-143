from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal

import pytest

from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.member_wage_record import MemberWageRecord
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.services.annual_interest_service import (
    AnnualInterestCalculationError,
    AnnualInterestConflictError,
    AnnualInterestIntegrityError,
    AnnualInterestService,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.withdrawal_eligibility_service import (
    WithdrawalEligibilityService,
)


UAN = "001234567890"
FY_START = 2025
INITIAL_ZEROES = {
    (UAN, LedgerType.EMPLOYEE_EPF): Decimal("0"),
    (UAN, LedgerType.EMPLOYER_EPF): Decimal("0"),
    (UAN, LedgerType.EPS): Decimal("0"),
}
CONTRIBUTION_TYPES = (
    (LedgerType.EMPLOYEE_EPF, TransactionType.EMPLOYEE_EPF_CREDIT),
    (LedgerType.EMPLOYEE_EPF, TransactionType.VPF_CREDIT),
    (LedgerType.EMPLOYER_EPF, TransactionType.EMPLOYER_EPF_CREDIT),
    (LedgerType.EPS, TransactionType.EPS_CREDIT),
)


def previous_month(month: date) -> date:
    if month.month == 1:
        return date(month.year - 1, 12, 1)
    return date(month.year, month.month - 1, 1)


def add_contributions(
    transactions: dict[str, LedgerTransaction],
    month: date,
    *,
    employee_epf: Decimal = Decimal("10"),
    vpf: Decimal = Decimal("5"),
    employer_epf: Decimal = Decimal("20"),
    eps: Decimal = Decimal("30"),
) -> None:
    amounts = (employee_epf, vpf, employer_epf, eps)
    for (ledger_type, transaction_type), amount in zip(
        CONTRIBUTION_TYPES, amounts
    ):
        transaction_id = f"{month.isoformat()}-{transaction_type.value}"
        transactions[transaction_id] = LedgerTransaction(
            transaction_id=transaction_id,
            uan=UAN,
            ledger_type=ledger_type,
            transaction_type=transaction_type,
            posting_date=month,
            posting_month=month,
            amount=amount,
            source_wage_month=previous_month(month),
        )


def make_repository(
    *,
    initial_balances: dict[tuple[str, LedgerType], Decimal] | None = None,
    contribution_months: tuple[date, ...] = (),
) -> InMemoryLedgerRepository:
    repository = InMemoryLedgerRepository(initial_balances=initial_balances)
    transactions: dict[str, LedgerTransaction] = {}
    for month in contribution_months:
        add_contributions(transactions, month)
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )
    return repository


def fy_months(start_year: int = FY_START) -> tuple[date, ...]:
    result = []
    current = date(start_year, 4, 1)
    last = date(start_year + 1, 2, 1)
    while current <= last:
        result.append(current)
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    return tuple(result)


def make_full_year_repository(
    *,
    skip_months: tuple[date, ...] = (),
    initial_balances: dict[tuple[str, LedgerType], Decimal] | None = None,
) -> InMemoryLedgerRepository:
    return make_repository(
        initial_balances=(
            dict(INITIAL_ZEROES)
            if initial_balances is None
            else initial_balances
        ),
        contribution_months=tuple(
            month for month in fy_months() if month not in skip_months
        ),
    )


def expected_interest_transaction_id(
    ledger_type: LedgerType, start_year: int = FY_START
) -> str:
    return (
        f"ANNUAL-INTEREST:{len(UAN)}:{UAN}:"
        f"{start_year}:{ledger_type.value}"
    )


def test_financial_year_boundaries_and_separate_ledger_formula() -> None:
    repository = make_full_year_repository()

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, 2025, Decimal("12")
    )

    assert result.financial_year_start == 2025
    assert result.financial_year_end == 2026
    assert result.credit_date == date(2026, 3, 31)
    assert [
        (item.ledger_type, item.balance_sum, item.interest_amount)
        for item in result.ledger_results
    ] == [
        (LedgerType.EMPLOYEE_EPF, Decimal("990"), Decimal("10")),
        (LedgerType.EMPLOYER_EPF, Decimal("1320"), Decimal("13")),
        (LedgerType.EPS, Decimal("1980"), Decimal("20")),
    ]


def test_employee_epf_and_vpf_are_included_once_in_combined_balance() -> None:
    repository = make_full_year_repository()

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    assert result.ledger_results[0].balance_sum == Decimal("990")
    april = repository.state.employee_snapshots[(UAN, date(2025, 4, 1))]
    assert april.employee_epf_credit == Decimal("10")
    assert april.vpf_credit == Decimal("5")
    assert april.closing_balance == Decimal("15")


def test_march_contribution_is_excluded_from_current_year_interest_base() -> None:
    repository = make_full_year_repository()
    transactions = dict(repository.state.transactions)
    add_contributions(
        transactions,
        date(2026, 3, 1),
        employee_epf=Decimal("1000"),
        vpf=Decimal("200"),
        employer_epf=Decimal("300"),
        eps=Decimal("400"),
    )
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    assert [item.balance_sum for item in result.ledger_results] == [
        Decimal("990"),
        Decimal("1320"),
        Decimal("1980"),
    ]
    march_employee = repository.state.employee_snapshots[
        (UAN, date(2026, 3, 1))
    ]
    assert march_employee.employee_epf_credit == Decimal("1000")
    assert march_employee.vpf_credit == Decimal("200")
    assert march_employee.interest_credit == Decimal("10")


def test_transaction_free_month_carries_forward_previous_known_balance() -> None:
    repository = make_full_year_repository(
        skip_months=(date(2025, 8, 1),)
    )

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    august = repository.state.employee_snapshots[(UAN, date(2025, 8, 1))]
    assert august.employee_epf_credit == Decimal("0")
    assert august.vpf_credit == Decimal("0")
    assert august.opening_balance == Decimal("60")
    assert august.closing_balance == Decimal("60")
    assert result.ledger_results[0].balance_sum == Decimal("885")


def test_missing_opening_balance_is_not_treated_as_zero() -> None:
    repository = make_repository(
        contribution_months=(date(2025, 4, 1), date(2025, 10, 1))
    )
    previous_state = repository.state

    with pytest.raises(
        AnnualInterestCalculationError, match="no known opening balance"
    ):
        AnnualInterestService(repository).calculate_and_post(
            UAN, FY_START, Decimal("8.25")
        )

    assert repository.state is previous_state


@pytest.mark.parametrize(
    ("uan", "financial_year_start", "error"),
    [
        (" ", FY_START, ValueError),
        (123, FY_START, TypeError),
        (UAN, True, TypeError),
        (UAN, 0, ValueError),
        (UAN, 9999, ValueError),
    ],
)
def test_invalid_uan_or_financial_year_is_rejected(
    uan: str | int, financial_year_start: int, error: type[Exception]
) -> None:
    repository = make_full_year_repository()
    previous_state = repository.state

    with pytest.raises(error):
        AnnualInterestService(repository).calculate_and_post(
            uan, financial_year_start, Decimal("8")  # type: ignore[arg-type]
        )

    assert repository.state is previous_state


class IncompleteHistoryRepository(InMemoryLedgerRepository):
    def build_snapshots(self, transactions):
        snapshots = list(super().build_snapshots(transactions))
        snapshots[0].pop((UAN, date(2025, 5, 1)), None)
        return tuple(snapshots)


def test_incomplete_history_with_transaction_month_is_rejected() -> None:
    repository = IncompleteHistoryRepository(
        initial_balances=INITIAL_ZEROES,
    )
    transactions: dict[str, LedgerTransaction] = {}
    add_contributions(transactions, date(2025, 4, 1))
    add_contributions(transactions, date(2025, 5, 1))
    employee, employer, eps = InMemoryLedgerRepository(
        initial_balances=INITIAL_ZEROES
    ).build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )
    previous_state = repository.state

    with pytest.raises(AnnualInterestCalculationError):
        AnnualInterestService(repository).calculate_and_post(
            UAN, FY_START, Decimal("8")
        )

    assert repository.state is previous_state


def test_withdrawals_reduce_the_month_end_balances_used_for_interest() -> None:
    repository = make_full_year_repository()
    transactions = dict(repository.state.transactions)
    for ledger_type, amount in (
        (LedgerType.EMPLOYEE_EPF, Decimal("50")),
        (LedgerType.EMPLOYER_EPF, Decimal("0")),
    ):
        transaction_id = f"WITHDRAW-{ledger_type.value}"
        transactions[transaction_id] = LedgerTransaction(
            transaction_id=transaction_id,
            uan=UAN,
            ledger_type=ledger_type,
            transaction_type=TransactionType.WITHDRAWAL_DEBIT,
            posting_date=date(2025, 7, 15),
            posting_month=date(2025, 7, 1),
            amount=amount,
        )
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    july = repository.state.employee_snapshots[(UAN, date(2025, 7, 1))]
    assert july.withdrawal_debit == Decimal("50")
    assert july.closing_balance == Decimal("10")
    assert result.ledger_results[0].balance_sum == Decimal("590")
    assert result.ledger_results[0].interest_amount == Decimal("6")


def test_interest_transactions_and_march_snapshots_use_march_31() -> None:
    repository = make_full_year_repository()

    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    for ledger_type in LedgerType:
        transaction = repository.state.transactions[
            expected_interest_transaction_id(ledger_type)
        ]
        assert transaction.transaction_type is TransactionType.INTEREST_CREDIT
        assert transaction.posting_date == date(2026, 3, 31)
        assert transaction.posting_month == date(2026, 3, 1)
        assert transaction.source_wage_month is None
    assert repository.state.employee_snapshots[
        (UAN, date(2026, 3, 1))
    ].interest_credit == Decimal("10")
    assert repository.state.employer_snapshots[
        (UAN, date(2026, 3, 1))
    ].interest_credit == Decimal("13")
    assert repository.state.eps_snapshots[
        (UAN, date(2026, 3, 1))
    ].interest_credit == Decimal("20")


def test_following_april_opens_with_prior_march_interest_once() -> None:
    repository = make_full_year_repository()
    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )
    transactions = dict(repository.state.transactions)
    add_contributions(transactions, date(2026, 4, 1))
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )

    march = repository.state.employee_snapshots[(UAN, date(2026, 3, 1))]
    april = repository.state.employee_snapshots[(UAN, date(2026, 4, 1))]
    assert march.interest_credit == Decimal("10")
    assert april.opening_balance == march.closing_balance
    assert april.employee_epf_credit == Decimal("10")
    assert april.vpf_credit == Decimal("5")
    assert april.closing_balance == march.closing_balance + Decimal("15")


def test_march_wage_contribution_posted_in_april_affects_following_fy() -> None:
    repository = make_full_year_repository()
    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )
    transactions = dict(repository.state.transactions)
    add_contributions(transactions, date(2026, 4, 1))
    add_contributions(transactions, date(2027, 2, 1))
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, 2026, Decimal("12")
    )

    expected_employee_sum = sum(
        (
            repository.state.employee_snapshots[(UAN, month)].closing_balance
            for month in fy_months(2026)
        ),
        Decimal("0"),
    )
    assert repository.state.employee_snapshots[
        (UAN, date(2026, 4, 1))
    ].employee_epf_credit == Decimal("10")
    assert result.ledger_results[0].balance_sum == expected_employee_sum
    assert result.credit_date == date(2027, 3, 31)


@pytest.mark.parametrize(
    ("rate", "error"),
    [
        (8.25, TypeError),
        (Decimal("NaN"), ValueError),
        (Decimal("Infinity"), ValueError),
        (Decimal("-0.01"), ValueError),
    ],
)
def test_invalid_rates_are_rejected_without_state_changes(
    rate: Decimal | float, error: type[Exception]
) -> None:
    repository = make_full_year_repository()
    previous_state = repository.state

    with pytest.raises(error):
        AnnualInterestService(repository).calculate_and_post(UAN, FY_START, rate)  # type: ignore[arg-type]

    assert repository.state is previous_state


def test_round_half_up_is_applied_independently_per_ledger() -> None:
    initial_balances = {
        (UAN, LedgerType.EMPLOYEE_EPF): Decimal("50"),
        (UAN, LedgerType.EMPLOYER_EPF): Decimal("50"),
        (UAN, LedgerType.EPS): Decimal("50"),
    }
    repository = make_repository(initial_balances=initial_balances)

    result = AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    assert [item.balance_sum for item in result.ledger_results] == [
        Decimal("550"),
        Decimal("550"),
        Decimal("550"),
    ]
    assert [item.interest_amount for item in result.ledger_results] == [
        Decimal("6"),
        Decimal("6"),
        Decimal("6"),
    ]


def test_reprocessing_same_financial_year_is_idempotent() -> None:
    repository = make_full_year_repository()
    service = AnnualInterestService(repository)
    first = service.calculate_and_post(UAN, FY_START, Decimal("12"))
    committed_state = repository.state

    retry = service.calculate_and_post(UAN, FY_START, Decimal("12"))

    assert first.already_posted is False
    assert retry.already_posted is True
    assert retry.is_idempotent_retry is True
    assert repository.state is committed_state
    assert sum(
        transaction.transaction_type is TransactionType.INTEREST_CREDIT
        for transaction in repository.state.transactions.values()
    ) == 3


def test_annual_interest_rebuild_preserves_member_wage_history() -> None:
    repository = make_full_year_repository()
    wage_record = MemberWageRecord(
        uan=UAN,
        wage_month=date(2025, 1, 1),
        basic_plus_da=Decimal("1200"),
        source_record_id="ECR-WAGE-ROW",
    )
    repository.state = replace(
        repository.state,
        wage_records={wage_record.source_record_id: wage_record},
    )

    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    assert repository.state.wage_records == {
        "ECR-WAGE-ROW": wage_record,
    }


def test_annual_interest_rebuild_preserves_withdrawal_state_and_wage_history() -> None:
    repository = make_full_year_repository()
    member = Member(
        uan=UAN,
        name="Asha Kumar",
        date_of_birth=date(1970, 6, 15),
        joining_date=date(2010, 1, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-001",
    )
    pending_claim = WithdrawalClaim(
        claim_id="CLAIM-PAID",
        uan=UAN,
        category=WithdrawalCategory.PRE_RETIREMENT,
        claim_date=date(2025, 4, 15),
        effective_withdrawal_date=date(2025, 4, 15),
        requested_amount=Decimal("10"),
        status=WithdrawalClaimStatus.PENDING,
    )
    assessment = WithdrawalEligibilityService(repository).assess(
        member, pending_claim
    )
    assert assessment.approved_amount == Decimal("10")
    paid_claim = replace(pending_claim, status=WithdrawalClaimStatus.PAID)
    wage_record = MemberWageRecord(
        uan=UAN,
        wage_month=date(2025, 1, 1),
        basic_plus_da=Decimal("1200.125"),
        source_record_id="ECR-WAGE-ROW",
    )
    claim_history_complete = {UAN: True}
    repository.state = replace(
        repository.state,
        wage_records={wage_record.source_record_id: wage_record},
        withdrawal_claims={paid_claim.claim_id: paid_claim},
        withdrawal_assessments={paid_claim.claim_id: assessment},
        withdrawal_claim_history_complete=claim_history_complete,
    )

    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    assert repository.state.withdrawal_claims == {
        paid_claim.claim_id: paid_claim,
    }
    assert repository.state.withdrawal_assessments == {
        paid_claim.claim_id: assessment,
    }
    assert repository.state.withdrawal_claim_history_complete == (
        claim_history_complete
    )
    assert repository.state.wage_records == {
        wage_record.source_record_id: wage_record,
    }


def test_conflicting_existing_interest_transaction_is_rejected() -> None:
    repository = make_full_year_repository()
    service = AnnualInterestService(repository)
    service.calculate_and_post(UAN, FY_START, Decimal("12"))
    transaction_id = expected_interest_transaction_id(LedgerType.EMPLOYEE_EPF)
    transactions = dict(repository.state.transactions)
    transactions[transaction_id] = replace(
        transactions[transaction_id], amount=Decimal("11")
    )
    repository.state = replace(repository.state, transactions=transactions)
    previous_state = repository.state

    with pytest.raises(AnnualInterestConflictError, match="different data"):
        service.calculate_and_post(UAN, FY_START, Decimal("12"))

    assert repository.state is previous_state


def test_partial_existing_interest_transactions_are_rejected() -> None:
    repository = make_full_year_repository()
    service = AnnualInterestService(repository)
    service.calculate_and_post(UAN, FY_START, Decimal("12"))
    employee_id = expected_interest_transaction_id(LedgerType.EMPLOYEE_EPF)
    transactions = {
        employee_id: repository.state.transactions[employee_id],
        **{
            key: value
            for key, value in repository.state.transactions.items()
            if value.transaction_type is not TransactionType.INTEREST_CREDIT
        },
    }
    repository.state = replace(repository.state, transactions=transactions)
    previous_state = repository.state

    with pytest.raises(AnnualInterestIntegrityError, match="only some"):
        service.calculate_and_post(UAN, FY_START, Decimal("12"))

    assert repository.state is previous_state


def test_negative_resulting_interest_is_rejected_without_state_changes() -> None:
    initial_balances = {
        (UAN, LedgerType.EMPLOYEE_EPF): Decimal("-1"),
        (UAN, LedgerType.EMPLOYER_EPF): Decimal("0"),
        (UAN, LedgerType.EPS): Decimal("0"),
    }
    repository = make_repository(initial_balances=initial_balances)
    previous_state = repository.state

    with pytest.raises(AnnualInterestCalculationError, match="negative"):
        AnnualInterestService(repository).calculate_and_post(
            UAN, FY_START, Decimal("12")
        )

    assert repository.state is previous_state
    assert repository.state.transactions == {}


class FailsDuringStagedRebuildRepository(InMemoryLedgerRepository):
    def __init__(self) -> None:
        super().__init__(initial_balances=INITIAL_ZEROES)
        self.build_calls = 0

    def build_snapshots(self, transactions):
        self.build_calls += 1
        if self.build_calls == 2:
            raise RuntimeError("staged snapshot rebuild failed")
        return super().build_snapshots(transactions)


def test_staged_rebuild_failure_leaves_every_repository_map_unchanged() -> None:
    repository = FailsDuringStagedRebuildRepository()
    transactions: dict[str, LedgerTransaction] = {}
    for month in fy_months():
        add_contributions(transactions, month)
    employee, employer, eps = InMemoryLedgerRepository(
        initial_balances=INITIAL_ZEROES
    ).build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )
    repository.build_calls = 0
    previous_state = repository.state
    previous_maps = (
        previous_state.transactions,
        previous_state.employee_snapshots,
        previous_state.employer_snapshots,
        previous_state.eps_snapshots,
    )

    with pytest.raises(RuntimeError, match="staged snapshot rebuild failed"):
        AnnualInterestService(repository).calculate_and_post(
            UAN, FY_START, Decimal("12")
        )

    assert repository.state is previous_state
    assert (
        repository.state.transactions,
        repository.state.employee_snapshots,
        repository.state.employer_snapshots,
        repository.state.eps_snapshots,
    ) == previous_maps


def test_existing_frozen_snapshots_are_not_mutated() -> None:
    repository = make_full_year_repository()
    old_snapshot = repository.state.employee_snapshots[
        (UAN, date(2025, 4, 1))
    ]

    AnnualInterestService(repository).calculate_and_post(
        UAN, FY_START, Decimal("12")
    )

    new_snapshot = repository.state.employee_snapshots[
        (UAN, date(2025, 4, 1))
    ]
    assert old_snapshot.closing_balance == Decimal("15")
    assert new_snapshot is not old_snapshot
    with pytest.raises(FrozenInstanceError):
        old_snapshot.closing_balance = Decimal("999")  # type: ignore[misc]

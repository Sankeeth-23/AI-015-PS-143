from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.services.annual_interest_service import (
    AnnualInterestResult,
    AnnualInterestService,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
    TaxableInterestConflictError,
    TaxableInterestIncompleteError,
    TaxableInterestService,
    TaxableInterestUnsupportedError,
)


UAN = "001234567890"
ZERO_BALANCES = {
    (UAN, LedgerType.EMPLOYEE_EPF): Decimal("0"),
    (UAN, LedgerType.EMPLOYER_EPF): Decimal("0"),
    (UAN, LedgerType.EPS): Decimal("0"),
}


def previous_month(month: date) -> date:
    if month.month == 1:
        return date(month.year - 1, 12, 1)
    return date(month.year, month.month - 1, 1)


def transaction(
    transaction_id: str,
    transaction_type: TransactionType,
    amount: Decimal,
    posting_month: date,
) -> LedgerTransaction:
    ledger_type = {
        TransactionType.EMPLOYEE_EPF_CREDIT: LedgerType.EMPLOYEE_EPF,
        TransactionType.VPF_CREDIT: LedgerType.EMPLOYEE_EPF,
        TransactionType.EMPLOYER_EPF_CREDIT: LedgerType.EMPLOYER_EPF,
        TransactionType.EPS_CREDIT: LedgerType.EPS,
    }[transaction_type]
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=UAN,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_month,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=previous_month(posting_month),
    )


def make_repository(
    transactions: tuple[LedgerTransaction, ...],
    *,
    initial_balances: dict[tuple[str, LedgerType], Decimal] | None = None,
) -> InMemoryLedgerRepository:
    repository = InMemoryLedgerRepository(
        initial_balances=(
            dict(ZERO_BALANCES) if initial_balances is None else initial_balances
        )
    )
    transaction_map = {
        item.transaction_id: item for item in transactions
    }
    snapshots = repository.build_snapshots(transaction_map)
    repository.state = replace(
        repository.state,
        transactions=transaction_map,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    return repository


def run_br06(
    repository: InMemoryLedgerRepository,
    financial_year_start: int,
    annual_rate: Decimal = Decimal("12"),
) -> AnnualInterestResult:
    return AnnualInterestService(repository).calculate_and_post(
        UAN, financial_year_start, annual_rate
    )


def post_employee(
    posting_month: date,
    amount: Decimal,
    transaction_type: TransactionType = TransactionType.EMPLOYEE_EPF_CREDIT,
    *,
    transaction_id: str | None = None,
) -> LedgerTransaction:
    return transaction(
        transaction_id
        or f"{posting_month.isoformat()}-{transaction_type.value}",
        transaction_type,
        amount,
        posting_month,
    )


def test_fy_2020_21_is_not_applicable() -> None:
    service = TaxableInterestService(make_repository(()))

    record = service.calculate_and_record(UAN, 2020)

    assert record.applicable is False
    assert record.financial_year_start == 2020
    assert record.financial_year_end == 2021
    assert record.taxable_interest == Decimal("0")
    assert service.tax_repository.state.records == {}


def test_fy_2021_22_is_applicable() -> None:
    repository = make_repository(
        (
            post_employee(
                date(2021, 4, 1),
                Decimal("100"),
            ),
        )
    )
    br06_result = run_br06(repository, 2021)

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.applicable is True
    assert record.financial_year_start == 2021
    assert record.threshold == Decimal("500000")


@pytest.mark.parametrize(
    ("threshold", "employer_type"),
    [
        (Decimal("250000"), TransactionType.EMPLOYER_EPF_CREDIT),
        (Decimal("250000"), TransactionType.EPS_CREDIT),
        (Decimal("500000"), None),
    ],
)
def test_threshold_selection_and_equality(
    threshold: Decimal,
    employer_type: TransactionType | None,
) -> None:
    transactions = [
        post_employee(date(2021, 4, 1), threshold)
    ]
    if employer_type is not None:
        transactions.append(
            transaction(
                f"EMPLOYER-{employer_type.value}",
                employer_type,
                Decimal("1"),
                date(2021, 4, 1),
            )
        )
    repository = make_repository(tuple(transactions))
    br06_result = run_br06(repository, 2021)

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.threshold == threshold
    assert record.excess_contribution_total == Decimal("0")


@pytest.mark.parametrize(
    ("threshold", "employer_type"),
    [
        (Decimal("250000"), TransactionType.EMPLOYER_EPF_CREDIT),
        (Decimal("250000"), TransactionType.EPS_CREDIT),
        (Decimal("500000"), None),
    ],
)
def test_one_rupee_above_each_threshold_is_excess(
    threshold: Decimal, employer_type: TransactionType | None
) -> None:
    transactions = [
        post_employee(date(2021, 4, 1), threshold + Decimal("1"))
    ]
    if employer_type is not None:
        transactions.append(
            transaction(
                f"EMPLOYER-{employer_type.value}",
                employer_type,
                Decimal("1"),
                date(2021, 4, 1),
            )
        )
    repository = make_repository(tuple(transactions))
    br06_result = run_br06(repository, 2021)

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.threshold == threshold
    assert record.excess_contribution_total == Decimal("1")
    assert record.allocations[-1].excess_amount == Decimal("1")


def test_employee_epf_and_vpf_contributions_are_combined() -> None:
    repository = make_repository(
        (
            post_employee(
                date(2021, 4, 1),
                Decimal("300000"),
                TransactionType.EMPLOYEE_EPF_CREDIT,
                transaction_id="employee-epf",
            ),
            post_employee(
                date(2021, 5, 1),
                Decimal("200001"),
                TransactionType.VPF_CREDIT,
                transaction_id="employee-vpf",
            ),
        )
    )
    br06_result = run_br06(repository, 2021)

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.employee_contribution_total == Decimal("500001")
    assert record.threshold == Decimal("500000")
    assert record.excess_contribution_total == Decimal("1")
    assert {item.transaction_type for item in record.allocations} == {
        TransactionType.EMPLOYEE_EPF_CREDIT,
        TransactionType.VPF_CREDIT,
    }


def test_multiple_contributions_are_allocated_chronologically() -> None:
    repository = make_repository(
        (
            post_employee(
                date(2021, 4, 1),
                Decimal("200000"),
                transaction_id="first",
            ),
            post_employee(
                date(2021, 7, 1),
                Decimal("30000"),
                transaction_id="second",
            ),
            post_employee(
                date(2021, 7, 1),
                Decimal("30000"),
                TransactionType.VPF_CREDIT,
                transaction_id="third",
            ),
            transaction(
                "employer-epf",
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021)

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    allocations = {item.transaction_id: item for item in record.allocations}
    assert allocations["first"].covered_amount == Decimal("200000")
    assert allocations["second"].covered_amount == Decimal("30000")
    assert allocations["third"].covered_amount == Decimal("20000")
    assert allocations["third"].excess_amount == Decimal("10000")
    assert record.allocations[-1].source_wage_month == date(2021, 6, 1)


def test_contributions_are_grouped_by_posting_month_across_fy_boundary() -> None:
    march_contribution = post_employee(
        date(2025, 3, 1), Decimal("250000"), transaction_id="march-row"
    )
    april_contribution = post_employee(
        date(2025, 4, 1), Decimal("100000"), transaction_id="april-row"
    )
    repository = make_repository((march_contribution, april_contribution))
    tax_repository = InMemoryTaxableInterestRepository()
    fy_2024 = run_br06(repository, 2024)
    first = TaxableInterestService(repository, tax_repository).calculate_and_record(
        UAN, 2024, fy_2024
    )
    fy_2025 = run_br06(repository, 2025)

    second = TaxableInterestService(repository, tax_repository).calculate_and_record(
        UAN, 2025, fy_2025
    )

    assert first.employee_contribution_total == Decimal("250000")
    assert first.allocations[0].transaction_id == "march-row"
    assert second.employee_contribution_total == Decimal("100000")
    assert second.allocations[0].transaction_id == "april-row"


def test_only_excess_balance_interest_is_taxable_and_reconciles_to_br06() -> None:
    repository = make_repository(
        (
            post_employee(date(2021, 4, 1), Decimal("250100")),
            transaction(
                "employer-epf",
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021, Decimal("12"))

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.excess_contribution_total == Decimal("100")
    assert record.excess_balance_sum == Decimal("1100")
    assert record.taxable_interest == Decimal("11")
    assert record.non_taxable_interest == (
        record.br06_employee_interest - Decimal("11")
    )
    assert (
        record.taxable_interest + record.non_taxable_interest
        == record.br06_employee_interest
    )
    assert record.taxable_interest < record.br06_employee_interest


def test_decimal_precision_and_round_half_up() -> None:
    repository = make_repository(
        (
            post_employee(date(2021, 4, 1), Decimal("250250")),
            transaction(
                "employer-eps",
                TransactionType.EPS_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021, Decimal("12"))

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.excess_balance_sum == Decimal("2750")
    assert record.excess_balance_sum * Decimal("12") / Decimal("1200") == Decimal(
        "27.5"
    )
    assert record.taxable_interest == Decimal("28")
    assert record.non_taxable_interest + record.taxable_interest == (
        record.br06_employee_interest
    )


def test_tax_classification_does_not_create_another_ledger_interest_credit() -> None:
    repository = make_repository(
        (
            post_employee(date(2021, 4, 1), Decimal("250100")),
            transaction(
                "employer",
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021)
    original_transaction_count = len(repository.state.transactions)

    TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert len(repository.state.transactions) == original_transaction_count
    assert sum(
        item.transaction_type is TransactionType.INTEREST_CREDIT
        and item.ledger_type is LedgerType.EMPLOYEE_EPF
        for item in repository.state.transactions.values()
    ) == 1


def test_idempotent_retry_returns_existing_record_without_mutation() -> None:
    repository = make_repository(
        (post_employee(date(2021, 4, 1), Decimal("250100")),)
    )
    br06_result = run_br06(repository, 2021)
    tax_repository = InMemoryTaxableInterestRepository()
    service = TaxableInterestService(repository, tax_repository)
    first = service.calculate_and_record(UAN, 2021, br06_result)
    state_after_first = tax_repository.state

    retry = service.calculate_and_record(UAN, 2021, br06_result)

    assert first.already_processed is False
    assert retry.already_processed is True
    assert retry == replace(first, already_processed=True)
    assert tax_repository.state is state_after_first


def test_conflicting_recalculation_is_not_silently_overwritten() -> None:
    repository = make_repository(
        (post_employee(date(2021, 4, 1), Decimal("250100")),)
    )
    br06_result = run_br06(repository, 2021)
    tax_repository = InMemoryTaxableInterestRepository()
    service = TaxableInterestService(repository, tax_repository)
    service.calculate_and_record(UAN, 2021, br06_result)
    previous_state = tax_repository.state
    changed_result = replace(
        br06_result,
        annual_interest_rate=(
            br06_result.annual_interest_rate + Decimal("0.0000000001")
        ),
    )

    with pytest.raises(TaxableInterestConflictError, match="conflicts"):
        service.calculate_and_record(UAN, 2021, changed_result)

    assert tax_repository.state is previous_state


def test_withdrawal_allocation_is_rejected_as_unresolved() -> None:
    employee_contribution = post_employee(date(2021, 4, 1), Decimal("250100"))
    withdrawal = LedgerTransaction(
        transaction_id="withdrawal",
        uan=UAN,
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.WITHDRAWAL_DEBIT,
        posting_date=date(2021, 7, 15),
        posting_month=date(2021, 7, 1),
        amount=Decimal("10"),
    )
    repository = make_repository((employee_contribution, withdrawal))
    br06_result = run_br06(repository, 2021)
    previous_state = repository.state

    with pytest.raises(TaxableInterestUnsupportedError, match="withdrawal allocation"):
        TaxableInterestService(repository).calculate_and_record(
            UAN, 2021, br06_result
        )

    assert repository.state is previous_state


def test_historical_opening_balance_without_tax_history_is_incomplete() -> None:
    employee_contribution = post_employee(date(2021, 4, 1), Decimal("100"))
    initial_balances = dict(ZERO_BALANCES)
    initial_balances[(UAN, LedgerType.EMPLOYEE_EPF)] = Decimal("1000")
    repository = make_repository(
        (employee_contribution,), initial_balances=initial_balances
    )
    br06_result = run_br06(repository, 2021)
    tax_repository = InMemoryTaxableInterestRepository()
    previous_state = tax_repository.state

    with pytest.raises(TaxableInterestIncompleteError, match="historical"):
        TaxableInterestService(repository, tax_repository).calculate_and_record(
            UAN, 2021, br06_result
        )

    assert tax_repository.state is previous_state


def test_future_year_rejects_taxable_interest_compounding_without_policy() -> None:
    previous_year_transactions = (
        post_employee(date(2021, 4, 1), Decimal("600000")),
    )
    repository = make_repository(previous_year_transactions)
    tax_repository = InMemoryTaxableInterestRepository()
    fy_2021 = run_br06(repository, 2021)
    TaxableInterestService(repository, tax_repository).calculate_and_record(
        UAN, 2021, fy_2021
    )
    next_year_contribution = post_employee(
        date(2022, 4, 1), Decimal("100"), transaction_id="next-year"
    )
    transactions = dict(repository.state.transactions)
    transactions[next_year_contribution.transaction_id] = next_year_contribution
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    fy_2022 = run_br06(repository, 2022)

    with pytest.raises(TaxableInterestUnsupportedError, match="previously taxable"):
        TaxableInterestService(repository, tax_repository).calculate_and_record(
            UAN, 2022, fy_2022
        )


def test_result_preserves_br06_rate_basis_and_interest_transaction_reference() -> None:
    repository = make_repository(
        (
            post_employee(date(2021, 4, 1), Decimal("250100")),
            transaction(
                "employer",
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021, Decimal("8.25"))

    record = TaxableInterestService(repository).calculate_and_record(
        UAN, 2021, br06_result
    )

    assert record.annual_interest_rate == Decimal("8.25")
    assert record.br06_employee_balance_sum == br06_result.ledger_results[0].balance_sum
    assert record.br06_interest_transaction_id in repository.state.transactions
    assert record.allocations[0].transaction_id == "2021-04-01-EMPLOYEE_EPF_CREDIT"


def test_unverified_br06_interest_is_rejected_before_tax_classification() -> None:
    repository = make_repository(
        (
            post_employee(date(2021, 4, 1), Decimal("250100")),
            transaction(
                "employer",
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("1"),
                date(2021, 4, 1),
            ),
        )
    )
    br06_result = run_br06(repository, 2021)
    employee_result = next(
        item
        for item in br06_result.ledger_results
        if item.ledger_type is LedgerType.EMPLOYEE_EPF
    )
    tiny_br06 = replace(
        br06_result,
        ledger_results=tuple(
            replace(item, interest_amount=Decimal("0"))
            if item.ledger_type is LedgerType.EMPLOYEE_EPF
            else item
            for item in br06_result.ledger_results
        ),
    )
    assert employee_result.interest_amount > Decimal("0")

    with pytest.raises(TaxableInterestIncompleteError, match="does not match"):
        TaxableInterestService(repository).calculate_and_record(
            UAN, 2021, tiny_br06
        )

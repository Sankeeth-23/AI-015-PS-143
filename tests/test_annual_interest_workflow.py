from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member_wage_record import MemberWageRecord
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.services.annual_interest_workflow import (
    AnnualInterestWorkflow,
    AnnualInterestWorkflowError,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository


FY_START = 2025
RATE = Decimal("12")
LEDGER_CREDITS = (
    (LedgerType.EMPLOYEE_EPF, TransactionType.EMPLOYEE_EPF_CREDIT),
    (LedgerType.EMPLOYER_EPF, TransactionType.EMPLOYER_EPF_CREDIT),
    (LedgerType.EPS, TransactionType.EPS_CREDIT),
)


def _repository(
    members: tuple[str, ...] = ("UAN-1", "UAN-2"),
) -> InMemoryLedgerRepository:
    initial_balances = {
        (uan, ledger_type): Decimal("0")
        for uan in members
        for ledger_type in LedgerType
    }
    repository = InMemoryLedgerRepository(initial_balances=initial_balances)
    transactions = {}
    for uan in members:
        for ledger_type, transaction_type in LEDGER_CREDITS:
            transaction_id = f"{uan}-{transaction_type.value}"
            transactions[transaction_id] = LedgerTransaction(
                transaction_id=transaction_id,
                uan=uan,
                ledger_type=ledger_type,
                transaction_type=transaction_type,
                posting_date=date(2025, 4, 1),
                posting_month=date(2025, 4, 1),
                amount=Decimal("100"),
                source_wage_month=date(2025, 3, 1),
            )
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    return repository


def test_processes_all_three_ledgers_for_multiple_members() -> None:
    repository = _repository()

    result = AnnualInterestWorkflow(repository).process(
        ("UAN-1", "UAN-2"),
        financial_year_start=FY_START,
        annual_interest_rate=RATE,
    )

    assert result.financial_year_start == 2025
    assert result.annual_interest_rate == Decimal("12")
    assert [item.uan for item in result.member_results] == ["UAN-1", "UAN-2"]
    assert all(len(item.ledger_results) == 3 for item in result.member_results)
    assert all(
        item.credit_date == date(2026, 3, 31)
        for item in result.member_results
    )
    credits = [
        transaction
        for transaction in repository.state.transactions.values()
        if transaction.transaction_type is TransactionType.INTEREST_CREDIT
    ]
    assert len(credits) == 6
    assert {
        (transaction.uan, transaction.ledger_type)
        for transaction in credits
    } == {
        (uan, ledger_type)
        for uan in ("UAN-1", "UAN-2")
        for ledger_type in LedgerType
    }


def test_explicit_financial_year_and_rate_control_credit_ids_and_date() -> None:
    repository = _repository(("UAN-1",))

    result = AnnualInterestWorkflow(repository).process(
        ("UAN-1",),
        financial_year_start=2024,
        annual_interest_rate=Decimal("8.25"),
    )

    assert result.member_results[0].financial_year_start == 2024
    assert result.member_results[0].annual_interest_rate == Decimal("8.25")
    assert result.member_results[0].credit_date == date(2025, 3, 31)
    assert all(
        transaction.posting_month == date(2025, 3, 1)
        for transaction in repository.state.transactions.values()
        if transaction.transaction_type is TransactionType.INTEREST_CREDIT
    )


def test_retry_is_idempotent_for_every_member_and_ledger() -> None:
    repository = _repository()
    workflow = AnnualInterestWorkflow(repository)
    first = workflow.process(
        ("UAN-1", "UAN-2"),
        financial_year_start=FY_START,
        annual_interest_rate=RATE,
    )
    committed_state = repository.state

    retry = workflow.process(
        ("UAN-1", "UAN-2"),
        financial_year_start=FY_START,
        annual_interest_rate=RATE,
    )

    assert all(not result.already_posted for result in first.member_results)
    assert all(result.already_posted for result in retry.member_results)
    assert repository.state is committed_state


def test_later_member_failure_leaves_entire_interest_batch_uncommitted() -> None:
    repository = _repository()
    previous_state = repository.state

    with pytest.raises(
        AnnualInterestWorkflowError,
        match="MISSING-OPENING.*no known opening balance",
    ):
        AnnualInterestWorkflow(repository).process(
            ("UAN-1", "MISSING-OPENING"),
            financial_year_start=FY_START,
            annual_interest_rate=RATE,
        )

    assert repository.state is previous_state
    assert not any(
        transaction.transaction_type is TransactionType.INTEREST_CREDIT
        for transaction in repository.state.transactions.values()
    )


def test_no_transactions_require_explicit_balances_for_all_ledgers() -> None:
    empty = InMemoryLedgerRepository()
    with pytest.raises(
        AnnualInterestWorkflowError,
        match="no known opening balance",
    ):
        AnnualInterestWorkflow(empty).process(
            ("UAN-EMPTY",),
            financial_year_start=FY_START,
            annual_interest_rate=RATE,
        )
    assert not empty.state.transactions

    known_zero_balances = InMemoryLedgerRepository(
        initial_balances={
            ("UAN-EMPTY", ledger_type): Decimal("0")
            for ledger_type in LedgerType
        }
    )
    result = AnnualInterestWorkflow(known_zero_balances).process(
        ("UAN-EMPTY",),
        financial_year_start=FY_START,
        annual_interest_rate=RATE,
    )
    assert len(result.member_results[0].ledger_results) == 3
    assert sum(
        transaction.transaction_type is TransactionType.INTEREST_CREDIT
        for transaction in known_zero_balances.state.transactions.values()
    ) == 3


def test_workflow_preserves_wage_and_withdrawal_metadata() -> None:
    repository = _repository(("UAN-1",))
    wage_record = MemberWageRecord(
        uan="UAN-1",
        wage_month=date(2025, 2, 1),
        basic_plus_da=Decimal("1200"),
        source_record_id="WAGE-1",
    )
    claim = WithdrawalClaim(
        claim_id="CLAIM-1",
        uan="UAN-1",
        category=WithdrawalCategory.ILLNESS,
        claim_date=date(2025, 4, 1),
        effective_withdrawal_date=date(2025, 4, 1),
        requested_amount=Decimal("10"),
        status=WithdrawalClaimStatus.PENDING,
    )
    repository.state = replace(
        repository.state,
        wage_records={"WAGE-1": wage_record},
        withdrawal_claims={"CLAIM-1": claim},
        withdrawal_claim_history_complete={"UAN-1": True},
    )

    AnnualInterestWorkflow(repository).process(
        ("UAN-1",),
        financial_year_start=FY_START,
        annual_interest_rate=RATE,
    )

    assert repository.state.wage_records == {"WAGE-1": wage_record}
    assert repository.state.withdrawal_claims == {"CLAIM-1": claim}
    assert repository.state.withdrawal_claim_history_complete == {
        "UAN-1": True
    }

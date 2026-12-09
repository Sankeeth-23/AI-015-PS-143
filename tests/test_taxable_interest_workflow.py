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
from src.models.withdrawal_assessment import (
    WithdrawalAssessment,
    WithdrawalAssessmentOutcome,
)
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.services.annual_interest_service import (
    AnnualInterestResult,
    AnnualInterestService,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
    TaxableInterestService,
)
from src.services.taxable_interest_workflow import (
    TaxableInterestWorkflow,
    TaxableInterestWorkflowError,
)


FY_START = 2021
RATE = Decimal("12")


def _transaction(
    uan: str,
    transaction_id: str,
    ledger_type: LedgerType,
    transaction_type: TransactionType,
    amount: Decimal,
    posting_month: date = date(2021, 4, 1),
) -> LedgerTransaction:
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=uan,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_month,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=date(
            posting_month.year if posting_month.month > 1 else posting_month.year - 1,
            posting_month.month - 1 if posting_month.month > 1 else 12,
            1,
        ),
    )


def _repository(
    *,
    employer_contributions: dict[str, Decimal] | None = None,
    include_withdrawal_for: str | None = None,
) -> InMemoryLedgerRepository:
    uans = ("UAN-EMPLOYER", "UAN-NO-EMPLOYER")
    employee_amounts = {
        "UAN-EMPLOYER": Decimal("250100"),
        "UAN-NO-EMPLOYER": Decimal("500100"),
    }
    employer_contributions = employer_contributions or {
        "UAN-EMPLOYER": Decimal("1")
    }
    initial_balances = {
        (uan, ledger_type): Decimal("0")
        for uan in uans
        for ledger_type in LedgerType
    }
    repository = InMemoryLedgerRepository(initial_balances=initial_balances)
    transactions = {}
    for uan, amount in employee_amounts.items():
        transaction = _transaction(
            uan,
            f"{uan}-EMPLOYEE",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.EMPLOYEE_EPF_CREDIT,
            amount,
        )
        transactions[transaction.transaction_id] = transaction
        employer_amount = employer_contributions.get(uan, Decimal("0"))
        if employer_amount:
            transaction = _transaction(
                uan,
                f"{uan}-EMPLOYER",
                LedgerType.EMPLOYER_EPF,
                TransactionType.EMPLOYER_EPF_CREDIT,
                employer_amount,
            )
            transactions[transaction.transaction_id] = transaction
    if include_withdrawal_for is not None:
        transaction = _transaction(
            include_withdrawal_for,
            f"{include_withdrawal_for}-WITHDRAWAL",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.WITHDRAWAL_DEBIT,
            Decimal("1"),
            date(2021, 7, 1),
        )
        transactions[transaction.transaction_id] = transaction
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    return repository


def _annual_results(
    repository: InMemoryLedgerRepository,
) -> dict[str, AnnualInterestResult]:
    service = AnnualInterestService(repository)
    return {
        uan: service.calculate_and_post(uan, FY_START, RATE)
        for uan in ("UAN-EMPLOYER", "UAN-NO-EMPLOYER")
    }


def _workflow(
    repository: InMemoryLedgerRepository,
    tax_repository: InMemoryTaxableInterestRepository | None = None,
) -> tuple[TaxableInterestWorkflow, InMemoryTaxableInterestRepository]:
    tax_repository = tax_repository or InMemoryTaxableInterestRepository()
    return (
        TaxableInterestWorkflow(repository, tax_repository),
        tax_repository,
    )


def test_processes_multiple_members_with_both_existing_thresholds() -> None:
    ledger_repository = _repository()
    annual_results = _annual_results(ledger_repository)
    workflow, tax_repository = _workflow(ledger_repository)

    result = workflow.process(
        ("UAN-EMPLOYER", "UAN-NO-EMPLOYER"),
        financial_year_start=FY_START,
        annual_interest_results=annual_results,
    )

    records = {record.uan: record for record in result.member_records}
    assert records["UAN-EMPLOYER"].threshold == Decimal("250000")
    assert records["UAN-EMPLOYER"].employer_contributions_exist is True
    assert records["UAN-EMPLOYER"].excess_contribution_total == Decimal("100")
    assert records["UAN-NO-EMPLOYER"].threshold == Decimal("500000")
    assert records["UAN-NO-EMPLOYER"].employer_contributions_exist is False
    assert records["UAN-NO-EMPLOYER"].excess_contribution_total == Decimal("100")
    assert set(tax_repository.state.records) == {
        ("UAN-EMPLOYER", FY_START),
        ("UAN-NO-EMPLOYER", FY_START),
    }


def test_identical_batch_retry_does_not_replace_tax_or_ledger_state() -> None:
    ledger_repository = _repository()
    annual_results = _annual_results(ledger_repository)
    workflow, tax_repository = _workflow(ledger_repository)
    workflow.process(
        ("UAN-EMPLOYER", "UAN-NO-EMPLOYER"),
        financial_year_start=FY_START,
        annual_interest_results=annual_results,
    )
    tax_state = tax_repository.state
    ledger_state = ledger_repository.state

    retry = workflow.process(
        ("UAN-EMPLOYER", "UAN-NO-EMPLOYER"),
        financial_year_start=FY_START,
        annual_interest_results=annual_results,
    )

    assert all(record.already_processed for record in retry.member_records)
    assert tax_repository.state is tax_state
    assert ledger_repository.state is ledger_state


def test_not_applicable_year_does_not_require_br06_results_or_replace_state() -> None:
    ledger_repository = _repository()
    tax_repository = InMemoryTaxableInterestRepository()
    workflow, _ = _workflow(ledger_repository, tax_repository)
    tax_state = tax_repository.state
    ledger_state = ledger_repository.state

    result = workflow.process(
        ("UAN-EMPLOYER",),
        financial_year_start=2020,
        annual_interest_results={},
    )

    assert result.member_records[0].applicable is False
    assert tax_repository.state is tax_state
    assert ledger_repository.state is ledger_state


def test_later_member_failure_leaves_tax_repository_entirely_unchanged() -> None:
    ledger_repository = _repository(include_withdrawal_for="UAN-NO-EMPLOYER")
    annual_results = _annual_results(ledger_repository)
    workflow, tax_repository = _workflow(ledger_repository)
    previous_tax_state = tax_repository.state
    previous_ledger_state = ledger_repository.state

    with pytest.raises(
        TaxableInterestWorkflowError,
        match="UAN-NO-EMPLOYER.*withdrawal allocation",
    ):
        workflow.process(
            ("UAN-EMPLOYER", "UAN-NO-EMPLOYER"),
            financial_year_start=FY_START,
            annual_interest_results=annual_results,
        )

    assert tax_repository.state is previous_tax_state
    assert tax_repository.state.records == {}
    assert ledger_repository.state is previous_ledger_state


def test_workflow_preserves_ledger_transactions_and_wage_history() -> None:
    ledger_repository = _repository()
    annual_results = _annual_results(ledger_repository)
    wage_record = MemberWageRecord(
        uan="UAN-EMPLOYER",
        wage_month=date(2021, 3, 1),
        basic_plus_da=Decimal("1000"),
        source_record_id="WAGE-1",
    )
    claim = WithdrawalClaim(
        claim_id="CLAIM-1",
        uan="UAN-EMPLOYER",
        category=WithdrawalCategory.ILLNESS,
        claim_date=date(2021, 5, 1),
        effective_withdrawal_date=date(2021, 5, 1),
        requested_amount=Decimal("10"),
        status=WithdrawalClaimStatus.PENDING,
    )
    assessment = WithdrawalAssessment(
        claim_id="CLAIM-1",
        uan="UAN-EMPLOYER",
        category=WithdrawalCategory.ILLNESS,
        outcome=WithdrawalAssessmentOutcome.INCOMPLETE,
        reason="Historical data is incomplete.",
        calculation_basis="test state preservation",
        rule_references=("BR-09",),
        claim_date=date(2021, 5, 1),
        effective_withdrawal_date=date(2021, 5, 1),
        posting_month=date(2021, 5, 1),
        membership_start_date=None,
        membership_duration_days=None,
        date_of_birth=None,
        age_as_of_date=None,
        age_years=None,
        historical_claim_counts=(),
        employee_epf_balance=Decimal("0"),
        employer_epf_balance=Decimal("0"),
        total_drawable_balance=Decimal("0"),
        category_ceiling=None,
        ceiling_components=(),
        requested_amount=Decimal("10"),
        available_balance=Decimal("0"),
        approved_amount=None,
        employee_debit=Decimal("0"),
        employer_debit=Decimal("0"),
        source_transaction_ids=(),
        audit_references=("test",),
    )
    ledger_repository.state = replace(
        ledger_repository.state,
        wage_records={"WAGE-1": wage_record},
        withdrawal_claims={"CLAIM-1": claim},
        withdrawal_assessments={"CLAIM-1": assessment},
        withdrawal_claim_history_complete={"UAN-EMPLOYER": True},
    )
    ledger_state = ledger_repository.state
    transactions = dict(ledger_state.transactions)
    workflow, _ = _workflow(ledger_repository)

    workflow.process(
        ("UAN-EMPLOYER",),
        financial_year_start=FY_START,
        annual_interest_results=annual_results,
    )

    assert ledger_repository.state is ledger_state
    assert ledger_repository.state.transactions == transactions
    assert ledger_repository.state.wage_records == {"WAGE-1": wage_record}
    assert ledger_repository.state.withdrawal_claims == {"CLAIM-1": claim}
    assert ledger_repository.state.withdrawal_assessments == {
        "CLAIM-1": assessment
    }
    assert ledger_repository.state.withdrawal_claim_history_complete == {
        "UAN-EMPLOYER": True
    }


def test_missing_br06_result_fails_without_partial_tax_records() -> None:
    ledger_repository = _repository()
    annual_results = _annual_results(ledger_repository)
    workflow, tax_repository = _workflow(ledger_repository)
    previous_state = tax_repository.state

    with pytest.raises(
        TaxableInterestWorkflowError,
        match="UAN-NO-EMPLOYER.*AnnualInterestResult",
    ):
        workflow.process(
            ("UAN-EMPLOYER", "UAN-NO-EMPLOYER"),
            financial_year_start=FY_START,
            annual_interest_results={
                "UAN-EMPLOYER": annual_results["UAN-EMPLOYER"]
            },
        )

    assert tax_repository.state is previous_state
    assert tax_repository.state.records == {}


def test_tax_service_retains_vpf_allocation_in_workflow_result() -> None:
    ledger_repository = _repository()
    transactions = dict(ledger_repository.state.transactions)
    vpf = _transaction(
        "UAN-EMPLOYER",
        "UAN-EMPLOYER-VPF",
        LedgerType.EMPLOYEE_EPF,
        TransactionType.VPF_CREDIT,
        Decimal("25"),
    )
    transactions[vpf.transaction_id] = vpf
    snapshots = ledger_repository.build_snapshots(transactions)
    ledger_repository.state = replace(
        ledger_repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    annual_results = _annual_results(ledger_repository)
    workflow, _ = _workflow(ledger_repository)

    result = workflow.process(
        ("UAN-EMPLOYER",),
        financial_year_start=FY_START,
        annual_interest_results=annual_results,
    )

    record = result.member_records[0]
    assert record.employee_contribution_total == Decimal("250125")
    assert any(
        allocation.transaction_type is TransactionType.VPF_CREDIT
        for allocation in record.allocations
    )

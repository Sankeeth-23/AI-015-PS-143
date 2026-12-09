from dataclasses import replace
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
from src.models.withdrawal_assessment import WithdrawalAssessmentOutcome
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
)
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
)
from src.services.withdrawal_service import (
    WithdrawalClaimConflictError,
    WithdrawalNotEligibleError,
)
from src.services.withdrawal_workflow import (
    WithdrawalRequest,
    WithdrawalWorkflow,
    WithdrawalWorkflowError,
)


ZERO = Decimal("0")
UAN_1 = "UAN-1"
UAN_2 = "UAN-2"


def _member(uan: str) -> Member:
    return Member(
        uan=uan,
        name=f"Member {uan}",
        date_of_birth=date(1960, 1, 1),
        joining_date=date(2000, 1, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-1",
    )


def _claim(
    claim_id: str,
    uan: str,
    amount: Decimal = Decimal("100"),
    *,
    category: WithdrawalCategory = WithdrawalCategory.PRE_RETIREMENT,
    effective_date: date = date(2025, 6, 20),
    claim_date: date = date(2025, 6, 15),
    status: WithdrawalClaimStatus = WithdrawalClaimStatus.PENDING,
) -> WithdrawalClaim:
    return WithdrawalClaim(
        claim_id=claim_id,
        uan=uan,
        category=category,
        claim_date=claim_date,
        effective_withdrawal_date=effective_date,
        requested_amount=amount,
        status=status,
    )


def _repository(
    *,
    employee: Decimal = Decimal("1000"),
    employer: Decimal = Decimal("500"),
    eps: Decimal = Decimal("900000"),
    members: tuple[str, ...] = (UAN_1, UAN_2),
) -> InMemoryLedgerRepository:
    initial = {
        (uan, ledger_type): amount
        for uan in members
        for ledger_type, amount in (
            (LedgerType.EMPLOYEE_EPF, employee),
            (LedgerType.EMPLOYER_EPF, employer),
            (LedgerType.EPS, eps),
        )
    }
    return InMemoryLedgerRepository(initial_balances=initial)


def _request(claim: WithdrawalClaim) -> WithdrawalRequest:
    return WithdrawalRequest(member=_member(claim.uan), claim=claim)


def _vpf_transaction(uan: str, amount: Decimal) -> LedgerTransaction:
    return LedgerTransaction(
        transaction_id=f"{uan}-VPF",
        uan=uan,
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.VPF_CREDIT,
        posting_date=date(2025, 1, 1),
        posting_month=date(2025, 1, 1),
        amount=amount,
        source_wage_month=date(2024, 12, 1),
    )


def test_processes_multiple_claims_for_multiple_members_atomically() -> None:
    repository = _repository()

    result = WithdrawalWorkflow(repository).process(
        [
            _request(_claim("CLAIM-1", UAN_1)),
            _request(_claim("CLAIM-1B", UAN_1)),
            _request(_claim("CLAIM-2", UAN_2)),
        ]
    )

    assert [posting.claim.uan for posting in result.postings] == [
        UAN_1,
        UAN_1,
        UAN_2,
    ]
    assert all(
        posting.claim.status is WithdrawalClaimStatus.PAID
        for posting in result.postings
    )
    assert set(repository.state.withdrawal_claims) == {
        "CLAIM-1",
        "CLAIM-1B",
        "CLAIM-2",
    }
    assert len(
        [
            txn
            for txn in repository.state.transactions.values()
            if txn.transaction_type is TransactionType.WITHDRAWAL_DEBIT
        ]
    ) == 3


def test_batch_uses_vpf_as_employee_balance_and_never_debits_eps() -> None:
    repository = _repository(
        employee=ZERO,
        employer=Decimal("500"),
        eps=Decimal("900000"),
        members=(UAN_1,),
    )
    vpf = _vpf_transaction(UAN_1, Decimal("200"))
    transactions = {vpf.transaction_id: vpf}
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )

    result = WithdrawalWorkflow(repository).process(
        [_request(_claim("CLAIM-VPF", UAN_1, Decimal("500")))]
    )

    posting = result.postings[0]
    assert posting.assessment.employee_epf_balance == Decimal("200")
    assert posting.assessment.employee_debit == Decimal("200")
    assert posting.assessment.employer_debit == Decimal("300")
    assert {txn.ledger_type for txn in posting.transactions} == {
        LedgerType.EMPLOYEE_EPF,
        LedgerType.EMPLOYER_EPF,
    }
    assert all(txn.ledger_type is not LedgerType.EPS for txn in posting.transactions)
    assert repository.state.eps_snapshots[
        (UAN_1, date(2025, 6, 1))
    ].withdrawal_debit == ZERO


def test_lifetime_limits_include_prior_and_earlier_batch_paid_claims() -> None:
    repository = _repository(members=(UAN_1,))
    historical = (
        _claim(
            "OLD-1",
            UAN_1,
            category=WithdrawalCategory.MARRIAGE,
            status=WithdrawalClaimStatus.PAID,
            claim_date=date(2020, 1, 1),
            effective_date=date(2020, 1, 1),
        ),
        _claim(
            "OLD-2",
            UAN_1,
            category=WithdrawalCategory.EDUCATION,
            status=WithdrawalClaimStatus.PAID,
            claim_date=date(2021, 1, 1),
            effective_date=date(2021, 1, 1),
        ),
        _claim(
            "OLD-3",
            UAN_1,
            category=WithdrawalCategory.MARRIAGE,
            status=WithdrawalClaimStatus.PAID,
            claim_date=date(2022, 1, 1),
            effective_date=date(2022, 1, 1),
        ),
    )
    repository.state = replace(
        repository.state,
        withdrawal_claims={claim.claim_id: claim for claim in historical},
        withdrawal_claim_history_complete={UAN_1: True},
    )
    fourth = _claim(
        "EDUCATION-4",
        UAN_1,
        Decimal("50"),
        category=WithdrawalCategory.EDUCATION,
    )
    before = repository.state

    with pytest.raises(WithdrawalWorkflowError) as error:
        WithdrawalWorkflow(repository).process(
            [
                WithdrawalRequest(
                    _member(UAN_1),
                    fourth,
                    claim_history=historical,
                    claim_history_complete=True,
                    attributable_employee_interest=ZERO,
                ),
            ]
        )

    assert error.value.claim_id == "EDUCATION-4"
    assert isinstance(error.value.__cause__, WithdrawalNotEligibleError)
    assert error.value.__cause__.assessment.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert repository.state is before


def test_idempotent_retry_does_not_replace_repository_state() -> None:
    repository = _repository(members=(UAN_1,))
    workflow = WithdrawalWorkflow(repository)
    request = _request(_claim("CLAIM-RETRY", UAN_1))
    first = workflow.process([request])
    committed_state = repository.state

    retry = workflow.process([request])

    assert first.postings[0].already_posted is False
    assert retry.postings[0].already_posted is True
    assert repository.state is committed_state


def test_conflicting_claim_id_reuse_fails_without_state_change() -> None:
    repository = _repository(members=(UAN_1,))
    workflow = WithdrawalWorkflow(repository)
    workflow.process([_request(_claim("CLAIM-1", UAN_1))])
    committed_state = repository.state

    with pytest.raises(WithdrawalWorkflowError) as error:
        workflow.process(
            [_request(_claim("CLAIM-1", UAN_1, Decimal("101")))]
        )

    assert isinstance(error.value.__cause__, WithdrawalClaimConflictError)
    assert repository.state is committed_state


def test_failure_in_later_claim_rolls_back_earlier_postings_and_history() -> None:
    repository = _repository(members=(UAN_1,))
    wage_record = MemberWageRecord(
        uan=UAN_1,
        wage_month=date(2025, 5, 1),
        basic_plus_da=Decimal("1000"),
        source_record_id="WAGE-1",
    )
    repository.state = replace(
        repository.state,
        wage_records={"WAGE-1": wage_record},
        withdrawal_claim_history_complete={UAN_1: True},
    )
    before = repository.state

    with pytest.raises(WithdrawalWorkflowError) as error:
        WithdrawalWorkflow(repository).process(
            [
                _request(_claim("CLAIM-OK", UAN_1)),
                _request(
                    _claim(
                        "CLAIM-INCOMPLETE",
                        UAN_1,
                        category=WithdrawalCategory.MARRIAGE,
                    )
                ),
            ]
        )

    assert error.value.claim_id == "CLAIM-INCOMPLETE"
    assert isinstance(error.value.__cause__, WithdrawalNotEligibleError)
    assert repository.state is before
    assert repository.state.transactions == before.transactions
    assert repository.state.withdrawal_claims == before.withdrawal_claims
    assert repository.state.withdrawal_assessments == before.withdrawal_assessments
    assert repository.state.wage_records == {"WAGE-1": wage_record}


def test_result_construction_failure_does_not_commit_staged_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = _repository(members=(UAN_1,))
    before = repository.state

    def fail_result_creation(**kwargs: object) -> None:
        raise RuntimeError("result construction failed")

    monkeypatch.setattr(
        "src.services.withdrawal_workflow.WithdrawalWorkflowResult",
        fail_result_creation,
    )

    with pytest.raises(RuntimeError, match="result construction failed"):
        WithdrawalWorkflow(repository).process(
            [_request(_claim("CLAIM-1", UAN_1))]
        )

    assert repository.state is before


def test_preserves_annual_interest_and_external_tax_and_remittance_state() -> None:
    repository = _repository(members=(UAN_1,))
    interest = LedgerTransaction(
        transaction_id="ANNUAL-INTEREST",
        uan=UAN_1,
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.INTEREST_CREDIT,
        posting_date=date(2024, 3, 31),
        posting_month=date(2024, 3, 1),
        amount=Decimal("5"),
        source_wage_month=None,
    )
    repository.state = replace(
        repository.state,
        transactions={interest.transaction_id: interest},
    )
    taxable_repository = InMemoryTaxableInterestRepository()
    tax_state = taxable_repository.state
    remittance_repository = InMemoryRemittanceChargeRepository()
    remittance_state = remittance_repository.state
    ledger_before = repository.state

    WithdrawalWorkflow(repository).process(
        [_request(_claim("CLAIM-1", UAN_1))]
    )

    assert interest.transaction_id in repository.state.transactions
    assert taxable_repository.state is tax_state
    assert remittance_repository.state is remittance_state
    assert repository.state.wage_records == ledger_before.wage_records
    assert repository.state.source_records == ledger_before.source_records
    assert repository.state.initial_balances == ledger_before.initial_balances

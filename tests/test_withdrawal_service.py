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
from src.services.annual_interest_service import AnnualInterestService
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
)
from src.services.taxable_interest_service import (
    TaxableInterestUnsupportedError,
    TaxableInterestService,
)
from src.services.withdrawal_service import (
    WithdrawalClaimConflictError,
    WithdrawalInterestConflictError,
    WithdrawalNotEligibleError,
    WithdrawalPostingError,
    WithdrawalService,
)
from src.services.withdrawal_eligibility_service import (
    WithdrawalEligibilityService,
)


UAN = "001234567890"
CLAIM_DATE = date(2025, 6, 15)
EFFECTIVE_DATE = date(2025, 6, 20)
ZERO = Decimal("0")
INITIAL_BALANCES = {
    (UAN, LedgerType.EMPLOYEE_EPF): Decimal("1000"),
    (UAN, LedgerType.EMPLOYER_EPF): Decimal("500"),
    (UAN, LedgerType.EPS): Decimal("900000"),
}


def make_member() -> Member:
    return Member(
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


def make_claim(
    *,
    claim_id: str = "CLAIM-1",
    amount: Decimal = Decimal("100"),
    status: WithdrawalClaimStatus = WithdrawalClaimStatus.PENDING,
    claim_date: date = CLAIM_DATE,
    effective_date: date = EFFECTIVE_DATE,
) -> WithdrawalClaim:
    return WithdrawalClaim(
        claim_id=claim_id,
        uan=UAN,
        category=WithdrawalCategory.PRE_RETIREMENT,
        claim_date=claim_date,
        effective_withdrawal_date=effective_date,
        requested_amount=amount,
        status=status,
        source_reference="application-1",
    )


def make_repository(
    *,
    initial_balances: dict[tuple[str, LedgerType], Decimal] | None = None,
) -> InMemoryLedgerRepository:
    return InMemoryLedgerRepository(
        initial_balances=(
            dict(INITIAL_BALANCES)
            if initial_balances is None
            else initial_balances
        )
    )


def make_transaction(
    transaction_id: str,
    ledger_type: LedgerType,
    transaction_type: TransactionType,
    amount: Decimal,
    posting_month: date,
) -> LedgerTransaction:
    source_wage_month = None
    posting_date = posting_month
    if transaction_type in {
        TransactionType.EMPLOYEE_EPF_CREDIT,
        TransactionType.VPF_CREDIT,
        TransactionType.EMPLOYER_EPF_CREDIT,
        TransactionType.EPS_CREDIT,
    }:
        if posting_month.month == 1:
            source_wage_month = date(posting_month.year - 1, 12, 1)
        else:
            source_wage_month = date(posting_month.year, posting_month.month - 1, 1)
    elif transaction_type is TransactionType.INTEREST_CREDIT:
        posting_date = date(posting_month.year, 3, 31)
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=UAN,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_date,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=source_wage_month,
    )


def test_employee_only_withdrawal_posts_to_effective_month_and_links_claim() -> None:
    repository = make_repository()

    result = WithdrawalService(repository).post_withdrawal(
        make_member(), make_claim()
    )

    assert result.claim.status is WithdrawalClaimStatus.PAID
    assert result.assessment.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.assessment.employee_debit == Decimal("100")
    assert result.assessment.employer_debit == ZERO
    assert len(result.transactions) == 1
    debit = result.transactions[0]
    assert debit.ledger_type is LedgerType.EMPLOYEE_EPF
    assert debit.transaction_type is TransactionType.WITHDRAWAL_DEBIT
    assert debit.posting_date == EFFECTIVE_DATE
    assert debit.posting_month == date(2025, 6, 1)
    assert debit.claim_id == "CLAIM-1"
    assert debit.transaction_id.startswith("WITHDRAWAL:")
    assert result.employee_snapshot.withdrawal_debit == Decimal("100")
    assert result.employee_snapshot.closing_balance == Decimal("900")
    assert result.employer_snapshot.withdrawal_debit == ZERO
    assert result.assessment.employee_debit + result.assessment.employer_debit == (
        result.assessment.approved_amount
    )
    assert result.already_posted is False


def test_withdrawal_allocates_employee_first_then_employer() -> None:
    repository = make_repository()

    result = WithdrawalService(repository).post_withdrawal(
        make_member(), make_claim(amount=Decimal("1200"))
    )

    assert result.assessment.employee_debit == Decimal("1000")
    assert result.assessment.employer_debit == Decimal("200")
    assert {
        transaction.ledger_type for transaction in result.transactions
    } == {LedgerType.EMPLOYEE_EPF, LedgerType.EMPLOYER_EPF}
    assert len({transaction.transaction_id for transaction in result.transactions}) == 2
    assert all(
        transaction.claim_id == "CLAIM-1"
        for transaction in result.transactions
    )
    assert sum(
        (transaction.amount for transaction in result.transactions), ZERO
    ) == Decimal("1200")
    assert result.employee_snapshot.closing_balance == ZERO
    assert result.employer_snapshot.closing_balance == Decimal("300")


def test_vpf_is_included_in_employee_first_withdrawal_allocation() -> None:
    repository = make_repository(
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): ZERO,
            (UAN, LedgerType.EMPLOYER_EPF): Decimal("500"),
            (UAN, LedgerType.EPS): Decimal("900000"),
        }
    )
    vpf_credit = make_transaction(
        "vpf-credit",
        LedgerType.EMPLOYEE_EPF,
        TransactionType.VPF_CREDIT,
        Decimal("200"),
        date(2025, 6, 1),
    )
    transactions = {vpf_credit.transaction_id: vpf_credit}
    employee, employer, eps = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )

    result = WithdrawalService(repository).post_withdrawal(
        make_member(), make_claim(amount=Decimal("150"))
    )

    assert result.assessment.employee_epf_balance == Decimal("200")
    assert result.assessment.employee_debit == Decimal("150")
    assert result.assessment.employer_debit == ZERO
    assert len(result.transactions) == 1
    assert result.transactions[0].ledger_type is LedgerType.EMPLOYEE_EPF
    assert result.transactions[0].transaction_type is (
        TransactionType.WITHDRAWAL_DEBIT
    )
    assert result.transactions[0].amount == Decimal("150")
    assert result.employee_snapshot.vpf_credit == Decimal("200")
    assert result.employee_snapshot.withdrawal_debit == Decimal("150")
    assert result.employee_snapshot.closing_balance == Decimal("50")
    assert result.employer_snapshot.withdrawal_debit == ZERO
    assert result.employer_snapshot.closing_balance == Decimal("500")
    assert all(
        transaction.ledger_type is not LedgerType.EPS
        and transaction.transaction_type is not TransactionType.VPF_CREDIT
        for transaction in result.transactions
    )
    withdrawal_debits = tuple(
        transaction
        for transaction in repository.state.transactions.values()
        if transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT
    )
    assert withdrawal_debits == result.transactions
    assert all(
        transaction.ledger_type is LedgerType.EMPLOYEE_EPF
        for transaction in withdrawal_debits
    )
    assert not any(
        transaction.ledger_type is LedgerType.EMPLOYER_EPF
        and transaction.transaction_type
        in {
            TransactionType.VPF_CREDIT,
            TransactionType.WITHDRAWAL_DEBIT,
        }
        for transaction in repository.state.transactions.values()
    )
    assert not any(
        transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT
        and transaction.ledger_type is LedgerType.EPS
        for transaction in repository.state.transactions.values()
    )
    assert repository.state.eps_snapshots[
        (UAN, date(2025, 6, 1))
    ].withdrawal_debit == ZERO


def test_eps_is_excluded_from_withdrawal_debits() -> None:
    repository = make_repository()

    result = WithdrawalService(repository).post_withdrawal(
        make_member(), make_claim(amount=Decimal("1200"))
    )

    assert all(
        transaction.ledger_type is not LedgerType.EPS
        for transaction in result.transactions
    )
    eps_snapshot = repository.state.eps_snapshots[(UAN, date(2025, 6, 1))]
    assert eps_snapshot.withdrawal_debit == ZERO
    assert eps_snapshot.closing_balance == Decimal("900000")
    assert repository.state.initial_balances[(UAN, LedgerType.EPS)] == Decimal(
        "900000"
    )


def test_insufficient_drawable_balance_rejects_without_mutating_state() -> None:
    repository = make_repository()
    previous_state = repository.state

    with pytest.raises(WithdrawalNotEligibleError) as error:
        WithdrawalService(repository).post_withdrawal(
            make_member(), make_claim(amount=Decimal("1501"))
        )

    assert error.value.assessment.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert repository.state is previous_state


def test_incomplete_assessment_rejects_without_changing_any_repository_data() -> None:
    repository = make_repository()
    existing_transaction = make_transaction(
        "existing-employee-credit",
        LedgerType.EMPLOYEE_EPF,
        TransactionType.EMPLOYEE_EPF_CREDIT,
        Decimal("25"),
        date(2025, 6, 1),
    )
    transactions = {existing_transaction.transaction_id: existing_transaction}
    employee, employer, eps = repository.build_snapshots(transactions)
    historical_claim = make_claim(
        claim_id="CLAIM-OLD",
        amount=Decimal("10"),
        status=WithdrawalClaimStatus.PAID,
        claim_date=date(2024, 6, 1),
        effective_date=date(2024, 6, 1),
    )
    historical_assessment = WithdrawalEligibilityService(repository).assess(
        make_member(), historical_claim
    )
    wage_record = MemberWageRecord(
        uan=UAN,
        wage_month=date(2025, 5, 1),
        basic_plus_da=Decimal("25000.125"),
        source_record_id="ECR-1",
    )
    repository.state = replace(
        repository.state,
        transactions=transactions,
        wage_records={"ECR-1": wage_record},
        withdrawal_claims={"CLAIM-OLD": historical_claim},
        withdrawal_assessments={"CLAIM-OLD": historical_assessment},
        withdrawal_claim_history_complete={UAN: True},
        employee_snapshots=employee,
        employer_snapshots=employer,
        eps_snapshots=eps,
    )
    previous_state = repository.state
    claim = replace(
        make_claim(),
        category=WithdrawalCategory.ILLNESS,
    )

    with pytest.raises(WithdrawalNotEligibleError) as error:
        WithdrawalService(repository).post_withdrawal(make_member(), claim)

    assert error.value.assessment.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert repository.state is previous_state
    assert repository.state.withdrawal_claims == {
        "CLAIM-OLD": historical_claim,
    }
    assert repository.state.withdrawal_assessments == {
        "CLAIM-OLD": historical_assessment,
    }
    assert repository.state.withdrawal_claim_history_complete == {UAN: True}
    assert repository.state.transactions == transactions
    assert repository.state.wage_records == {"ECR-1": wage_record}
    assert repository.state.employee_snapshots == employee
    assert repository.state.employer_snapshots == employer
    assert repository.state.eps_snapshots == eps


def test_negative_rebuilt_balance_rejects_without_committing_staged_changes() -> None:
    repository = make_repository(
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): Decimal("50"),
            (UAN, LedgerType.EMPLOYER_EPF): ZERO,
            (UAN, LedgerType.EPS): Decimal("900000"),
        }
    )
    claim = make_claim(amount=Decimal("100"))
    assessment_repository = make_repository(
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): Decimal("200"),
            (UAN, LedgerType.EMPLOYER_EPF): ZERO,
            (UAN, LedgerType.EPS): Decimal("900000"),
        }
    )
    approved_assessment = WithdrawalEligibilityService(
        assessment_repository
    ).assess(make_member(), claim)

    class StaleAssessmentService(WithdrawalEligibilityService):
        def assess(self, member, submitted_claim, **kwargs):
            return approved_assessment

    repository.state = replace(
        repository.state,
        wage_records={
            "ECR-1": MemberWageRecord(
                uan=UAN,
                wage_month=date(2025, 5, 1),
                basic_plus_da=Decimal("25000"),
                source_record_id="ECR-1",
            )
        },
    )
    previous_state = repository.state

    with pytest.raises(WithdrawalPostingError, match="negative EPF balance"):
        WithdrawalService(
            repository,
            eligibility_service=StaleAssessmentService(repository),
        ).post_withdrawal(make_member(), claim)

    assert repository.state is previous_state
    assert repository.state.transactions == {}
    assert repository.state.withdrawal_claims == {}
    assert repository.state.withdrawal_assessments == {}
    assert repository.state.withdrawal_claim_history_complete == {}
    assert repository.state.wage_records == previous_state.wage_records
    assert repository.state.employee_snapshots == {}
    assert repository.state.employer_snapshots == {}
    assert repository.state.eps_snapshots == {}


def test_identical_retry_returns_existing_result_without_mutation() -> None:
    repository = make_repository()
    service = WithdrawalService(repository)
    claim = make_claim()
    first = service.post_withdrawal(make_member(), claim)
    committed_state = repository.state

    retry = service.post_withdrawal(make_member(), claim)

    assert retry.already_posted is True
    assert retry.claim == first.claim
    assert retry.assessment == first.assessment
    assert retry.transactions == first.transactions
    assert repository.state is committed_state
    assert len(repository.state.transactions) == 1


def test_conflicting_claim_id_reuse_fails_without_mutating_state() -> None:
    repository = make_repository()
    service = WithdrawalService(repository)
    service.post_withdrawal(make_member(), make_claim())
    committed_state = repository.state

    with pytest.raises(WithdrawalClaimConflictError, match="different claim data"):
        service.post_withdrawal(
            make_member(),
            make_claim(amount=Decimal("101")),
        )

    assert repository.state is committed_state


def test_non_pending_claim_cannot_be_posted() -> None:
    repository = make_repository()
    previous_state = repository.state

    with pytest.raises(WithdrawalPostingError, match="only a pending claim"):
        WithdrawalService(repository).post_withdrawal(
            make_member(),
            make_claim(status=WithdrawalClaimStatus.APPROVED),
        )

    assert repository.state is previous_state


def test_failed_snapshot_rebuild_leaves_all_repository_data_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = make_repository()
    wage_record = MemberWageRecord(
        uan=UAN,
        wage_month=date(2025, 5, 1),
        basic_plus_da=Decimal("25000.125"),
        source_record_id="ECR-1",
    )
    repository.state = replace(
        repository.state,
        wage_records={"ECR-1": wage_record},
    )
    previous_state = repository.state

    def fail_rebuild(transactions):
        raise RuntimeError("snapshot rebuild failed")

    monkeypatch.setattr(repository, "build_snapshots", fail_rebuild)

    with pytest.raises(RuntimeError, match="snapshot rebuild failed"):
        WithdrawalService(repository).post_withdrawal(
            make_member(), make_claim()
        )

    assert repository.state is previous_state
    assert repository.state.wage_records == {"ECR-1": wage_record}
    assert repository.state.withdrawal_claims == {}
    assert repository.state.withdrawal_assessments == {}
    assert repository.state.transactions == {}


def test_successful_withdrawal_preserves_wage_history() -> None:
    repository = make_repository()
    wage_record = MemberWageRecord(
        uan=UAN,
        wage_month=date(2025, 5, 1),
        basic_plus_da=Decimal("25000.125"),
        source_record_id="ECR-1",
    )
    repository.state = replace(
        repository.state,
        wage_records={"ECR-1": wage_record},
    )

    WithdrawalService(repository).post_withdrawal(make_member(), make_claim())

    assert repository.state.wage_records == {"ECR-1": wage_record}


def test_successful_withdrawal_commits_history_and_completeness_with_claim() -> None:
    repository = make_repository()
    historical_claim = WithdrawalClaim(
        claim_id="CLAIM-OLD",
        uan=UAN,
        category=WithdrawalCategory.MARRIAGE,
        claim_date=date(2020, 1, 1),
        effective_withdrawal_date=date(2020, 1, 2),
        requested_amount=Decimal("10"),
        status=WithdrawalClaimStatus.PAID,
    )

    WithdrawalService(repository).post_withdrawal(
        make_member(),
        make_claim(),
        claim_history=(historical_claim,),
        claim_history_complete=True,
    )

    assert repository.state.withdrawal_claims["CLAIM-OLD"] == historical_claim
    assert repository.state.withdrawal_claims["CLAIM-1"].status is (
        WithdrawalClaimStatus.PAID
    )
    assert repository.state.withdrawal_claim_history_complete[UAN] is True


@pytest.mark.parametrize(
    "withdrawal_date",
    [date(2025, 1, 15), date(2025, 2, 15)],
)
def test_withdrawal_rejects_if_it_would_invalidate_posted_annual_interest(
    withdrawal_date: date,
) -> None:
    repository = make_repository()
    interest = make_transaction(
        "ANNUAL-INTEREST:12:001234567890:2024:EMPLOYEE_EPF",
        LedgerType.EMPLOYEE_EPF,
        TransactionType.INTEREST_CREDIT,
        Decimal("1"),
        date(2025, 3, 1),
    )
    transactions = {interest.transaction_id: interest}
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    previous_state = repository.state

    with pytest.raises(WithdrawalInterestConflictError, match="already posted"):
        WithdrawalService(repository).post_withdrawal(
            make_member(),
            make_claim(
                claim_date=withdrawal_date,
                effective_date=withdrawal_date,
            ),
        )

    assert repository.state is previous_state


def test_rebuilt_snapshots_reflect_withdrawal_from_effective_month_onward() -> None:
    repository = make_repository()
    transactions = {
        "april-employee": make_transaction(
            "april-employee",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.EMPLOYEE_EPF_CREDIT,
            Decimal("10"),
            date(2025, 4, 1),
        ),
        "august-employee": make_transaction(
            "august-employee",
            LedgerType.EMPLOYEE_EPF,
            TransactionType.EMPLOYEE_EPF_CREDIT,
            Decimal("10"),
            date(2025, 8, 1),
        ),
    }
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )

    result = WithdrawalService(repository).post_withdrawal(
        make_member(), make_claim(amount=Decimal("100"))
    )

    june = repository.state.employee_snapshots[(UAN, date(2025, 6, 1))]
    august = repository.state.employee_snapshots[(UAN, date(2025, 8, 1))]
    assert june.withdrawal_debit == Decimal("100")
    assert june.closing_balance == Decimal("910")
    assert august.opening_balance == Decimal("910")
    assert august.closing_balance == Decimal("920")
    assert result.assessment.posting_month == date(2025, 6, 1)


def test_withdrawal_keeps_existing_br06_and_br07_behaviour() -> None:
    repository = make_repository(
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): ZERO,
            (UAN, LedgerType.EMPLOYER_EPF): ZERO,
            (UAN, LedgerType.EPS): ZERO,
        }
    )
    transactions: dict[str, LedgerTransaction] = {}
    current = date(2025, 4, 1)
    while current <= date(2026, 2, 1):
        for ledger_type, transaction_type, amount in (
            (
                LedgerType.EMPLOYEE_EPF,
                TransactionType.EMPLOYEE_EPF_CREDIT,
                Decimal("10"),
            ),
            (
                LedgerType.EMPLOYER_EPF,
                TransactionType.EMPLOYER_EPF_CREDIT,
                Decimal("20"),
            ),
            (LedgerType.EPS, TransactionType.EPS_CREDIT, Decimal("30")),
        ):
            transaction_id = f"{current.isoformat()}:{transaction_type.value}"
            transactions[transaction_id] = make_transaction(
                transaction_id,
                ledger_type,
                transaction_type,
                amount,
                current,
            )
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)
    snapshots = repository.build_snapshots(transactions)
    repository.state = replace(
        repository.state,
        transactions=transactions,
        employee_snapshots=snapshots[0],
        employer_snapshots=snapshots[1],
        eps_snapshots=snapshots[2],
    )
    claim = replace(
        make_claim(
            amount=Decimal("10"),
            effective_date=date(2025, 7, 15),
        ),
        claim_date=date(2025, 7, 15),
    )
    WithdrawalService(repository).post_withdrawal(make_member(), claim)

    br06_result = AnnualInterestService(repository).calculate_and_post(
        UAN, 2025, Decimal("8")
    )
    employee_july = repository.state.employee_snapshots[
        (UAN, date(2025, 7, 1))
    ]
    assert employee_july.withdrawal_debit == Decimal("10")
    assert br06_result.financial_year_start == 2025
    assert br06_result.ledger_results[0].balance_sum > ZERO

    with pytest.raises(TaxableInterestUnsupportedError, match="withdrawal allocation"):
        TaxableInterestService(repository).calculate_and_record(
            UAN, 2025, br06_result
        )

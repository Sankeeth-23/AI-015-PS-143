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
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingState,
)
from src.services.withdrawal_eligibility_service import (
    WithdrawalEligibilityError,
    WithdrawalEligibilityService,
)


UAN = "001234567890"
CLAIM_DATE = date(2025, 6, 15)
EFFECTIVE_DATE = date(2025, 6, 20)


def make_member(
    *,
    joining_date: date = date(2018, 6, 15),
    date_of_birth: date = date(1970, 6, 15),
    uan: str = UAN,
) -> Member:
    return Member(
        uan=uan,
        name="Asha Kumar",
        date_of_birth=date_of_birth,
        joining_date=joining_date,
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-001",
    )


def make_claim(
    *,
    category: WithdrawalCategory = WithdrawalCategory.PRE_RETIREMENT,
    claim_id: str = "CLAIM-1",
    claim_date: date = CLAIM_DATE,
    effective_date: date = EFFECTIVE_DATE,
    amount: Decimal = Decimal("100"),
    uan: str = UAN,
) -> WithdrawalClaim:
    return WithdrawalClaim(
        claim_id=claim_id,
        uan=uan,
        category=category,
        claim_date=claim_date,
        effective_withdrawal_date=effective_date,
        requested_amount=amount,
        status=WithdrawalClaimStatus.PENDING,
    )


def make_transaction(
    *,
    transaction_id: str,
    ledger_type: LedgerType,
    transaction_type: TransactionType,
    amount: Decimal,
    posting_date: date = date(2025, 6, 1),
) -> LedgerTransaction:
    source_wage_month = None
    if transaction_type in {
        TransactionType.EMPLOYEE_EPF_CREDIT,
        TransactionType.VPF_CREDIT,
        TransactionType.EMPLOYER_EPF_CREDIT,
        TransactionType.EPS_CREDIT,
    }:
        month_index = posting_date.year * 12 + posting_date.month - 2
        year, month_zero_based = divmod(month_index, 12)
        source_wage_month = date(year, month_zero_based + 1, 1)
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=UAN,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_date,
        posting_month=date(posting_date.year, posting_date.month, 1),
        amount=amount,
        source_wage_month=source_wage_month,
    )


def make_repository(
    employee_balance: Decimal = Decimal("1000"),
    employer_balance: Decimal = Decimal("500"),
    eps_balance: Decimal = Decimal("900000"),
) -> InMemoryLedgerRepository:
    initial_balances = {
        (UAN, LedgerType.EMPLOYEE_EPF): employee_balance,
        (UAN, LedgerType.EMPLOYER_EPF): employer_balance,
        (UAN, LedgerType.EPS): eps_balance,
    }
    return InMemoryLedgerRepository(initial_balances=initial_balances)


def paid_claim(
    claim_id: str,
    category: WithdrawalCategory,
    *,
    uan: str = UAN,
) -> WithdrawalClaim:
    return WithdrawalClaim(
        claim_id=claim_id,
        category=category,
        uan=uan,
        claim_date=date(2020, 1, 1),
        effective_withdrawal_date=date(2020, 1, 2),
        requested_amount=Decimal("10"),
        status=WithdrawalClaimStatus.PAID,
    )


def wage_records(
    *,
    count: int = 36,
    first_month: date = date(2022, 6, 1),
    amount: Decimal = Decimal("1000"),
) -> dict[str, MemberWageRecord]:
    records = {}
    for offset in range(count):
        month_index = first_month.year * 12 + first_month.month - 1 + offset
        year, month_zero_based = divmod(month_index, 12)
        month = date(year, month_zero_based + 1, 1)
        record_id = f"WAGE-{year}-{month.month:02d}"
        records[record_id] = MemberWageRecord(
            uan=UAN,
            wage_month=month,
            basic_plus_da=amount,
            source_record_id=record_id,
        )
    return records


def assess(
    category: WithdrawalCategory,
    *,
    member: Member | None = None,
    claim: WithdrawalClaim | None = None,
    repository: InMemoryLedgerRepository | None = None,
    claim_history=(),
    claim_history_complete: bool = True,
    attributable_interest: Decimal | None = None,
):
    repo = repository or make_repository()
    return WithdrawalEligibilityService(repo).assess(
        member or make_member(),
        claim or make_claim(category=category),
        claim_history=claim_history,
        claim_history_complete=claim_history_complete,
        attributable_employee_interest=attributable_interest,
    )


def test_illness_has_no_minimum_membership_and_uses_literal_ceiling() -> None:
    result = assess(
        WithdrawalCategory.ILLNESS,
        member=make_member(joining_date=date(2025, 6, 14)),
        claim=make_claim(category=WithdrawalCategory.ILLNESS, amount=Decimal("500")),
        attributable_interest=Decimal("200"),
    )

    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.membership_duration_days == 1
    assert result.category_ceiling == Decimal("1200")
    assert result.ceiling_components == (
        ("six_times_employee_share", Decimal("6000")),
        ("employee_share", Decimal("1000")),
        ("attributable_employee_interest", Decimal("200")),
        ("employee_share_plus_attributable_interest", Decimal("1200")),
    )


@pytest.mark.parametrize(
    ("joining_date", "claim_date", "expected"),
    [
        (date(2018, 6, 15), date(2025, 6, 15), WithdrawalAssessmentOutcome.INCOMPLETE),
        (date(2018, 6, 16), date(2025, 6, 15), WithdrawalAssessmentOutcome.REJECTED),
    ],
)
def test_marriage_seven_year_membership_boundary(
    joining_date: date,
    claim_date: date,
    expected: WithdrawalAssessmentOutcome,
) -> None:
    result = assess(
        WithdrawalCategory.MARRIAGE,
        member=make_member(joining_date=joining_date),
        claim=make_claim(
            category=WithdrawalCategory.MARRIAGE,
            claim_date=claim_date,
            effective_date=max(claim_date, EFFECTIVE_DATE),
        ),
        claim_history=(),
        claim_history_complete=True,
        attributable_interest=Decimal("20"),
    )

    assert result.outcome is expected
    if expected is WithdrawalAssessmentOutcome.INCOMPLETE:
        assert "attributable-interest ceiling formula" in result.reason
    else:
        assert "seven years" in result.reason


def test_house_purchase_five_year_membership_boundary() -> None:
    repository = make_repository()
    repository.state = replace(
        repository.state,
        wage_records=wage_records(first_month=date(2022, 6, 1)),
    )
    eligible = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        member=make_member(joining_date=date(2020, 6, 15)),
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )
    too_early = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        member=make_member(joining_date=date(2020, 6, 16)),
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )

    assert eligible.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert too_early.outcome is WithdrawalAssessmentOutcome.REJECTED


@pytest.mark.parametrize(
    ("date_of_birth", "claim_date", "expected"),
    [
        (date(1971, 6, 15), date(2025, 6, 14), WithdrawalAssessmentOutcome.REJECTED),
        (date(1971, 6, 15), date(2025, 6, 15), WithdrawalAssessmentOutcome.APPROVED),
    ],
)
def test_pre_retirement_age_54_boundary(
    date_of_birth: date,
    claim_date: date,
    expected: WithdrawalAssessmentOutcome,
) -> None:
    result = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        member=make_member(date_of_birth=date_of_birth),
        claim=make_claim(
            category=WithdrawalCategory.PRE_RETIREMENT,
            claim_date=claim_date,
            effective_date=max(claim_date, EFFECTIVE_DATE),
            amount=Decimal("100"),
        ),
    )

    assert result.outcome is expected
    if expected is WithdrawalAssessmentOutcome.APPROVED:
        assert result.age_years == 54
    else:
        assert result.age_years == 53


def test_marriage_and_education_share_three_paid_claim_limit() -> None:
    history = (
        paid_claim("M-1", WithdrawalCategory.MARRIAGE),
        paid_claim("E-1", WithdrawalCategory.EDUCATION),
        paid_claim("M-2", WithdrawalCategory.MARRIAGE),
        make_claim(
            claim_id="REJECTED",
            category=WithdrawalCategory.MARRIAGE,
            amount=Decimal("10"),
        ),
    )
    result = assess(
        WithdrawalCategory.EDUCATION,
        claim=make_claim(category=WithdrawalCategory.EDUCATION),
        claim_history=history,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert "combined marriage and education" in result.reason
    counts = dict(result.historical_claim_counts)
    assert counts[WithdrawalCategory.MARRIAGE] == 2
    assert counts[WithdrawalCategory.EDUCATION] == 1


@pytest.mark.parametrize(
    ("status", "expected_outcome", "expected_paid_count"),
    [
        (
            WithdrawalClaimStatus.PENDING,
            WithdrawalAssessmentOutcome.INCOMPLETE,
            0,
        ),
        (
            WithdrawalClaimStatus.APPROVED,
            WithdrawalAssessmentOutcome.INCOMPLETE,
            0,
        ),
        (
            WithdrawalClaimStatus.PAID,
            WithdrawalAssessmentOutcome.REJECTED,
            3,
        ),
        (
            WithdrawalClaimStatus.REJECTED,
            WithdrawalAssessmentOutcome.INCOMPLETE,
            0,
        ),
        (
            WithdrawalClaimStatus.CANCELLED,
            WithdrawalAssessmentOutcome.INCOMPLETE,
            0,
        ),
    ],
)
def test_only_paid_marriage_and_education_claims_count_towards_combined_limit(
    status: WithdrawalClaimStatus,
    expected_outcome: WithdrawalAssessmentOutcome,
    expected_paid_count: int,
) -> None:
    history = tuple(
        replace(
            paid_claim(claim_id, category),
            status=status,
        )
        for claim_id, category in (
            ("M-1", WithdrawalCategory.MARRIAGE),
            ("E-1", WithdrawalCategory.EDUCATION),
            ("M-2", WithdrawalCategory.MARRIAGE),
        )
    )

    result = assess(
        WithdrawalCategory.EDUCATION,
        claim=make_claim(category=WithdrawalCategory.EDUCATION),
        claim_history=history,
    )

    assert result.outcome is expected_outcome
    counts = dict(result.historical_claim_counts)
    assert (
        counts[WithdrawalCategory.MARRIAGE]
        + counts[WithdrawalCategory.EDUCATION]
        == expected_paid_count
    )


def test_house_purchase_once_in_lifetime_limit() -> None:
    repository = make_repository()
    repository.state = replace(
        repository.state,
        wage_records=wage_records(first_month=date(2022, 6, 1)),
    )
    result = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(paid_claim("HOUSE-PAID", WithdrawalCategory.HOUSE_PURCHASE),),
    )

    assert result.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert "house-purchase lifetime limit" in result.reason


@pytest.mark.parametrize(
    ("status", "expected_outcome", "expected_paid_count"),
    [
        (
            WithdrawalClaimStatus.PENDING,
            WithdrawalAssessmentOutcome.APPROVED,
            0,
        ),
        (
            WithdrawalClaimStatus.APPROVED,
            WithdrawalAssessmentOutcome.APPROVED,
            0,
        ),
        (
            WithdrawalClaimStatus.PAID,
            WithdrawalAssessmentOutcome.REJECTED,
            1,
        ),
        (
            WithdrawalClaimStatus.REJECTED,
            WithdrawalAssessmentOutcome.APPROVED,
            0,
        ),
        (
            WithdrawalClaimStatus.CANCELLED,
            WithdrawalAssessmentOutcome.APPROVED,
            0,
        ),
    ],
)
def test_only_paid_house_purchase_claim_counts_towards_lifetime_limit(
    status: WithdrawalClaimStatus,
    expected_outcome: WithdrawalAssessmentOutcome,
    expected_paid_count: int,
) -> None:
    repository = make_repository()
    repository.state = replace(
        repository.state,
        wage_records=wage_records(first_month=date(2022, 6, 1)),
    )
    historical_claim = replace(
        paid_claim("HOUSE-HISTORY", WithdrawalCategory.HOUSE_PURCHASE),
        status=status,
    )

    result = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(historical_claim,),
    )

    assert result.outcome is expected_outcome
    assert dict(result.historical_claim_counts)[
        WithdrawalCategory.HOUSE_PURCHASE
    ] == expected_paid_count


def test_incomplete_claim_history_blocks_lifetime_limited_categories() -> None:
    result = assess(
        WithdrawalCategory.MARRIAGE,
        claim_history=(),
        claim_history_complete=False,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "historical claim records are incomplete" in result.reason
    assert "claim-history:incomplete" in result.audit_references


def test_incomplete_history_does_not_block_categories_without_lifetime_limit() -> None:
    result = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        claim_history=None,
        claim_history_complete=False,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.historical_claim_counts == ()


def test_eps_balance_is_excluded_from_drawable_balance_and_ceiling() -> None:
    repository = make_repository(
        employee_balance=Decimal("100"),
        employer_balance=Decimal("50"),
        eps_balance=Decimal("1000000"),
    )
    result = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        repository=repository,
        claim=make_claim(
            category=WithdrawalCategory.PRE_RETIREMENT,
            amount=Decimal("135"),
        ),
    )

    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.total_drawable_balance == Decimal("150")
    assert result.category_ceiling == Decimal("135.0")
    assert result.approved_amount == Decimal("135")


def test_pre_retirement_ceiling_allows_exact_ninety_percent_only() -> None:
    exact = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        claim=make_claim(
            category=WithdrawalCategory.PRE_RETIREMENT,
            amount=Decimal("1350"),
        ),
    )
    too_high = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        claim=make_claim(
            category=WithdrawalCategory.PRE_RETIREMENT,
            amount=Decimal("1350.01"),
        ),
    )

    assert exact.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert exact.employee_debit == Decimal("1000")
    assert exact.employer_debit == Decimal("350")
    assert too_high.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert "category ceiling" in too_high.reason


def test_requested_amount_above_available_balance_is_rejected() -> None:
    result = assess(
        WithdrawalCategory.ILLNESS,
        repository=make_repository(
            employee_balance=Decimal("100"),
            employer_balance=Decimal("0"),
        ),
        claim=make_claim(
            category=WithdrawalCategory.ILLNESS,
            amount=Decimal("101"),
        ),
        attributable_interest=Decimal("1000"),
    )

    assert result.outcome is WithdrawalAssessmentOutcome.REJECTED
    assert "available drawable" in result.reason


def test_withdrawal_assessment_allocates_employee_first_then_employer() -> None:
    result = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        repository=make_repository(
            employee_balance=Decimal("100"),
            employer_balance=Decimal("100"),
        ),
        claim=make_claim(
            category=WithdrawalCategory.PRE_RETIREMENT,
            amount=Decimal("150"),
        ),
    )

    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.employee_debit == Decimal("100")
    assert result.employer_debit == Decimal("50")
    assert result.employee_debit + result.employer_debit == Decimal("150")


def test_illness_missing_attributable_interest_is_incomplete() -> None:
    result = assess(
        WithdrawalCategory.ILLNESS,
        claim=make_claim(category=WithdrawalCategory.ILLNESS),
        attributable_interest=None,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "attributable employee interest is required" in result.reason


def test_house_purchase_requires_exactly_36_consecutive_complete_months() -> None:
    repository = make_repository()
    records = wage_records(count=35, first_month=date(2022, 6, 1))
    repository.state = replace(
        repository.state,
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): Decimal("50000"),
            (UAN, LedgerType.EMPLOYER_EPF): Decimal("50000"),
            (UAN, LedgerType.EPS): Decimal("900000"),
        },
        wage_records=records,
    )
    short_history = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )
    assert short_history.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "history is missing" in short_history.reason

    complete_records = wage_records(count=36, first_month=date(2022, 6, 1))
    repository.state = replace(repository.state, wage_records=complete_records)
    exact_history = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )
    assert exact_history.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert exact_history.category_ceiling == Decimal("36000")
    assert len(
        [ref for ref in exact_history.audit_references if ref.startswith("wage-record:")]
    ) == 36


def test_house_purchase_history_conflict_returns_incomplete() -> None:
    repository = make_repository()
    records = wage_records(first_month=date(2022, 6, 1))
    conflicting = MemberWageRecord(
        uan=UAN,
        wage_month=date(2022, 6, 1),
        basic_plus_da=Decimal("1100"),
        source_record_id="CORRECTION-2022-06",
        correction_of_source_record_id="WAGE-2022-06",
    )
    records[conflicting.source_record_id] = conflicting
    repository.state = replace(repository.state, wage_records=records)

    result = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "conflicting Basic + DA" in result.reason


def test_house_purchase_middle_missing_month_returns_incomplete() -> None:
    repository = make_repository()
    records = wage_records(
        count=37,
        first_month=date(2022, 5, 1),
    )
    del records["WAGE-2023-07"]
    repository.state = replace(repository.state, wage_records=records)

    result = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "missing for 2023-07" in result.reason


def test_house_purchase_uses_latest_36_months_before_claim_month() -> None:
    repository = make_repository()
    records = wage_records(
        count=37,
        first_month=date(2022, 5, 1),
        amount=Decimal("100"),
    )
    repository.state = replace(
        repository.state,
        initial_balances={
            (UAN, LedgerType.EMPLOYEE_EPF): Decimal("10000"),
            (UAN, LedgerType.EMPLOYER_EPF): Decimal("10000"),
            (UAN, LedgerType.EPS): Decimal("900000"),
        },
        wage_records=records,
    )

    result = assess(
        WithdrawalCategory.HOUSE_PURCHASE,
        repository=repository,
        claim_history=(),
        claim_history_complete=True,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert result.category_ceiling == Decimal("3600")
    assert "wage-record:WAGE-2022-05" not in result.audit_references
    assert "wage-record:WAGE-2022-06" in result.audit_references
    assert "wage-record:WAGE-2025-05" in result.audit_references


def test_conflicting_duplicate_claim_history_is_incomplete() -> None:
    first = paid_claim("DUPLICATE", WithdrawalCategory.MARRIAGE)
    conflict = replace(first, category=WithdrawalCategory.EDUCATION)
    result = assess(
        WithdrawalCategory.MARRIAGE,
        claim_history=(first, conflict),
        claim_history_complete=True,
    )

    assert result.outcome is WithdrawalAssessmentOutcome.INCOMPLETE
    assert "historical claim records are incomplete" in result.reason


def test_member_and_claim_uan_must_match() -> None:
    with pytest.raises(WithdrawalEligibilityError, match="must match"):
        assess(
            WithdrawalCategory.PRE_RETIREMENT,
            member=make_member(uan="OTHER-UAN"),
        )


def test_effective_withdrawal_date_cannot_precede_claim_date() -> None:
    with pytest.raises(WithdrawalEligibilityError, match="cannot precede"):
        assess(
            WithdrawalCategory.PRE_RETIREMENT,
            claim=make_claim(effective_date=date(2025, 6, 14)),
        )


def test_assessment_is_deterministic_and_does_not_mutate_repository() -> None:
    repository = make_repository()
    transaction = make_transaction(
        transaction_id="EMPLOYEE-CREDIT",
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.EMPLOYEE_EPF_CREDIT,
        amount=Decimal("100"),
    )
    repository.state = replace(
        repository.state,
        transactions={transaction.transaction_id: transaction},
    )
    before = repository.state
    service = WithdrawalEligibilityService(repository)
    member = make_member()
    claim = make_claim(
        amount=Decimal("100"),
        category=WithdrawalCategory.PRE_RETIREMENT,
    )

    first = service.assess(member, claim)
    second = service.assess(member, claim)

    assert first == second
    assert repository.state is before
    assert repository.state.transactions == {
        "EMPLOYEE-CREDIT": transaction
    }


def test_transactions_after_effective_date_do_not_inflate_available_balance() -> None:
    repository = make_repository(
        employee_balance=Decimal("100"),
        employer_balance=Decimal("0"),
    )
    later_transaction = make_transaction(
        transaction_id="LATER-CREDIT",
        ledger_type=LedgerType.EMPLOYEE_EPF,
        transaction_type=TransactionType.EMPLOYEE_EPF_CREDIT,
        amount=Decimal("1000"),
        posting_date=date(2025, 7, 1),
    )
    repository.state = replace(
        repository.state,
        transactions={later_transaction.transaction_id: later_transaction},
    )

    result = assess(
        WithdrawalCategory.PRE_RETIREMENT,
        repository=repository,
        claim=make_claim(
            amount=Decimal("90"),
            effective_date=date(2025, 6, 20),
        ),
    )

    assert result.employee_epf_balance == Decimal("100")
    assert result.outcome is WithdrawalAssessmentOutcome.APPROVED

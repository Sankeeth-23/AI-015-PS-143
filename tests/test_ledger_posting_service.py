from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal

import pytest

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
from src.services.contribution_service import ContributionCalculationResult
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingConflictError,
    LedgerPostingService,
)


def make_member(*, uan: str = "001234567890") -> Member:
    return Member(
        uan=uan,
        name="Asha Kumar",
        date_of_birth=date(1995, 4, 12),
        joining_date=date(2020, 6, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-001",
    )


def make_establishment(*, establishment_id: str = "EST-001") -> Establishment:
    return Establishment(
        establishment_id=establishment_id,
        establishment_name="Example Works",
        employee_count=25,
        notified_sick_unit_status=False,
    )


def make_contribution(
    *,
    uan: str = "001234567890",
    wage_month: date = date(2025, 1, 1),
    remittance_date: date = date(2025, 3, 10),
) -> Contribution:
    return Contribution(
        uan=uan,
        wage_month=wage_month,
        epf_wages=Decimal("1000"),
        eps_wages=Decimal("1000"),
        basic_plus_da=Decimal("1200"),
        vpf_percentage=Decimal("2"),
        remittance_date=remittance_date,
    )


def make_result(
    *,
    employee_epf: Decimal = Decimal("10"),
    vpf: Decimal = Decimal("2"),
    employer_epf: Decimal = Decimal("7"),
    eps: Decimal = Decimal("3"),
) -> ContributionCalculationResult:
    return ContributionCalculationResult(
        contributory_wages=Decimal("100"),
        employee_rate=Decimal("12"),
        employee_epf=employee_epf,
        employer_total=employer_epf + eps,
        employer_epf=employer_epf,
        eps_contribution=eps,
        vpf_contribution=vpf,
        total_employee_contribution=employee_epf + vpf,
        total_employer_contribution=employer_epf + eps,
        warnings=[],
    )


def post(
    service: LedgerPostingService,
    *,
    contribution: Contribution | None = None,
    calculation_result: ContributionCalculationResult | None = None,
    source_record_id: str = "ECR-BATCH-1-ROW-1",
    member: Member | None = None,
    establishment: Establishment | None = None,
    correction_of_source_record_id: str | None = None,
):
    source_contribution = contribution or make_contribution()
    return service.post_contribution(
        member or make_member(uan=source_contribution.uan),
        establishment or make_establishment(),
        source_contribution,
        calculation_result or make_result(),
        source_record_id,
        correction_of_source_record_id=correction_of_source_record_id,
    )


def test_posts_all_four_credit_types_to_their_ledgers() -> None:
    service = LedgerPostingService()

    result = post(service)

    assert [
        (transaction.ledger_type, transaction.transaction_type)
        for transaction in result.transactions
    ] == [
        (LedgerType.EMPLOYEE_EPF, TransactionType.EMPLOYEE_EPF_CREDIT),
        (LedgerType.EMPLOYEE_EPF, TransactionType.VPF_CREDIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.EMPLOYER_EPF_CREDIT),
        (LedgerType.EPS, TransactionType.EPS_CREDIT),
    ]
    assert len(service.repository.state.transactions) == 4


def test_employee_epf_and_vpf_are_separate_and_added_once() -> None:
    result = post(LedgerPostingService())

    assert result.employee_snapshot.employee_epf_credit == Decimal("10")
    assert result.employee_snapshot.vpf_credit == Decimal("2")
    assert result.employee_snapshot.contribution_credit == Decimal("12")
    assert result.employee_snapshot.closing_balance == Decimal("12")


def test_posting_uses_following_month_not_remittance_date() -> None:
    service = LedgerPostingService()
    result = post(service)

    assert result.posting_month == date(2025, 2, 1)
    assert all(
        transaction.posting_date == date(2025, 2, 1)
        and transaction.posting_month == date(2025, 2, 1)
        for transaction in result.transactions
    )
    assert (
        service.repository.state.source_records["ECR-BATCH-1-ROW-1"].remittance_date
        == date(2025, 3, 10)
    )


def test_december_wages_are_posted_in_january_of_next_year() -> None:
    result = post(
        LedgerPostingService(),
        contribution=make_contribution(wage_month=date(2024, 12, 1)),
    )

    assert result.posting_month == date(2025, 1, 1)
    assert all(
        transaction.posting_date == date(2025, 1, 1)
        for transaction in result.transactions
    )


def test_multiple_source_rows_for_same_member_and_month_are_aggregated() -> None:
    service = LedgerPostingService()
    first = post(service, source_record_id="BATCH-1-ROW-1")
    second = post(
        service,
        source_record_id="BATCH-1-ROW-2",
        calculation_result=make_result(
            employee_epf=Decimal("20"),
            vpf=Decimal("4"),
            employer_epf=Decimal("14"),
            eps=Decimal("6"),
        ),
    )

    assert len(service.repository.state.transactions) == 8
    assert second.employee_snapshot.employee_epf_credit == Decimal("30")
    assert second.employee_snapshot.vpf_credit == Decimal("6")
    assert second.employee_snapshot.closing_balance == Decimal("36")
    assert second.employer_snapshot.employer_epf_credit == Decimal("21")
    assert second.employer_snapshot.closing_balance == Decimal("21")
    assert second.eps_snapshot.eps_credit == Decimal("9")
    assert second.eps_snapshot.closing_balance == Decimal("9")
    assert first.employee_snapshot.closing_balance == Decimal("12")


def test_retry_of_same_source_record_is_idempotent() -> None:
    service = LedgerPostingService()

    first = post(service)
    state_after_first = service.repository.state
    retry = post(service)

    assert len(service.repository.state.transactions) == 4
    assert retry.already_posted is True
    assert retry.transactions == first.transactions
    assert service.repository.state is state_after_first
    assert service.repository.state.wage_records["ECR-BATCH-1-ROW-1"].basic_plus_da == Decimal(
        "1200"
    )


def test_reused_transaction_id_with_different_data_is_a_conflict() -> None:
    service = LedgerPostingService()
    post(service)
    previous_state = service.repository.state

    with pytest.raises(LedgerPostingConflictError, match="conflicts"):
        post(
            service,
            calculation_result=make_result(employee_epf=Decimal("11")),
        )

    assert service.repository.state is previous_state
    assert len(service.repository.state.transactions) == 4


def test_rejects_source_record_id_reused_with_different_remittance_date() -> None:
    service = LedgerPostingService()
    post(service)
    previous_state = service.repository.state

    with pytest.raises(LedgerPostingConflictError, match="conflicts"):
        post(
            service,
            contribution=make_contribution(
                remittance_date=date(2025, 3, 11)
            ),
        )

    assert service.repository.state is previous_state


def test_rejects_source_record_id_reused_with_different_wage_data() -> None:
    service = LedgerPostingService()
    post(service)
    previous_state = service.repository.state
    corrected = replace(
        make_contribution(),
        basic_plus_da=Decimal("1250"),
    )

    with pytest.raises(LedgerPostingConflictError, match="conflicts"):
        post(service, contribution=corrected)

    assert service.repository.state is previous_state
    assert (
        service.repository.state.wage_records[
            "ECR-BATCH-1-ROW-1"
        ].basic_plus_da
        == Decimal("1200")
    )


def test_multiple_source_rows_are_retained_and_wage_conflict_is_detectable() -> None:
    service = LedgerPostingService()
    post(service, source_record_id="ECR-ROW-1")
    post(
        service,
        source_record_id="ECR-ROW-2",
        contribution=replace(
            make_contribution(),
            basic_plus_da=Decimal("1300"),
        ),
    )

    records = service.repository.wage_records_for_month(
        "001234567890", date(2025, 1, 1)
    )
    assert [record.source_record_id for record in records] == [
        "ECR-ROW-1",
        "ECR-ROW-2",
    ]
    assert [record.basic_plus_da for record in records] == [
        Decimal("1200"),
        Decimal("1300"),
    ]
    assert service.repository.conflicting_wage_months() == (
        ("001234567890", date(2025, 1, 1)),
    )


def test_matching_wages_from_multiple_source_rows_are_not_a_conflict() -> None:
    service = LedgerPostingService()
    post(service, source_record_id="ECR-ROW-1")
    post(service, source_record_id="ECR-ROW-2")

    assert len(
        service.repository.wage_records_for_month(
            "001234567890", date(2025, 1, 1)
        )
    ) == 2
    assert service.repository.conflicting_wage_months() == ()


def test_correction_link_is_retained_without_selecting_a_wage_record() -> None:
    service = LedgerPostingService()
    post(service, source_record_id="ECR-ROW-1")
    post(
        service,
        source_record_id="ECR-ROW-1-CORRECTED",
        correction_of_source_record_id="ECR-ROW-1",
        contribution=replace(
            make_contribution(),
            basic_plus_da=Decimal("1250"),
        ),
    )

    assert (
        service.repository.state.wage_records[
            "ECR-ROW-1-CORRECTED"
        ].correction_of_source_record_id
        == "ECR-ROW-1"
    )
    assert service.repository.conflicting_wage_months() == (
        ("001234567890", date(2025, 1, 1)),
    )


def test_carries_each_ledger_balance_into_the_next_month() -> None:
    service = LedgerPostingService()
    post(service, source_record_id="JAN-ROW")
    result = post(
        service,
        contribution=make_contribution(wage_month=date(2025, 2, 1)),
        source_record_id="FEB-ROW",
    )

    assert result.employee_snapshot.posting_month == date(2025, 3, 1)
    assert result.employee_snapshot.opening_balance == Decimal("12")
    assert result.employee_snapshot.closing_balance == Decimal("24")
    assert result.employer_snapshot.opening_balance == Decimal("7")
    assert result.employer_snapshot.closing_balance == Decimal("14")
    assert result.eps_snapshot.opening_balance == Decimal("3")
    assert result.eps_snapshot.closing_balance == Decimal("6")


def test_backdated_posting_rebuilds_all_later_months() -> None:
    service = LedgerPostingService()
    post(
        service,
        contribution=make_contribution(wage_month=date(2025, 3, 1)),
        source_record_id="MARCH-ROW",
    )
    post(
        service,
        contribution=make_contribution(wage_month=date(2025, 5, 1)),
        source_record_id="MAY-ROW",
    )

    backdated_result = post(
        service,
        contribution=make_contribution(wage_month=date(2025, 2, 1)),
        source_record_id="FEBRUARY-ROW",
    )

    march_snapshot = service.repository.state.employee_snapshots[
        ("001234567890", date(2025, 3, 1))
    ]
    april_snapshot = service.repository.state.employee_snapshots[
        ("001234567890", date(2025, 4, 1))
    ]
    may_snapshot = service.repository.state.employee_snapshots[
        ("001234567890", date(2025, 5, 1))
    ]
    june_snapshot = service.repository.state.employee_snapshots[
        ("001234567890", date(2025, 6, 1))
    ]

    assert backdated_result.posting_month == date(2025, 3, 1)
    assert march_snapshot.closing_balance == Decimal("12")
    assert april_snapshot.opening_balance == Decimal("12")
    assert april_snapshot.closing_balance == Decimal("24")
    assert may_snapshot.opening_balance == Decimal("24")
    assert may_snapshot.closing_balance == Decimal("24")
    assert june_snapshot.opening_balance == Decimal("24")
    assert june_snapshot.closing_balance == Decimal("36")


def test_snapshot_rebuild_preserves_existing_withdrawal_and_interest_transactions() -> None:
    existing_transactions = [
        LedgerTransaction(
            transaction_id="WITHDRAW-EMP",
            uan="001234567890",
            ledger_type=LedgerType.EMPLOYEE_EPF,
            transaction_type=TransactionType.WITHDRAWAL_DEBIT,
            posting_date=date(2025, 3, 10),
            posting_month=date(2025, 3, 1),
            amount=Decimal("5"),
        ),
        LedgerTransaction(
            transaction_id="WITHDRAW-ER",
            uan="001234567890",
            ledger_type=LedgerType.EMPLOYER_EPF,
            transaction_type=TransactionType.WITHDRAWAL_DEBIT,
            posting_date=date(2025, 3, 10),
            posting_month=date(2025, 3, 1),
            amount=Decimal("3"),
        ),
        *[
            LedgerTransaction(
                transaction_id=f"INTEREST-{ledger_type.value}",
                uan="001234567890",
                ledger_type=ledger_type,
                transaction_type=TransactionType.INTEREST_CREDIT,
                posting_date=date(2025, 3, 31),
                posting_month=date(2025, 3, 1),
                amount=Decimal("1"),
            )
            for ledger_type in LedgerType
        ],
    ]
    repository = InMemoryLedgerRepository()
    repository.state = replace(
        repository.state,
        transactions={
            transaction.transaction_id: transaction
            for transaction in existing_transactions
        },
    )
    service = LedgerPostingService(repository)

    result = post(
        service,
        contribution=make_contribution(wage_month=date(2025, 2, 1)),
        source_record_id="FEB-ROW",
    )

    assert result.employee_snapshot.withdrawal_debit == Decimal("5")
    assert result.employee_snapshot.interest_credit == Decimal("1")
    assert result.employee_snapshot.closing_balance == Decimal("8")
    assert result.employer_snapshot.withdrawal_debit == Decimal("3")
    assert result.employer_snapshot.interest_credit == Decimal("1")
    assert result.employer_snapshot.closing_balance == Decimal("5")
    assert result.eps_snapshot.withdrawal_debit == Decimal("0")
    assert result.eps_snapshot.interest_credit == Decimal("1")
    assert result.eps_snapshot.closing_balance == Decimal("4")


@pytest.mark.parametrize(
    ("contribution_uan", "member_uan", "establishment_id", "error", "message"),
    [
        (
            "009999999999",
            "001234567890",
            "EST-001",
            ValueError,
            "contribution UAN must match member UAN",
        ),
        (
            "001234567890",
            "001234567890",
            "EST-002",
            ValueError,
            "member establishment_id must match establishment ID",
        ),
    ],
)
def test_rejects_inconsistent_member_relationships(
    contribution_uan: str,
    member_uan: str,
    establishment_id: str,
    error: type[Exception],
    message: str,
) -> None:
    service = LedgerPostingService()
    with pytest.raises(error, match=message):
        post(
            service,
            contribution=make_contribution(uan=contribution_uan),
            member=make_member(uan=member_uan),
            establishment=make_establishment(establishment_id=establishment_id),
        )
    assert service.repository.state.transactions == {}


@pytest.mark.parametrize("source_record_id", ["", "  "])
def test_rejects_blank_source_record_id(source_record_id: str) -> None:
    service = LedgerPostingService()
    with pytest.raises(ValueError, match="source_record_id cannot be blank"):
        post(service, source_record_id=source_record_id)
    assert service.repository.state.transactions == {}


def test_rejects_wage_month_that_is_not_first_of_month() -> None:
    service = LedgerPostingService()
    with pytest.raises(ValueError, match="wage_month must be the first day"):
        post(
            service,
            contribution=make_contribution(wage_month=date(2025, 1, 2)),
        )
    assert service.repository.state.transactions == {}


@pytest.mark.parametrize(
    ("field", "amount", "error", "message"),
    [
        ("employee_epf", 10.0, TypeError, "must be a Decimal"),
        ("vpf", Decimal("-1"), ValueError, "cannot be negative"),
        ("employer_epf", Decimal("NaN"), ValueError, "must be finite"),
        ("eps", Decimal("Infinity"), ValueError, "must be finite"),
    ],
)
def test_invalid_result_amounts_are_rejected_before_posting(
    field: str,
    amount: Decimal | float,
    error: type[Exception],
    message: str,
) -> None:
    calculation_result = replace(
        make_result(),
        **{
            {
                "employee_epf": "employee_epf",
                "vpf": "vpf_contribution",
                "employer_epf": "employer_epf",
                "eps": "eps_contribution",
            }[field]: amount
        },
    )
    service = LedgerPostingService()

    with pytest.raises(error, match=message):
        post(service, calculation_result=calculation_result)

    assert service.repository.state.transactions == {}
    assert service.repository.state.source_records == {}
    assert service.repository.state.employee_snapshots == {}
    assert service.repository.state.employer_snapshots == {}
    assert service.repository.state.eps_snapshots == {}


def test_zero_value_contributions_create_four_identifiable_transactions() -> None:
    service = LedgerPostingService()
    result = post(
        service,
        calculation_result=make_result(
            employee_epf=Decimal("0"),
            vpf=Decimal("0"),
            employer_epf=Decimal("0"),
            eps=Decimal("0"),
        ),
    )

    assert len(result.transactions) == 4
    assert {transaction.amount for transaction in result.transactions} == {
        Decimal("0")
    }
    assert result.employee_snapshot.closing_balance == Decimal("0")
    assert result.employer_snapshot.closing_balance == Decimal("0")
    assert result.eps_snapshot.closing_balance == Decimal("0")


class FailingSnapshotRepository(InMemoryLedgerRepository):
    def build_snapshots(self, transactions):
        raise RuntimeError("simulated snapshot build failure")


def test_snapshot_failure_leaves_all_ledger_state_unchanged() -> None:
    repository = FailingSnapshotRepository()
    existing_wage_record = MemberWageRecord(
        uan="001234567890",
        wage_month=date(2024, 12, 1),
        basic_plus_da=Decimal("1100"),
        source_record_id="EXISTING-WAGE-ROW",
    )
    repository.state = replace(
        repository.state,
        wage_records={
            existing_wage_record.source_record_id: existing_wage_record
        },
    )
    service = LedgerPostingService(repository)
    previous_state = repository.state

    with pytest.raises(RuntimeError, match="simulated snapshot build failure"):
        post(service)

    assert repository.state is previous_state
    assert repository.state.transactions == {}
    assert repository.state.source_records == {}
    assert repository.state.wage_records == {
        "EXISTING-WAGE-ROW": existing_wage_record
    }
    assert repository.state.employee_snapshots == {}
    assert repository.state.employer_snapshots == {}
    assert repository.state.eps_snapshots == {}


def test_rebuilding_snapshots_does_not_mutate_previous_frozen_snapshot() -> None:
    service = LedgerPostingService()
    first = post(service, source_record_id="ROW-1")
    original_snapshot = first.employee_snapshot

    second = post(
        service,
        source_record_id="ROW-2",
        calculation_result=make_result(employee_epf=Decimal("20")),
    )

    assert original_snapshot.closing_balance == Decimal("12")
    assert second.employee_snapshot.closing_balance == Decimal("34")
    assert second.employee_snapshot is not original_snapshot
    with pytest.raises(FrozenInstanceError):
        original_snapshot.closing_balance = Decimal("99")  # type: ignore[misc]

"""Side-effect-free BR-09 eligibility and withdrawal ceiling assessments."""

from datetime import date
from decimal import Decimal
from typing import Iterable

from src.models.ledger_transaction import (
    LedgerType,
    TransactionType,
)
from src.models.member import Member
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
from src.services.ledger_posting_service import InMemoryLedgerRepository


ZERO = Decimal("0")
SIX = Decimal("6")
NINETY_PERCENT = Decimal("0.9")
MARRIAGE_EDUCATION_MAX_CLAIMS = 3
HOUSE_PURCHASE_MAX_CLAIMS = 1
HOUSE_PURCHASE_HISTORY_MONTHS = 36
LIMITED_CLAIM_CATEGORIES = {
    WithdrawalCategory.MARRIAGE,
    WithdrawalCategory.EDUCATION,
    WithdrawalCategory.HOUSE_PURCHASE,
}


class WithdrawalEligibilityError(ValueError):
    """Raised when assessment inputs are malformed or internally inconsistent."""


class WithdrawalEligibilityService:
    """Assess one claim using supplied history without mutating repository state.

    Balances are reconstructed from initial balances and ledger transactions
    through the claim's effective withdrawal date. No EPS amount is read.
    """

    def __init__(self, ledger_repository: InMemoryLedgerRepository) -> None:
        if not isinstance(ledger_repository, InMemoryLedgerRepository):
            raise TypeError(
                "ledger_repository must be an InMemoryLedgerRepository"
            )
        self.ledger_repository = ledger_repository

    def assess(
        self,
        member: Member,
        claim: WithdrawalClaim,
        *,
        claim_history: Iterable[WithdrawalClaim] | None = None,
        claim_history_complete: bool = False,
        attributable_employee_interest: Decimal | None = None,
    ) -> WithdrawalAssessment:
        """Return a deterministic assessment; do not write claim or ledger state."""
        self._validate_inputs(
            member,
            claim,
            claim_history,
            claim_history_complete,
            attributable_employee_interest,
        )

        history = self._validated_history(claim, claim_history)
        history_complete = claim_history_complete and history is not None
        history_records = history or ()
        claim_counts = (
            _claim_counts(history_records)
            if history_complete
            else ()
        )

        employee_balance, employee_ids = self._balance_as_of(
            claim.uan, LedgerType.EMPLOYEE_EPF, claim.effective_withdrawal_date
        )
        employer_balance, employer_ids = self._balance_as_of(
            claim.uan, LedgerType.EMPLOYER_EPF, claim.effective_withdrawal_date
        )
        total_balance = employee_balance + employer_balance
        transaction_ids = tuple(sorted(set(employee_ids + employer_ids)))
        audit_references = tuple(
            f"ledger-transaction:{transaction_id}"
            for transaction_id in transaction_ids
        )
        membership_days = (claim.claim_date - member.joining_date).days
        age_years = _completed_years(member.date_of_birth, claim.claim_date)

        common = {
            "claim_id": claim.claim_id,
            "uan": claim.uan,
            "category": claim.category,
            "claim_date": claim.claim_date,
            "effective_withdrawal_date": claim.effective_withdrawal_date,
            "posting_month": date(
                claim.effective_withdrawal_date.year,
                claim.effective_withdrawal_date.month,
                1,
            ),
            "membership_start_date": member.joining_date,
            "membership_duration_days": membership_days,
            "date_of_birth": member.date_of_birth,
            "age_as_of_date": claim.claim_date,
            "age_years": age_years,
            "historical_claim_counts": claim_counts,
            "employee_epf_balance": employee_balance,
            "employer_epf_balance": employer_balance,
            "total_drawable_balance": total_balance,
            "requested_amount": claim.requested_amount,
            "available_balance": total_balance,
            "source_transaction_ids": transaction_ids,
            "audit_references": audit_references,
            "rule_references": _rule_references(claim.category),
        }

        eligibility_reason = _eligibility_failure(
            claim.category,
            member.joining_date,
            claim.claim_date,
            age_years,
        )
        if eligibility_reason is not None:
            return _assessment(
                common,
                outcome=WithdrawalAssessmentOutcome.REJECTED,
                reason=eligibility_reason,
                basis="Eligibility requirements checked before amount calculation.",
            )

        if claim.category in LIMITED_CLAIM_CATEGORIES and not history_complete:
            return _assessment(
                common,
                outcome=WithdrawalAssessmentOutcome.INCOMPLETE,
                reason=(
                    "authoritative historical claim records are incomplete; "
                    "lifetime eligibility cannot be established"
                ),
                basis="Lifetime limits require complete authoritative claim history.",
                audit_references=common["audit_references"]
                + ("claim-history:incomplete",),
            )

        counts = dict(claim_counts)
        if claim.category in {
            WithdrawalCategory.MARRIAGE,
            WithdrawalCategory.EDUCATION,
        }:
            combined_count = (
                counts.get(WithdrawalCategory.MARRIAGE, 0)
                + counts.get(WithdrawalCategory.EDUCATION, 0)
            )
            if combined_count >= MARRIAGE_EDUCATION_MAX_CLAIMS:
                return _assessment(
                    common,
                    outcome=WithdrawalAssessmentOutcome.REJECTED,
                    reason="the combined marriage and education lifetime limit is reached",
                    basis="Only paid claims count toward the combined lifetime limit.",
                )
        elif claim.category is WithdrawalCategory.HOUSE_PURCHASE:
            if counts.get(WithdrawalCategory.HOUSE_PURCHASE, 0) >= (
                HOUSE_PURCHASE_MAX_CLAIMS
            ):
                return _assessment(
                    common,
                    outcome=WithdrawalAssessmentOutcome.REJECTED,
                    reason="the house-purchase lifetime limit is reached",
                    basis="Only paid claims count toward the lifetime limit.",
                )

        ceiling, components, incomplete_reason, wage_references = (
            self._category_ceiling(
                claim,
                employee_balance,
                total_balance,
                attributable_employee_interest,
            )
        )
        if incomplete_reason is not None:
            return _assessment(
                common,
                outcome=WithdrawalAssessmentOutcome.INCOMPLETE,
                reason=incomplete_reason,
                basis="The category ceiling cannot be calculated from confirmed inputs.",
                ceiling_components=components,
                audit_references=common["audit_references"] + wage_references,
            )
        if ceiling is None:
            raise WithdrawalEligibilityError(
                "category ceiling calculation returned no result"
            )

        complete_common = dict(common)
        complete_common["audit_references"] = (
            common["audit_references"] + wage_references
        )
        if claim.requested_amount > ceiling:
            return _assessment(
                complete_common,
                outcome=WithdrawalAssessmentOutcome.REJECTED,
                reason="requested amount exceeds the permitted category ceiling",
                basis=_ceiling_basis(claim.category),
                category_ceiling=ceiling,
                ceiling_components=components,
            )
        if claim.requested_amount > total_balance:
            return _assessment(
                complete_common,
                outcome=WithdrawalAssessmentOutcome.REJECTED,
                reason="requested amount exceeds the available drawable EPF balance",
                basis=_ceiling_basis(claim.category),
                category_ceiling=ceiling,
                ceiling_components=components,
            )

        employee_debit = min(claim.requested_amount, employee_balance)
        employer_debit = claim.requested_amount - employee_debit
        return _assessment(
            complete_common,
            outcome=WithdrawalAssessmentOutcome.APPROVED,
            reason=None,
            basis=_ceiling_basis(claim.category),
            category_ceiling=ceiling,
            ceiling_components=components,
            approved_amount=claim.requested_amount,
            employee_debit=employee_debit,
            employer_debit=employer_debit,
        )

    def _balance_as_of(
        self, uan: str, ledger_type: LedgerType, as_of_date: date
    ) -> tuple[Decimal, tuple[str, ...]]:
        state = self.ledger_repository.state
        balance = state.initial_balances.get((uan, ledger_type), ZERO)
        transaction_ids = []
        for transaction in state.transactions.values():
            if (
                transaction.uan == uan
                and transaction.ledger_type is ledger_type
                and transaction.posting_date <= as_of_date
            ):
                if (
                    transaction.transaction_type
                    is TransactionType.WITHDRAWAL_DEBIT
                ):
                    balance -= transaction.amount
                else:
                    balance += transaction.amount
                transaction_ids.append(transaction.transaction_id)
        if not balance.is_finite() or balance < ZERO:
            raise WithdrawalEligibilityError(
                f"available {ledger_type.value} balance is not finite and nonnegative"
            )
        return balance, tuple(transaction_ids)

    def _category_ceiling(
        self,
        claim: WithdrawalClaim,
        employee_balance: Decimal,
        total_balance: Decimal,
        attributable_interest: Decimal | None,
    ) -> tuple[
        Decimal | None,
        tuple[tuple[str, Decimal], ...],
        str | None,
        tuple[str, ...],
    ]:
        if claim.category is WithdrawalCategory.ILLNESS:
            if attributable_interest is None:
                return (
                    None,
                    (),
                    "attributable employee interest is required to calculate "
                    "the illness ceiling",
                    (),
                )
            six_times_share = employee_balance * SIX
            share_plus_interest = employee_balance + attributable_interest
            return (
                min(six_times_share, share_plus_interest),
                (
                    ("six_times_employee_share", six_times_share),
                    ("employee_share", employee_balance),
                    ("attributable_employee_interest", attributable_interest),
                    ("employee_share_plus_attributable_interest", share_plus_interest),
                ),
                None,
                (),
            )

        if claim.category in {
            WithdrawalCategory.MARRIAGE,
            WithdrawalCategory.EDUCATION,
        }:
            return (
                None,
                (),
                "the attributable-interest ceiling formula for marriage and "
                "education remains unresolved",
                (),
            )

        if claim.category is WithdrawalCategory.HOUSE_PURCHASE:
            wage_records = self.ledger_repository.state.wage_records.values()
            return _house_purchase_ceiling(
                claim,
                total_balance,
                tuple(wage_records),
            )

        ceiling = total_balance * NINETY_PERCENT
        return (
            ceiling,
            (("ninety_percent_total_drawable_epf", ceiling),),
            None,
            (),
        )

    @staticmethod
    def _validate_inputs(
        member: Member,
        claim: WithdrawalClaim,
        claim_history: Iterable[WithdrawalClaim] | None,
        claim_history_complete: bool,
        attributable_interest: Decimal | None,
    ) -> None:
        if not isinstance(member, Member):
            raise TypeError("member must be a Member")
        if not isinstance(claim, WithdrawalClaim):
            raise TypeError("claim must be a WithdrawalClaim")
        if not isinstance(claim_history_complete, bool):
            raise TypeError("claim_history_complete must be a boolean")
        if claim.uan != member.uan:
            raise WithdrawalEligibilityError("claim UAN must match member UAN")
        if not isinstance(member.uan, str):
            raise TypeError("member UAN must be a string")
        if not member.uan.strip():
            raise WithdrawalEligibilityError("member UAN cannot be blank")
        if type(member.joining_date) is not date:
            raise TypeError("member joining_date must be a datetime.date")
        if type(member.date_of_birth) is not date:
            raise TypeError("member date_of_birth must be a datetime.date")
        if member.joining_date > claim.claim_date:
            raise WithdrawalEligibilityError(
                "member joining_date cannot follow the claim date"
            )
        if member.date_of_birth > claim.claim_date:
            raise WithdrawalEligibilityError(
                "member date_of_birth cannot follow the claim date"
            )
        if claim.effective_withdrawal_date < claim.claim_date:
            raise WithdrawalEligibilityError(
                "effective_withdrawal_date cannot precede claim_date"
            )
        if claim_history is not None and isinstance(claim_history, (str, bytes)):
            raise TypeError("claim_history must be an iterable of WithdrawalClaim")
        if attributable_interest is not None:
            _validate_nonnegative_decimal(
                "attributable_employee_interest", attributable_interest
            )

    @staticmethod
    def _validated_history(
        claim: WithdrawalClaim,
        claim_history: Iterable[WithdrawalClaim] | None,
    ) -> tuple[WithdrawalClaim, ...] | None:
        if claim_history is None:
            return None
        records = tuple(claim_history)
        by_id: dict[str, WithdrawalClaim] = {}
        for record in records:
            if not isinstance(record, WithdrawalClaim):
                raise TypeError(
                    "claim_history entries must be WithdrawalClaim instances"
                )
            if record.uan != claim.uan:
                continue
            if record.claim_id == claim.claim_id:
                continue
            existing = by_id.get(record.claim_id)
            if existing is not None and existing != record:
                return None
            by_id[record.claim_id] = record
        return tuple(by_id.values())


def _assessment(
    common: dict[str, object],
    *,
    outcome: WithdrawalAssessmentOutcome,
    reason: str | None,
    basis: str,
    category_ceiling: Decimal | None = None,
    ceiling_components: tuple[tuple[str, Decimal], ...] = (),
    audit_references: tuple[str, ...] | None = None,
    approved_amount: Decimal | None = None,
    employee_debit: Decimal = ZERO,
    employer_debit: Decimal = ZERO,
) -> WithdrawalAssessment:
    values = dict(common)
    if audit_references is not None:
        values["audit_references"] = audit_references
    return WithdrawalAssessment(
        **values,
        outcome=outcome,
        reason=reason,
        calculation_basis=basis,
        category_ceiling=category_ceiling,
        ceiling_components=ceiling_components,
        approved_amount=approved_amount,
        employee_debit=employee_debit,
        employer_debit=employer_debit,
    )


def _eligibility_failure(
    category: WithdrawalCategory,
    joining_date: date,
    claim_date: date,
    age_years: int,
) -> str | None:
    if category in {
        WithdrawalCategory.MARRIAGE,
        WithdrawalCategory.EDUCATION,
    } and claim_date < _anniversary(joining_date, 7):
        return "seven years of membership are required"
    if (
        category is WithdrawalCategory.HOUSE_PURCHASE
        and claim_date < _anniversary(joining_date, 5)
    ):
        return "five years of membership are required"
    if category is WithdrawalCategory.PRE_RETIREMENT and age_years < 54:
        return "member must have attained 54 years of age"
    return None


def _anniversary(start_date: date, years: int) -> date:
    year = start_date.year + years
    try:
        return date(year, start_date.month, start_date.day)
    except ValueError:
        if start_date.month == 2 and start_date.day == 29:
            return date(year, 3, 1)
        raise


def _completed_years(start_date: date, as_of_date: date) -> int:
    years = as_of_date.year - start_date.year
    if as_of_date < _anniversary(start_date, years):
        years -= 1
    return years


def _claim_counts(
    history: tuple[WithdrawalClaim, ...],
) -> tuple[tuple[WithdrawalCategory, int], ...]:
    counts = {category: 0 for category in WithdrawalCategory}
    for record in history:
        if record.status is WithdrawalClaimStatus.PAID:
            counts[record.category] += 1
    return tuple((category, counts[category]) for category in WithdrawalCategory)


def _house_purchase_ceiling(
    claim: WithdrawalClaim,
    total_balance: Decimal,
    wage_records: tuple[MemberWageRecord, ...],
) -> tuple[
    Decimal | None,
    tuple[tuple[str, Decimal], ...],
    str | None,
    tuple[str, ...],
]:
    claim_month = date(claim.claim_date.year, claim.claim_date.month, 1)
    latest_month = _previous_month(claim_month)
    months = tuple(
        _month_offset(latest_month, -offset)
        for offset in range(HOUSE_PURCHASE_HISTORY_MONTHS - 1, -1, -1)
    )
    records_by_month: dict[date, list[MemberWageRecord]] = {
        month: [] for month in months
    }
    for record in wage_records:
        if record.uan == claim.uan and record.wage_month in records_by_month:
            records_by_month[record.wage_month].append(record)

    monthly_amounts: list[Decimal] = []
    sources: list[str] = []
    for month in months:
        records = records_by_month[month]
        if not records:
            return (
                None,
                (),
                f"complete Basic + DA history is missing for {month:%Y-%m}",
                (),
            )
        amounts = {record.basic_plus_da for record in records}
        if len(amounts) != 1:
            return (
                None,
                (),
                f"conflicting Basic + DA records exist for {month:%Y-%m}",
                (),
            )
        monthly_amounts.append(next(iter(amounts)))
        sources.extend(
            f"wage-record:{record.source_record_id}"
            for record in sorted(
                records, key=lambda item: item.source_record_id
            )
        )

    salary_ceiling = sum(monthly_amounts, ZERO)
    ceiling = min(salary_ceiling, total_balance)
    return (
        ceiling,
        (
            ("latest_36_months_basic_plus_da", salary_ceiling),
            ("total_drawable_epf_balance", total_balance),
        ),
        None,
        (
            f"wage-window:{months[0]:%Y-%m}:{months[-1]:%Y-%m}",
            *sources,
        ),
    )


def _previous_month(month: date) -> date:
    if month.month == 1:
        return date(month.year - 1, 12, 1)
    return date(month.year, month.month - 1, 1)


def _month_offset(month: date, offset: int) -> date:
    month_index = month.year * 12 + month.month - 1 + offset
    year, month_zero_based = divmod(month_index, 12)
    return date(year, month_zero_based + 1, 1)


def _rule_references(category: WithdrawalCategory) -> tuple[str, ...]:
    return ("BR-09", "BR-12", f"BR-09:{category.value}")


def _ceiling_basis(category: WithdrawalCategory) -> str:
    if category is WithdrawalCategory.ILLNESS:
        return (
            "min(6 * employee EPF balance, employee EPF balance + "
            "attributable employee interest)"
        )
    if category in {
        WithdrawalCategory.MARRIAGE,
        WithdrawalCategory.EDUCATION,
    }:
        return (
            "Incomplete: attributable-interest ceiling formula remains unresolved."
        )
    if category is WithdrawalCategory.HOUSE_PURCHASE:
        return (
            "min(sum of the latest 36 complete monthly Basic + DA records, "
            "employee EPF + employer EPF balance)"
        )
    return "90% of employee EPF + employer EPF balance; EPS excluded."


def _validate_nonnegative_decimal(field_name: str, amount: Decimal) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if amount < ZERO:
        raise ValueError(f"{field_name} cannot be negative")

"""Atomically post approved BR-09 withdrawals to the EPF ledgers."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Iterable

from src.models.ledger import (
    EmployeeEPFMonthlyLedgerRecord,
    EmployerEPFMonthlyLedgerRecord,
)
from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)
from src.models.member import Member
from src.models.withdrawal_assessment import (
    WithdrawalAssessment,
    WithdrawalAssessmentOutcome,
)
from src.models.withdrawal_claim import (
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingState,
)
from src.services.withdrawal_eligibility_service import (
    WithdrawalEligibilityService,
)


class WithdrawalPostingError(ValueError):
    """Base error for a withdrawal that cannot be safely posted."""


class WithdrawalNotEligibleError(WithdrawalPostingError):
    """Raised when eligibility is rejected or incomplete."""

    def __init__(self, assessment: WithdrawalAssessment) -> None:
        self.assessment = assessment
        super().__init__(assessment.reason or "withdrawal is not eligible")


class WithdrawalClaimConflictError(WithdrawalPostingError):
    """Raised when a claim ID is reused with conflicting content."""


class WithdrawalInterestConflictError(WithdrawalPostingError):
    """Raised when posting would invalidate already-credited annual interest."""


class WithdrawalRepositoryConflictError(WithdrawalPostingError):
    """Raised when existing transaction or repository data conflicts."""


@dataclass(frozen=True)
class WithdrawalPostingResult:
    """Committed paid claim, eligibility assessment, and rebuilt snapshots."""

    claim: WithdrawalClaim
    assessment: WithdrawalAssessment
    transactions: tuple[LedgerTransaction, ...]
    employee_snapshot: EmployeeEPFMonthlyLedgerRecord
    employer_snapshot: EmployerEPFMonthlyLedgerRecord
    already_posted: bool


class WithdrawalService:
    """Assess and atomically post one withdrawal without touching EPS."""

    def __init__(
        self,
        repository: InMemoryLedgerRepository,
        eligibility_service: WithdrawalEligibilityService | None = None,
    ) -> None:
        if not isinstance(repository, InMemoryLedgerRepository):
            raise TypeError("repository must be an InMemoryLedgerRepository")
        if eligibility_service is not None and not isinstance(
            eligibility_service, WithdrawalEligibilityService
        ):
            raise TypeError(
                "eligibility_service must be a WithdrawalEligibilityService"
            )
        self.repository = repository
        self.eligibility_service = eligibility_service or (
            WithdrawalEligibilityService(repository)
        )
        if self.eligibility_service.ledger_repository is not repository:
            raise ValueError(
                "eligibility_service must use the same ledger repository"
            )

    def post_withdrawal(
        self,
        member: Member,
        claim: WithdrawalClaim,
        *,
        claim_history: Iterable[WithdrawalClaim] | None = None,
        claim_history_complete: bool = False,
        attributable_employee_interest: Decimal | None = None,
    ) -> WithdrawalPostingResult:
        """Assess, stage, and commit a paid withdrawal as one state replacement."""
        self._validate_claim(member, claim, claim_history_complete)
        state = self.repository.state
        existing_claim = state.withdrawal_claims.get(claim.claim_id)
        if existing_claim is not None:
            return self._idempotent_result(state, existing_claim, claim)
        if claim.status is not WithdrawalClaimStatus.PENDING:
            raise WithdrawalPostingError(
                "only a pending claim can be submitted for withdrawal posting"
            )

        supplied_history = self._merge_claim_history(
            state.withdrawal_claims,
            claim_history,
            claim,
        )
        effective_history_complete = (
            state.withdrawal_claim_history_complete.get(claim.uan, False)
            or claim_history_complete
        )
        assessment = self.eligibility_service.assess(
            member,
            claim,
            claim_history=tuple(supplied_history.values()),
            claim_history_complete=effective_history_complete,
            attributable_employee_interest=attributable_employee_interest,
        )
        if assessment.outcome is not WithdrawalAssessmentOutcome.APPROVED:
            raise WithdrawalNotEligibleError(assessment)
        self._validate_assessment(claim, assessment)
        self._reject_posted_interest_conflicts(claim)

        paid_claim = replace(claim, status=WithdrawalClaimStatus.PAID)
        transactions = self._make_debit_transactions(claim, assessment)
        staged_transactions = dict(state.transactions)
        for transaction in transactions:
            existing = staged_transactions.get(transaction.transaction_id)
            if existing is not None:
                raise WithdrawalRepositoryConflictError(
                    f"withdrawal transaction ID {transaction.transaction_id!r} "
                    "already exists without a matching claim record"
                )
            staged_transactions[transaction.transaction_id] = transaction

        employee_snapshots, employer_snapshots, eps_snapshots = (
            self.repository.build_snapshots(staged_transactions)
        )
        self._validate_rebuilt_snapshots(
            claim, employee_snapshots, employer_snapshots
        )
        snapshot_key = (
            claim.uan,
            _month_start(claim.effective_withdrawal_date),
        )
        try:
            employee_snapshot = employee_snapshots[snapshot_key]
            employer_snapshot = employer_snapshots[snapshot_key]
        except KeyError as error:
            raise WithdrawalPostingError(
                "rebuilt ledger snapshots are missing the withdrawal month"
            ) from error

        staged_claims = dict(state.withdrawal_claims)
        staged_claims.update(supplied_history)
        staged_claims[claim.claim_id] = paid_claim
        staged_assessments = dict(state.withdrawal_assessments)
        staged_assessments[claim.claim_id] = assessment
        staged_completeness = dict(
            state.withdrawal_claim_history_complete
        )
        staged_completeness[claim.uan] = effective_history_complete
        staged_state = LedgerPostingState(
            transactions=staged_transactions,
            source_records=dict(state.source_records),
            wage_records=dict(state.wage_records),
            withdrawal_claims=staged_claims,
            withdrawal_assessments=staged_assessments,
            withdrawal_claim_history_complete=staged_completeness,
            initial_balances=dict(state.initial_balances),
            employee_snapshots=employee_snapshots,
            employer_snapshots=employer_snapshots,
            eps_snapshots=eps_snapshots,
        )

        if self.repository.state is not state:
            raise WithdrawalRepositoryConflictError(
                "ledger repository changed during withdrawal assessment"
            )
        self.repository.state = staged_state
        return WithdrawalPostingResult(
            claim=paid_claim,
            assessment=assessment,
            transactions=transactions,
            employee_snapshot=employee_snapshot,
            employer_snapshot=employer_snapshot,
            already_posted=False,
        )

    @staticmethod
    def _validate_claim(
        member: Member,
        claim: WithdrawalClaim,
        claim_history_complete: bool,
    ) -> None:
        if not isinstance(member, Member):
            raise TypeError("member must be a Member")
        if not isinstance(claim, WithdrawalClaim):
            raise TypeError("claim must be a WithdrawalClaim")
        if not isinstance(claim_history_complete, bool):
            raise TypeError("claim_history_complete must be a boolean")
        if member.uan != claim.uan:
            raise WithdrawalPostingError("claim UAN must match member UAN")

    @staticmethod
    def _merge_claim_history(
        stored_claims: dict[str, WithdrawalClaim],
        claim_history: Iterable[WithdrawalClaim] | None,
        current_claim: WithdrawalClaim,
    ) -> dict[str, WithdrawalClaim]:
        merged = dict(stored_claims)
        if claim_history is not None:
            if isinstance(claim_history, (str, bytes)):
                raise TypeError(
                    "claim_history must be an iterable of WithdrawalClaim"
                )
            for historical_claim in claim_history:
                if not isinstance(historical_claim, WithdrawalClaim):
                    raise TypeError(
                        "claim_history entries must be WithdrawalClaim instances"
                    )
                if historical_claim.uan != current_claim.uan:
                    continue
                if historical_claim.claim_id == current_claim.claim_id:
                    if not _same_claim_request(historical_claim, current_claim):
                        raise WithdrawalClaimConflictError(
                            "claim history reuses the current claim ID with "
                            "different data"
                        )
                    continue
                existing = merged.get(historical_claim.claim_id)
                if existing is not None and existing != historical_claim:
                    raise WithdrawalClaimConflictError(
                        f"historical claim ID {historical_claim.claim_id!r} "
                        "has conflicting data"
                    )
                merged[historical_claim.claim_id] = historical_claim
        return {
            claim_id: historical_claim
            for claim_id, historical_claim in merged.items()
            if historical_claim.uan == current_claim.uan
        }

    @staticmethod
    def _validate_assessment(
        claim: WithdrawalClaim, assessment: WithdrawalAssessment
    ) -> None:
        if (
            assessment.claim_id != claim.claim_id
            or assessment.uan != claim.uan
            or assessment.category is not claim.category
            or assessment.claim_date != claim.claim_date
            or assessment.effective_withdrawal_date
            != claim.effective_withdrawal_date
            or assessment.requested_amount != claim.requested_amount
        ):
            raise WithdrawalPostingError(
                "eligibility assessment does not match the submitted claim"
            )
        if assessment.approved_amount != claim.requested_amount:
            raise WithdrawalPostingError(
                "approved amount must equal the requested amount"
            )
        if (
            assessment.employee_debit + assessment.employer_debit
            != assessment.approved_amount
        ):
            raise WithdrawalPostingError(
                "employee and employer debits must equal approved amount"
            )
        if assessment.employee_debit > assessment.employee_epf_balance:
            raise WithdrawalPostingError(
                "employee debit exceeds the employee EPF balance"
            )
        if assessment.employer_debit > assessment.employer_epf_balance:
            raise WithdrawalPostingError(
                "employer debit exceeds the employer EPF balance"
            )

    @staticmethod
    def _make_debit_transactions(
        claim: WithdrawalClaim, assessment: WithdrawalAssessment
    ) -> tuple[LedgerTransaction, ...]:
        posting_month = _month_start(claim.effective_withdrawal_date)
        details = (
            (LedgerType.EMPLOYEE_EPF, assessment.employee_debit),
            (LedgerType.EMPLOYER_EPF, assessment.employer_debit),
        )
        return tuple(
            LedgerTransaction(
                transaction_id=_withdrawal_transaction_id(
                    claim.claim_id, ledger_type
                ),
                uan=claim.uan,
                ledger_type=ledger_type,
                transaction_type=TransactionType.WITHDRAWAL_DEBIT,
                posting_date=claim.effective_withdrawal_date,
                posting_month=posting_month,
                amount=amount,
                source_wage_month=None,
                claim_id=claim.claim_id,
            )
            for ledger_type, amount in details
            if amount > Decimal("0")
        )

    def _reject_posted_interest_conflicts(self, claim: WithdrawalClaim) -> None:
        for transaction in self.repository.state.transactions.values():
            if (
                transaction.uan != claim.uan
                or transaction.ledger_type
                not in {LedgerType.EMPLOYEE_EPF, LedgerType.EMPLOYER_EPF}
                or transaction.transaction_type
                is not TransactionType.INTEREST_CREDIT
                or transaction.posting_date < claim.effective_withdrawal_date
            ):
                continue
            interest_period_end = date(transaction.posting_date.year, 2, 1)
            if _month_start(claim.effective_withdrawal_date) <= interest_period_end:
                raise WithdrawalInterestConflictError(
                    "withdrawal would change the balance basis of an already "
                    "posted BR-06 annual-interest credit; controlled "
                    "reversal/recalculation is not implemented"
                )

    @staticmethod
    def _validate_rebuilt_snapshots(
        claim: WithdrawalClaim,
        employee_snapshots: dict[
            tuple[str, date], EmployeeEPFMonthlyLedgerRecord
        ],
        employer_snapshots: dict[
            tuple[str, date], EmployerEPFMonthlyLedgerRecord
        ],
    ) -> None:
        withdrawal_month = _month_start(claim.effective_withdrawal_date)
        for snapshots in (employee_snapshots, employer_snapshots):
            for (uan, posting_month), snapshot in snapshots.items():
                if uan == claim.uan and posting_month >= withdrawal_month:
                    if (
                        snapshot.opening_balance < Decimal("0")
                        or snapshot.closing_balance < Decimal("0")
                    ):
                        raise WithdrawalPostingError(
                            "withdrawal would create a negative EPF balance"
                        )

    def _idempotent_result(
        self,
        state: LedgerPostingState,
        stored_claim: WithdrawalClaim,
        submitted_claim: WithdrawalClaim,
    ) -> WithdrawalPostingResult:
        if (
            submitted_claim.status is not WithdrawalClaimStatus.PENDING
            or stored_claim.status is not WithdrawalClaimStatus.PAID
            or not _same_claim_request(stored_claim, submitted_claim)
        ):
            raise WithdrawalClaimConflictError(
                f"claim ID {submitted_claim.claim_id!r} is already used "
                "for different claim data"
            )
        assessment = state.withdrawal_assessments.get(submitted_claim.claim_id)
        if assessment is None:
            raise WithdrawalRepositoryConflictError(
                "stored withdrawal claim has no assessment"
            )
        try:
            self._validate_assessment(submitted_claim, assessment)
        except WithdrawalPostingError as error:
            raise WithdrawalRepositoryConflictError(
                "stored withdrawal assessment conflicts with its claim"
            ) from error
        if assessment.outcome is not WithdrawalAssessmentOutcome.APPROVED:
            raise WithdrawalRepositoryConflictError(
                "stored withdrawal assessment is not approved"
            )
        expected_transactions = self._make_debit_transactions(
            submitted_claim, assessment
        )
        try:
            transactions = tuple(
                state.transactions[transaction.transaction_id]
                for transaction in expected_transactions
            )
        except KeyError as error:
            raise WithdrawalRepositoryConflictError(
                "stored withdrawal claim is missing a debit transaction"
            ) from error
        for expected, actual in zip(expected_transactions, transactions):
            if actual != expected:
                raise WithdrawalRepositoryConflictError(
                    "stored withdrawal transaction does not match its claim"
                )
        snapshot_key = (
            submitted_claim.uan,
            _month_start(submitted_claim.effective_withdrawal_date),
        )
        try:
            employee_snapshot = state.employee_snapshots[snapshot_key]
            employer_snapshot = state.employer_snapshots[snapshot_key]
        except KeyError as error:
            raise WithdrawalRepositoryConflictError(
                "stored withdrawal is missing its monthly snapshots"
            ) from error
        return WithdrawalPostingResult(
            claim=stored_claim,
            assessment=assessment,
            transactions=transactions,
            employee_snapshot=employee_snapshot,
            employer_snapshot=employer_snapshot,
            already_posted=True,
        )


def _same_claim_request(
    stored_claim: WithdrawalClaim, submitted_claim: WithdrawalClaim
) -> bool:
    return replace(stored_claim, status=submitted_claim.status) == submitted_claim


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def _withdrawal_transaction_id(
    claim_id: str, ledger_type: LedgerType
) -> str:
    return (
        f"WITHDRAWAL:{len(claim_id)}:{claim_id}:{ledger_type.value}"
    )

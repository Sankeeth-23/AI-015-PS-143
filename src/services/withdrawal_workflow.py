"""Atomically process a batch of validated withdrawal claims."""

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from src.models.member import Member
from src.models.withdrawal_claim import WithdrawalClaim
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.withdrawal_service import (
    WithdrawalPostingResult,
    WithdrawalService,
)


class WithdrawalWorkflowError(ValueError):
    """A claim failed within a withdrawal batch."""

    def __init__(self, claim_id: str | None, message: str) -> None:
        self.claim_id = claim_id
        location = f"claim {claim_id!r}" if claim_id is not None else "claim batch"
        super().__init__(f"{location}: {message}")


@dataclass(frozen=True)
class WithdrawalRequest:
    """Claim, member, history, and unresolved interest input for one posting."""

    member: Member
    claim: WithdrawalClaim
    claim_history: tuple[WithdrawalClaim, ...] | None = None
    claim_history_complete: bool = False
    attributable_employee_interest: Decimal | None = None


@dataclass(frozen=True)
class WithdrawalWorkflowResult:
    """Posting results returned in request order after a successful batch."""

    postings: tuple[WithdrawalPostingResult, ...]


class WithdrawalWorkflow:
    """Run existing withdrawal services against staged repository state."""

    def __init__(self, repository: InMemoryLedgerRepository) -> None:
        if not isinstance(repository, InMemoryLedgerRepository):
            raise TypeError("repository must be an InMemoryLedgerRepository")
        self._repository = repository

    def process(
        self,
        requests: Iterable[WithdrawalRequest],
    ) -> WithdrawalWorkflowResult:
        """Commit staged claim and ledger state only after every claim succeeds."""
        staged_repository = InMemoryLedgerRepository(
            initial_balances=deepcopy(
                self._repository.state.initial_balances
            )
        )
        staged_repository.state = deepcopy(self._repository.state)
        staged_service = WithdrawalService(staged_repository)
        results: list[WithdrawalPostingResult] = []

        for request in requests:
            claim_id = (
                request.claim.claim_id
                if isinstance(request, WithdrawalRequest)
                and isinstance(request.claim, WithdrawalClaim)
                else None
            )
            try:
                if not isinstance(request, WithdrawalRequest):
                    raise TypeError(
                        "each request must be a WithdrawalRequest"
                    )
                results.append(
                    staged_service.post_withdrawal(
                        request.member,
                        request.claim,
                        claim_history=request.claim_history,
                        claim_history_complete=request.claim_history_complete,
                        attributable_employee_interest=(
                            request.attributable_employee_interest
                        ),
                    )
                )
            except (TypeError, ValueError, ArithmeticError) as error:
                raise WithdrawalWorkflowError(claim_id, str(error)) from error

        workflow_result = WithdrawalWorkflowResult(postings=tuple(results))
        if any(not result.already_posted for result in results):
            self._repository.state = staged_repository.state
        return workflow_result

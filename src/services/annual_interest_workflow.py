"""Atomically process annual interest for a batch of members."""

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from src.services.annual_interest_service import (
    AnnualInterestResult,
    AnnualInterestService,
)
from src.services.ledger_posting_service import InMemoryLedgerRepository


class AnnualInterestWorkflowError(ValueError):
    """A member's annual interest could not be calculated or posted."""

    def __init__(self, uan: str, message: str) -> None:
        self.uan = uan
        super().__init__(f"annual interest failed for member {uan!r}: {message}")


@dataclass(frozen=True)
class AnnualInterestWorkflowResult:
    """Annual-interest results for all members processed in one batch."""

    financial_year_start: int
    annual_interest_rate: Decimal
    member_results: tuple[AnnualInterestResult, ...]


class AnnualInterestWorkflow:
    """Calculate all requested members before replacing live repository state."""

    def __init__(self, repository: InMemoryLedgerRepository) -> None:
        if not isinstance(repository, InMemoryLedgerRepository):
            raise TypeError("repository must be an InMemoryLedgerRepository")
        self._repository = repository

    def process(
        self,
        member_uans: Iterable[str],
        *,
        financial_year_start: int,
        annual_interest_rate: Decimal,
    ) -> AnnualInterestWorkflowResult:
        """Process each member on staged state and commit only after success."""
        staged_repository = InMemoryLedgerRepository(
            initial_balances=deepcopy(
                self._repository.state.initial_balances
            )
        )
        staged_repository.state = deepcopy(self._repository.state)
        results: list[AnnualInterestResult] = []

        for uan in member_uans:
            try:
                results.append(
                    AnnualInterestService(staged_repository).calculate_and_post(
                        uan,
                        financial_year_start,
                        annual_interest_rate,
                    )
                )
            except (TypeError, ValueError, ArithmeticError) as error:
                raise AnnualInterestWorkflowError(uan, str(error)) from error

        if any(not result.already_posted for result in results):
            self._repository.state = staged_repository.state
        return AnnualInterestWorkflowResult(
            financial_year_start=financial_year_start,
            annual_interest_rate=annual_interest_rate,
            member_results=tuple(results),
        )

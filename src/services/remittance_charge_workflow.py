"""Atomically assess a batch of full-settlement remittance events."""

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from src.models.remittance import Remittance
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
    RemittanceChargeResult,
    RemittanceChargeService,
)


class RemittanceChargeWorkflowError(ValueError):
    """A remittance event failed assessment within a batch."""

    def __init__(self, event_id: str | None, message: str) -> None:
        self.event_id = event_id
        location = (
            f"remittance event {event_id!r}" if event_id is not None
            else "remittance batch"
        )
        super().__init__(f"{location}: {message}")


@dataclass(frozen=True)
class RemittanceAssessmentRequest:
    """Explicit payment and amount-due data for one source ECR row."""

    remittance: Remittance
    amount_due: Decimal
    section_7q_delay_days: int | None


@dataclass(frozen=True)
class RemittanceChargeWorkflowResult:
    """Assessment results in the same order as the requested events."""

    assessments: tuple[RemittanceChargeResult, ...]


class RemittanceChargeWorkflow:
    """Assess many remittances against staged, separate charge state."""

    def __init__(
        self,
        repository: InMemoryRemittanceChargeRepository,
    ) -> None:
        if not isinstance(repository, InMemoryRemittanceChargeRepository):
            raise TypeError(
                "repository must be an InMemoryRemittanceChargeRepository"
            )
        self._repository = repository

    def process(
        self,
        requests: Iterable[RemittanceAssessmentRequest],
        *,
        day_count_basis: int,
    ) -> RemittanceChargeWorkflowResult:
        """Commit assessments only after every requested event succeeds.

        Payment dates and amounts, amount due, day-count basis, and any
        Section 7Q delay interval are caller-supplied. The existing assessor
        remains the sole source of BR-08 calculations and validation.
        """
        staged_repository = InMemoryRemittanceChargeRepository()
        staged_repository.state = deepcopy(self._repository.state)
        staged_service = RemittanceChargeService(staged_repository)
        results: list[RemittanceChargeResult] = []

        for request in requests:
            event_id = (
                request.remittance.remittance_event_id
                if isinstance(request, RemittanceAssessmentRequest)
                and isinstance(request.remittance, Remittance)
                else None
            )
            try:
                if not isinstance(request, RemittanceAssessmentRequest):
                    raise TypeError(
                        "each request must be a RemittanceAssessmentRequest"
                    )
                results.append(
                    staged_service.assess_remittance(
                        request.remittance,
                        request.amount_due,
                        day_count_basis=day_count_basis,
                        section_7q_delay_days=request.section_7q_delay_days,
                    )
                )
            except (TypeError, ValueError, ArithmeticError) as error:
                raise RemittanceChargeWorkflowError(
                    event_id, str(error)
                ) from error

        if any(not result.already_assessed for result in results):
            self._repository.state = staged_repository.state
        return RemittanceChargeWorkflowResult(assessments=tuple(results))

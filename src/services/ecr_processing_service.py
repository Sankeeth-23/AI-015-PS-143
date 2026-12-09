"""Calculate and stage validated ECR rows before committing ledger state."""

from copy import deepcopy
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Sequence

from src.models.contribution import Contribution
from src.services.contribution_service import calculate_contribution
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingConflictError,
    LedgerPostingResult,
    LedgerPostingService,
)
from src.services.registration_service import RegistrationService
from src.utils.csv_inputs import read_ecr_csv
from src.utils.csv_reader import CsvInputError
from src.utils.input_schemas import ECRInput


class ECRProcessingError(ValueError):
    """An ECR record could not be resolved, calculated, or posted."""

    def __init__(
        self,
        message: str,
        *,
        record_number: int | None = None,
        filename: str | None = None,
    ) -> None:
        self.record_number = record_number
        self.filename = filename
        location = filename or "ECR records"
        if record_number is not None:
            location = f"{location}, record {record_number}"
        super().__init__(f"{location}: {message}")


@dataclass(frozen=True)
class ECRProcessingResult:
    """Results for each successfully calculated and posted source record."""

    postings: tuple[LedgerPostingResult, ...]


class ECRProcessingService:
    """Resolve, calculate, and atomically post validated ECR records."""

    def __init__(
        self,
        registration_service: RegistrationService,
        posting_service: LedgerPostingService,
    ) -> None:
        self._registration_service = registration_service
        self._posting_service = posting_service

    def process_csv(
        self,
        path: str | Path,
        *,
        wages_at_joining: Mapping[str, Decimal],
        source_batch_id: str | None = None,
    ) -> ECRProcessingResult:
        """Parse an ECR CSV with the existing reader, then process its records."""
        try:
            records = read_ecr_csv(path)
        except CsvInputError:
            raise
        return self.process_records(
            records,
            wages_at_joining=wages_at_joining,
            source_batch_id=source_batch_id,
            filename=Path(path).name,
        )

    def process_records(
        self,
        records: Sequence[ECRInput],
        *,
        wages_at_joining: Mapping[str, Decimal],
        source_batch_id: str | None = None,
        filename: str | None = None,
    ) -> ECRProcessingResult:
        """Process records against a staged repository and commit once complete.

        For rows without a source-provided ID, ``source_batch_id`` is required.
        Their provisional IDs use the row's one-based ordinal in ``records``.
        """
        state = self._posting_service.repository.state
        staged_repository = InMemoryLedgerRepository(
            initial_balances=deepcopy(state.initial_balances)
        )
        staged_repository.state = deepcopy(state)
        staged_posting_service = LedgerPostingService(staged_repository)
        postings: list[LedgerPostingResult] = []

        for record_number, ecr_input in enumerate(records, start=1):
            contribution = ecr_input.contribution
            source_record_id = ecr_input.source_record_id
            if source_record_id is None:
                if (
                    not isinstance(source_batch_id, str)
                    or not source_batch_id.strip()
                ):
                    raise ECRProcessingError(
                        "source_record_id is missing; provide a stable "
                        "source_batch_id to use the provisional record-order "
                        "fallback",
                        record_number=record_number,
                        filename=filename,
                    )
                source_record_id = (
                    f"{source_batch_id}-ROW-{record_number}"
                )

            try:
                replace(contribution)
                member = self._registration_service.get_member(
                    contribution.uan
                )
                if member is None:
                    raise ValueError(
                        f"unknown member UAN {contribution.uan!r}"
                    )
                establishment = self._registration_service.get_establishment(
                    member.establishment_id
                )
                if establishment is None:
                    raise ValueError(
                        f"member {member.uan!r} references missing "
                        f"establishment {member.establishment_id!r}"
                    )
                wages = wages_at_joining.get(member.uan)
                if wages is None:
                    raise ValueError(
                        f"wages_at_joining is required for member "
                        f"{member.uan!r}; no current-wage substitution is made"
                    )

                calculation = calculate_contribution(
                    member,
                    establishment,
                    contribution,
                    wages_at_joining=wages,
                )
                postings.append(
                    staged_posting_service.post_contribution(
                        member,
                        establishment,
                        contribution,
                        calculation,
                        source_record_id,
                    )
                )
            except (TypeError, ValueError, ArithmeticError) as error:
                raise ECRProcessingError(
                    str(error),
                    record_number=record_number,
                    filename=filename,
                ) from error

        self._posting_service.repository.state = staged_repository.state
        return ECRProcessingResult(postings=tuple(postings))

"""Atomically classify taxable interest for a batch of members."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Iterable, Mapping

from src.services.annual_interest_service import AnnualInterestResult
from src.services.ledger_posting_service import InMemoryLedgerRepository
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
    TaxableInterestService,
)
from src.models.taxable_interest_record import TaxableInterestRecord


class TaxableInterestWorkflowError(ValueError):
    """A member's BR-07 classification could not be completed."""

    def __init__(self, uan: str, message: str) -> None:
        self.uan = uan
        super().__init__(f"taxable-interest processing failed for {uan!r}: {message}")


@dataclass(frozen=True)
class TaxableInterestWorkflowResult:
    """BR-07 records produced for a single financial-year batch."""

    financial_year_start: int
    member_records: tuple[TaxableInterestRecord, ...]


class TaxableInterestWorkflow:
    """Run BR-07 for multiple members and commit tax records only on success."""

    def __init__(
        self,
        ledger_repository: InMemoryLedgerRepository,
        tax_repository: InMemoryTaxableInterestRepository,
    ) -> None:
        if not isinstance(ledger_repository, InMemoryLedgerRepository):
            raise TypeError(
                "ledger_repository must be an InMemoryLedgerRepository"
            )
        if not isinstance(tax_repository, InMemoryTaxableInterestRepository):
            raise TypeError(
                "tax_repository must be an InMemoryTaxableInterestRepository"
            )
        self._ledger_repository = ledger_repository
        self._tax_repository = tax_repository

    def process(
        self,
        member_uans: Iterable[str],
        *,
        financial_year_start: int,
        annual_interest_results: Mapping[str, AnnualInterestResult],
    ) -> TaxableInterestWorkflowResult:
        """Process requested members against staged BR-07 metadata.

        For financial years where BR-07 is applicable, each member must have
        the corresponding result from the existing BR-06 annual-interest
        service.
        """
        staged_tax_repository = InMemoryTaxableInterestRepository()
        staged_tax_repository.state = deepcopy(self._tax_repository.state)
        staged_service = TaxableInterestService(
            self._ledger_repository,
            staged_tax_repository,
        )
        records: list[TaxableInterestRecord] = []

        for uan in member_uans:
            try:
                records.append(
                    staged_service.calculate_and_record(
                        uan,
                        financial_year_start,
                        annual_interest_results.get(uan),
                    )
                )
            except (TypeError, ValueError, ArithmeticError) as error:
                raise TaxableInterestWorkflowError(uan, str(error)) from error

        if any(
            record.applicable and not record.already_processed
            for record in records
        ):
            self._tax_repository.state = staged_tax_repository.state
        return TaxableInterestWorkflowResult(
            financial_year_start=financial_year_start,
            member_records=tuple(records),
        )

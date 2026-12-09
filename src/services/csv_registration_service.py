"""Integrate provisional member and establishment CSV inputs with registration."""

from pathlib import Path

from src.services.registration_service import (
    RegistrationError,
    RegistrationResult,
    RegistrationService,
)
from src.utils.csv_inputs import (
    read_establishments_csv,
    read_members_csv,
)


class CsvRegistrationError(ValueError):
    """A registration failure associated with one of its input files."""

    def __init__(self, filename: str, message: str) -> None:
        self.filename = filename
        self.row_number: int | None = None
        super().__init__(f"{filename}: registration failed: {message}")


class CsvRegistrationService:
    """Load and register establishment and member CSV files as one batch."""

    def __init__(self, registration_service: RegistrationService) -> None:
        self._registration_service = registration_service

    def register_files(
        self,
        establishments_path: str | Path,
        members_path: str | Path,
    ) -> RegistrationResult:
        """Parse both files fully, then atomically register their records."""
        establishments = read_establishments_csv(establishments_path)
        members = read_members_csv(members_path)

        try:
            return self._registration_service.register_batch(
                establishments=establishments,
                members=members,
            )
        except RegistrationError as error:
            filename = (
                Path(establishments_path).name
                if "establishment ID" in str(error)
                else Path(members_path).name
            )
            raise CsvRegistrationError(filename, str(error)) from error
        except (TypeError, ValueError) as error:
            filename = (
                Path(establishments_path).name
                if "establishment" in str(error).lower()
                else Path(members_path).name
            )
            raise CsvRegistrationError(filename, str(error)) from error

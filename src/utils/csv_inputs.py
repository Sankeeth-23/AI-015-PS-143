"""Typed readers and atomic loading for the five project CSV inputs."""

from dataclasses import dataclass
from pathlib import Path
from typing import cast

from src.models.establishment import Establishment
from src.models.member import Member
from src.models.withdrawal_claim import WithdrawalClaim
from src.utils.csv_reader import CsvInputError, CsvValidationIssue, read_csv
from src.utils.input_schemas import (
    CLAIM_SCHEMA,
    COMMAND_SCHEMA,
    ECR_SCHEMA,
    ECRInput,
    ESTABLISHMENT_SCHEMA,
    MEMBER_SCHEMA,
)


@dataclass(frozen=True)
class InputData:
    """All validated input files; returned only when every file is valid."""

    members: tuple[Member, ...]
    establishments: tuple[Establishment, ...]
    ecr: tuple[ECRInput, ...]
    claims: tuple[WithdrawalClaim, ...]
    commands: tuple[dict[str, str], ...]


def read_members_csv(path: str | Path) -> list[Member]:
    return read_csv(path, MEMBER_SCHEMA)


def read_establishments_csv(path: str | Path) -> list[Establishment]:
    return read_csv(path, ESTABLISHMENT_SCHEMA)


def read_ecr_csv(path: str | Path) -> list[ECRInput]:
    return read_csv(path, ECR_SCHEMA)


def read_claims_csv(path: str | Path) -> list[WithdrawalClaim]:
    return read_csv(path, CLAIM_SCHEMA)


def read_commands_csv(path: str | Path) -> list[dict[str, str]]:
    """Read command rows as strings until the assignment schema is supplied."""
    return read_csv(path, COMMAND_SCHEMA)


def load_input_files(data_dir: str | Path) -> InputData:
    """Validate all five CSVs and return no partial result if any file fails."""
    directory = Path(data_dir)
    readers = (
        ("members.csv", read_members_csv),
        ("establishments.csv", read_establishments_csv),
        ("ecr.csv", read_ecr_csv),
        ("claims.csv", read_claims_csv),
        ("commands.csv", read_commands_csv),
    )
    loaded: dict[str, object] = {}
    issues: list[CsvValidationIssue] = []
    for filename, reader in readers:
        try:
            loaded[filename] = reader(directory / filename)
        except CsvInputError as error:
            issues.extend(error.issues)

    if issues:
        raise CsvInputError(tuple(issues))
    return InputData(
        members=tuple(cast(list[Member], loaded["members.csv"])),
        establishments=tuple(
            cast(list[Establishment], loaded["establishments.csv"])
        ),
        ecr=tuple(cast(list[ECRInput], loaded["ecr.csv"])),
        claims=tuple(cast(list[WithdrawalClaim], loaded["claims.csv"])),
        commands=tuple(cast(list[dict[str, str]], loaded["commands.csv"])),
    )

import csv
from datetime import date
from pathlib import Path

import pytest

from src.models.establishment import Establishment
from src.models.member import Member
from src.services.csv_registration_service import (
    CsvRegistrationError,
    CsvRegistrationService,
)
from src.services.registration_service import (
    RegistrationError,
    RegistrationService,
)
from src.utils.csv_reader import CsvInputError
from src.utils.input_schemas import ESTABLISHMENT_HEADERS, MEMBER_HEADERS


def _write_csv(
    path: Path, headers: tuple[str, ...], rows: list[list[str]]
) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)


def _establishment_row(establishment_id: str = "EST-1") -> list[str]:
    return [establishment_id, "Establishment One", "20", "false"]


def _member_row(
    uan: str = "UAN-1", establishment_id: str = "EST-1"
) -> list[str]:
    return [
        uan,
        "Member One",
        "1990-01-02",
        "2020-03-04",
        "true",
        "false",
        "true",
        "false",
        establishment_id,
    ]


def _write_inputs(
    directory: Path,
    establishment_rows: list[list[str]],
    member_rows: list[list[str]],
) -> tuple[Path, Path]:
    establishments_path = directory / "establishments.csv"
    members_path = directory / "members.csv"
    _write_csv(
        establishments_path, ESTABLISHMENT_HEADERS, establishment_rows
    )
    _write_csv(members_path, MEMBER_HEADERS, member_rows)
    return establishments_path, members_path


def _make_establishment(establishment_id: str = "EST-1") -> Establishment:
    return Establishment(establishment_id, "Existing Establishment", 10, False)


def _make_member(uan: str = "UAN-1") -> Member:
    return Member(
        uan=uan,
        name="Existing Member",
        date_of_birth=date(1990, 1, 2),
        joining_date=date(2020, 3, 4),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=True,
        employer_actual_wage_option=False,
        establishment_id="EST-1",
    )


def test_registers_establishments_and_referencing_members_together(
    tmp_path: Path,
) -> None:
    paths = _write_inputs(
        tmp_path,
        [_establishment_row("EST-NEW")],
        [_member_row("UAN-NEW", "EST-NEW")],
    )
    registry = RegistrationService()

    result = CsvRegistrationService(registry).register_files(*paths)

    assert [item.establishment_id for item in result.establishments] == [
        "EST-NEW"
    ]
    assert [item.uan for item in result.members] == ["UAN-NEW"]
    assert registry.get_member("UAN-NEW").establishment_id == "EST-NEW"


def test_invalid_member_reference_does_not_register_any_records(
    tmp_path: Path,
) -> None:
    paths = _write_inputs(
        tmp_path,
        [_establishment_row("EST-NEW")],
        [_member_row("UAN-NEW", "UNKNOWN")],
    )
    registry = RegistrationService()
    before_establishments = dict(registry.establishments)

    with pytest.raises(CsvRegistrationError) as error:
        CsvRegistrationService(registry).register_files(*paths)

    assert error.value.filename == "members.csv"
    assert "unknown establishment" in str(error.value)
    assert dict(registry.establishments) == before_establishments
    assert dict(registry.members) == {}


@pytest.mark.parametrize(
    ("establishment_rows", "member_rows", "filename", "message"),
    [
        (
            [_establishment_row("EST-NEW"), _establishment_row("EST-NEW")],
            [],
            "establishments.csv",
            "establishment ID",
        ),
        (
            [_establishment_row("EST-NEW")],
            [
                _member_row("UAN-NEW", "EST-NEW"),
                _member_row("UAN-NEW", "EST-NEW"),
            ],
            "members.csv",
            "UAN 'UAN-NEW'",
        ),
    ],
)
def test_duplicate_csv_records_are_rejected_without_partial_registration(
    tmp_path: Path,
    establishment_rows: list[list[str]],
    member_rows: list[list[str]],
    filename: str,
    message: str,
) -> None:
    paths = _write_inputs(tmp_path, establishment_rows, member_rows)
    registry = RegistrationService()

    with pytest.raises(CsvRegistrationError) as error:
        CsvRegistrationService(registry).register_files(*paths)

    assert error.value.filename == filename
    assert message in str(error.value)
    assert dict(registry.establishments) == {}
    assert dict(registry.members) == {}


def test_malformed_member_csv_preserves_existing_registry(
    tmp_path: Path,
) -> None:
    establishments_path, members_path = _write_inputs(
        tmp_path,
        [_establishment_row("EST-NEW")],
        [_member_row("UAN-NEW", "EST-NEW")],
    )
    members_path.write_text(
        ",".join(MEMBER_HEADERS)
        + '\nUAN-NEW,"unterminated,1990-01-02,2020-03-04,true,false,true,'
        "false,EST-NEW\n",
        encoding="utf-8",
    )
    registry = RegistrationService()
    registry.register_establishment(_make_establishment())
    registry.register_member(_make_member())
    before_establishments = dict(registry.establishments)
    before_members = dict(registry.members)

    with pytest.raises(CsvInputError) as error:
        CsvRegistrationService(registry).register_files(
            establishments_path, members_path
        )

    assert error.value.issues[0].filename == "members.csv"
    assert error.value.issues[0].row_number == 2
    assert dict(registry.establishments) == before_establishments
    assert dict(registry.members) == before_members


def test_registration_failure_rolls_back_new_establishments(
    tmp_path: Path,
) -> None:
    paths = _write_inputs(
        tmp_path,
        [_establishment_row("EST-NEW")],
        [_member_row("UAN-1", "EST-NEW")],
    )
    registry = RegistrationService()
    registry.register_establishment(_make_establishment())
    registry.register_member(_make_member())
    before_establishments = dict(registry.establishments)
    before_members = dict(registry.members)

    with pytest.raises(CsvRegistrationError, match="UAN 'UAN-1'"):
        CsvRegistrationService(registry).register_files(*paths)

    assert dict(registry.establishments) == before_establishments
    assert dict(registry.members) == before_members


def test_registration_error_keeps_original_exception_as_cause(
    tmp_path: Path,
) -> None:
    paths = _write_inputs(
        tmp_path,
        [_establishment_row("EST-1")],
        [],
    )
    registry = RegistrationService()
    registry.register_establishment(_make_establishment())
    service = CsvRegistrationService(registry)

    with pytest.raises(CsvRegistrationError) as error:
        service.register_files(*paths)

    assert isinstance(error.value.__cause__, RegistrationError)

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.member import Member
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.utils.csv_inputs import (
    load_input_files,
    read_claims_csv,
    read_commands_csv,
    read_ecr_csv,
    read_establishments_csv,
    read_members_csv,
)
from src.utils.csv_reader import CsvInputError
from src.utils.input_schemas import (
    CLAIM_HEADERS,
    CLAIM_OPTIONAL_HEADERS,
    ECR_HEADERS,
    ESTABLISHMENT_HEADERS,
    MEMBER_HEADERS,
)


def _write_csv(
    path: Path, headers: list[str], rows: list[list[str]]
) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)


def _valid_member_row() -> list[str]:
    return [
        "UAN-1",
        "Member One",
        "1990-01-02",
        "2020-03-04",
        "true",
        "false",
        "true",
        "false",
        "EST-1",
    ]


def _valid_establishment_row() -> list[str]:
    return ["EST-1", "Establishment One", "20", "false"]


def _valid_ecr_row() -> list[str]:
    return [
        "UAN-1",
        "2025-01-01",
        "15000.25",
        "15000.00",
        "18000.75",
        "5.5",
        "2025-02-14",
    ]


def _valid_claim_row() -> list[str]:
    return [
        "CLAIM-1",
        "UAN-1",
        "illness",
        "2025-06-10",
        "2025-06-12",
        "100.25",
        "pending",
        "FORM-1",
    ]


def test_model_csv_files_parse_into_existing_models_and_preserve_decimals(
    tmp_path: Path,
) -> None:
    members_path = tmp_path / "members.csv"
    establishments_path = tmp_path / "establishments.csv"
    ecr_path = tmp_path / "ecr.csv"
    claims_path = tmp_path / "claims.csv"
    _write_csv(members_path, list(MEMBER_HEADERS), [_valid_member_row()])
    _write_csv(
        establishments_path, list(ESTABLISHMENT_HEADERS), [_valid_establishment_row()]
    )
    _write_csv(ecr_path, list(ECR_HEADERS), [_valid_ecr_row()])
    _write_csv(
        claims_path,
        [*CLAIM_HEADERS, *CLAIM_OPTIONAL_HEADERS],
        [_valid_claim_row()],
    )

    member = read_members_csv(members_path)[0]
    establishment = read_establishments_csv(establishments_path)[0]
    ecr = read_ecr_csv(ecr_path)[0]
    claim = read_claims_csv(claims_path)[0]

    assert isinstance(member, Member)
    assert member.date_of_birth == date(1990, 1, 2)
    assert member.eps_membership_status is True
    assert isinstance(establishment, Establishment)
    assert establishment.employee_count == 20
    assert isinstance(ecr.contribution, Contribution)
    assert ecr.contribution.epf_wages == Decimal("15000.25")
    assert ecr.contribution.vpf_percentage == Decimal("5.5")
    assert ecr.source_record_id is None
    assert isinstance(claim, WithdrawalClaim)
    assert claim.category is WithdrawalCategory.ILLNESS
    assert claim.status is WithdrawalClaimStatus.PENDING
    assert claim.requested_amount == Decimal("100.25")
    assert claim.source_reference == "FORM-1"


def test_ecr_accepts_optional_source_record_id_and_claim_reference_column(
    tmp_path: Path,
) -> None:
    ecr_path = tmp_path / "ecr.csv"
    _write_csv(
        ecr_path,
        ["source_record_id", *ECR_HEADERS],
        [["source-1", *_valid_ecr_row()]],
    )
    claim_path = tmp_path / "claims.csv"
    _write_csv(
        claim_path,
        list(CLAIM_HEADERS),
        [_valid_claim_row()[:-1]],
    )

    assert read_ecr_csv(ecr_path)[0].source_record_id == "source-1"
    assert read_claims_csv(claim_path)[0].source_reference is None


def test_commands_are_preserved_as_raw_rows_without_assuming_schema(
    tmp_path: Path,
) -> None:
    path = tmp_path / "commands.csv"
    _write_csv(path, ["command", "argument"], [["UNSPECIFIED", " value "]])

    assert read_commands_csv(path) == [
        {"command": "UNSPECIFIED", "argument": " value "}
    ]


def test_missing_required_headers_report_filename_and_header_field(
    tmp_path: Path,
) -> None:
    path = tmp_path / "members.csv"
    _write_csv(path, ["uan", "name"], [])

    with pytest.raises(CsvInputError) as error:
        read_members_csv(path)

    assert any(
        issue.filename == "members.csv"
        and issue.row_number == 1
        and issue.field_name == "date_of_birth"
        and "required column header" in issue.message
        for issue in error.value.issues
    )


def test_missing_required_values_report_row_and_field(tmp_path: Path) -> None:
    path = tmp_path / "members.csv"
    row = _valid_member_row()
    row[1] = " "
    _write_csv(path, list(MEMBER_HEADERS), [row])

    with pytest.raises(CsvInputError) as error:
        read_members_csv(path)

    issue = error.value.issues[0]
    assert (issue.filename, issue.row_number, issue.field_name) == (
        "members.csv",
        2,
        "name",
    )
    assert "required value is missing" in issue.message


@pytest.mark.parametrize(
    ("field_index", "value", "field_name", "message"),
    [
        (2, "02/01/1990", "date_of_birth", "ISO date"),
        (4, "yes", "eps_membership_status", "true"),
    ],
)
def test_invalid_dates_and_booleans_are_reported(
    tmp_path: Path,
    field_index: int,
    value: str,
    field_name: str,
    message: str,
) -> None:
    path = tmp_path / "members.csv"
    row = _valid_member_row()
    row[field_index] = value
    _write_csv(path, list(MEMBER_HEADERS), [row])

    with pytest.raises(CsvInputError) as error:
        read_members_csv(path)

    assert error.value.issues[0].field_name == field_name
    assert message in error.value.issues[0].message


def test_invalid_decimal_and_integer_values_report_fields(tmp_path: Path) -> None:
    ecr_path = tmp_path / "ecr.csv"
    row = _valid_ecr_row()
    row[2] = "not-money"
    _write_csv(ecr_path, list(ECR_HEADERS), [row])
    with pytest.raises(CsvInputError) as decimal_error:
        read_ecr_csv(ecr_path)
    assert decimal_error.value.issues[0].field_name == "epf_wages"

    establishment_path = tmp_path / "establishments.csv"
    row = _valid_establishment_row()
    row[2] = "20.5"
    _write_csv(
        establishment_path, list(ESTABLISHMENT_HEADERS), [row]
    )
    with pytest.raises(CsvInputError) as integer_error:
        read_establishments_csv(establishment_path)
    assert integer_error.value.issues[0].field_name == "employee_count"


def test_invalid_claim_enum_and_date_are_reported(tmp_path: Path) -> None:
    path = tmp_path / "claims.csv"
    row = _valid_claim_row()
    row[2] = "UNSUPPORTED"
    _write_csv(path, [*CLAIM_HEADERS, *CLAIM_OPTIONAL_HEADERS], [row])

    with pytest.raises(CsvInputError) as error:
        read_claims_csv(path)
    assert error.value.issues[0].field_name == "category"

    row = _valid_claim_row()
    row[3] = "not-a-date"
    _write_csv(path, [*CLAIM_HEADERS, *CLAIM_OPTIONAL_HEADERS], [row])
    with pytest.raises(CsvInputError) as error:
        read_claims_csv(path)
    assert error.value.issues[0].field_name == "claim_date"


def test_empty_file_is_an_error_but_header_only_file_has_no_records(
    tmp_path: Path,
) -> None:
    path = tmp_path / "members.csv"
    path.write_text("", encoding="utf-8")
    with pytest.raises(CsvInputError, match="file is empty"):
        read_members_csv(path)

    _write_csv(path, list(MEMBER_HEADERS), [])
    assert read_members_csv(path) == []


@pytest.mark.parametrize(
    "row",
    [
        _valid_establishment_row()[:-1],
        [*_valid_establishment_row(), "extra"],
    ],
)
def test_malformed_row_width_is_reported(tmp_path: Path, row: list[str]) -> None:
    path = tmp_path / "establishments.csv"
    _write_csv(path, list(ESTABLISHMENT_HEADERS), [row])

    with pytest.raises(CsvInputError) as error:
        read_establishments_csv(path)

    assert error.value.issues[0].filename == "establishments.csv"
    assert error.value.issues[0].row_number == 2
    assert error.value.issues[-1].field_name == "__row__"


def test_malformed_csv_quoting_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "establishments.csv"
    path.write_text(
        "establishment_id,establishment_name,employee_count,"
        "notified_sick_unit_status\nEST-1,\"unterminated,20,false\n",
        encoding="utf-8",
    )

    with pytest.raises(CsvInputError) as error:
        read_establishments_csv(path)

    assert error.value.issues[0].filename == "establishments.csv"
    assert error.value.issues[0].field_name == "__row__"
    assert "malformed CSV" in error.value.issues[0].message


def test_multiple_invalid_rows_are_aggregated_without_partial_results(
    tmp_path: Path,
) -> None:
    path = tmp_path / "members.csv"
    invalid_name = _valid_member_row()
    invalid_name[1] = ""
    invalid_date = _valid_member_row()
    invalid_date[2] = "bad-date"
    _write_csv(path, list(MEMBER_HEADERS), [_valid_member_row(), invalid_name, invalid_date])

    with pytest.raises(CsvInputError) as error:
        read_members_csv(path)

    assert [(issue.row_number, issue.field_name) for issue in error.value.issues] == [
        (3, "name"),
        (4, "date_of_birth"),
    ]
    assert "members.csv" in str(error.value)
    assert "row 3" in str(error.value)
    assert "row 4" in str(error.value)


def test_load_input_files_returns_nothing_when_any_file_is_invalid(
    tmp_path: Path,
) -> None:
    _write_csv(tmp_path / "members.csv", list(MEMBER_HEADERS), [_valid_member_row()])
    _write_csv(
        tmp_path / "establishments.csv",
        list(ESTABLISHMENT_HEADERS),
        [_valid_establishment_row()],
    )
    _write_csv(tmp_path / "ecr.csv", list(ECR_HEADERS), [_valid_ecr_row()])
    _write_csv(
        tmp_path / "claims.csv",
        [*CLAIM_HEADERS, *CLAIM_OPTIONAL_HEADERS],
        [_valid_claim_row()],
    )
    _write_csv(tmp_path / "commands.csv", ["command"], [["TEST"]])

    bad_row = _valid_ecr_row()
    bad_row[2] = "invalid"
    _write_csv(tmp_path / "ecr.csv", list(ECR_HEADERS), [bad_row])

    with pytest.raises(CsvInputError) as error:
        load_input_files(tmp_path)

    assert len(error.value.issues) == 1
    assert error.value.issues[0].filename == "ecr.csv"


def test_load_input_files_returns_all_files_when_every_file_is_valid(
    tmp_path: Path,
) -> None:
    _write_csv(tmp_path / "members.csv", list(MEMBER_HEADERS), [_valid_member_row()])
    _write_csv(
        tmp_path / "establishments.csv",
        list(ESTABLISHMENT_HEADERS),
        [_valid_establishment_row()],
    )
    _write_csv(tmp_path / "ecr.csv", list(ECR_HEADERS), [_valid_ecr_row()])
    _write_csv(
        tmp_path / "claims.csv",
        [*CLAIM_HEADERS, *CLAIM_OPTIONAL_HEADERS],
        [_valid_claim_row()],
    )
    _write_csv(tmp_path / "commands.csv", ["command"], [["TEST"]])

    inputs = load_input_files(tmp_path)

    assert len(inputs.members) == 1
    assert len(inputs.establishments) == 1
    assert len(inputs.ecr) == 1
    assert len(inputs.claims) == 1
    assert inputs.commands == ({"command": "TEST"},)

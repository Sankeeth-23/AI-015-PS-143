import csv
from pathlib import Path

import pytest

from src.main import main
from src.services.command_processor import (
    COMMAND_FIELDS,
    CommandProcessingError,
    CommandProcessor,
)


MEMBER_HEADERS = (
    "uan",
    "name",
    "date_of_birth",
    "joining_date",
    "eps_membership_status",
    "higher_pension_option",
    "member_actual_wage_option",
    "employer_actual_wage_option",
    "establishment_id",
)
ESTABLISHMENT_HEADERS = (
    "establishment_id",
    "establishment_name",
    "employee_count",
    "notified_sick_unit_status",
)
ECR_HEADERS = (
    "uan",
    "wage_month",
    "epf_wages",
    "eps_wages",
    "basic_plus_da",
    "vpf_percentage",
    "remittance_date",
    "source_record_id",
)


def _write_csv(
    path: Path,
    headers: tuple[str, ...],
    rows: list[dict[str, str]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    (tmp_path / "outputs" / "passbooks").mkdir(parents=True)
    (tmp_path / "outputs" / "remittance").mkdir(parents=True)
    _write_csv(tmp_path / "data" / "establishments.csv", ESTABLISHMENT_HEADERS, [
        {
            "establishment_id": "EST-1",
            "establishment_name": "Example Works",
            "employee_count": "25",
            "notified_sick_unit_status": "false",
        }
    ])
    _write_csv(tmp_path / "data" / "members.csv", MEMBER_HEADERS, [
        {
            "uan": "UAN-1",
            "name": "Member One",
            "date_of_birth": "1960-01-01",
            "joining_date": "2020-01-01",
            "eps_membership_status": "true",
            "higher_pension_option": "false",
            "member_actual_wage_option": "false",
            "employer_actual_wage_option": "false",
            "establishment_id": "EST-1",
        }
    ])
    _write_csv(tmp_path / "data" / "ecr.csv", ECR_HEADERS, [
        {
            "uan": "UAN-1",
            "wage_month": "2025-01-01",
            "epf_wages": "1000.125",
            "eps_wages": "1000.125",
            "basic_plus_da": "1200.005",
            "vpf_percentage": "2",
            "remittance_date": "2025-02-20",
            "source_record_id": "ECR-ROW-1",
        }
    ])
    _write_csv(tmp_path / "data" / "claims.csv", (
        "claim_id",
        "uan",
        "category",
        "claim_date",
        "effective_withdrawal_date",
        "requested_amount",
        "status",
    ), [])
    return tmp_path


def _command_row(command: str, **values: str) -> dict[str, str]:
    row = {field: "" for field in COMMAND_FIELDS}
    row["command"] = command
    row.update(values)
    return row


def _commands_file(root: Path, rows: list[dict[str, str]]) -> Path:
    path = root / "data" / "commands.csv"
    _write_csv(path, COMMAND_FIELDS, rows)
    return path


def test_valid_command_parsing_normalizes_supported_operations(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    processor = CommandProcessor(root)
    parsed = processor.validate_rows(
        [
            {
                "command": "ANNUAL_INTEREST",
                "uans": " UAN-1 ",
                "financial_year_start": "2025",
                "annual_interest_rate": "8.25",
            }
        ]
    )

    assert len(parsed) == 1
    assert parsed[0].name == "annual_interest"
    assert parsed[0].arguments["uans"] == "UAN-1"
    assert parsed[0].arguments["annual_interest_rate"] == "8.25"


@pytest.mark.parametrize(
    ("row", "error"),
    [
        ({"command": "invented"}, "unsupported command"),
        ({"command": "annual_interest"}, "requires"),
        (
            {
                "command": "annual_interest",
                "uans": "UAN-1",
                "financial_year_start": "twenty",
                "annual_interest_rate": "8",
            },
            "financial_year_start must be an integer",
        ),
        (
            {
                "command": "establishment_summary",
                "establishment_id": "EST-1",
                "period_start": "2025-01-02",
                "period_end": "2025-01-01",
            },
            "first-of-month",
        ),
    ],
)
def test_invalid_command_rows_are_rejected(
    tmp_path: Path,
    row: dict[str, str],
    error: str,
) -> None:
    processor = CommandProcessor(_project(tmp_path))

    with pytest.raises(CommandProcessingError, match=error):
        processor.validate_rows([row])


def test_unknown_argument_column_is_rejected(tmp_path: Path) -> None:
    processor = CommandProcessor(_project(tmp_path))

    with pytest.raises(CommandProcessingError, match="unknown column"):
        processor.validate_rows([{"command": "register", "typo": "value"}])


def test_paths_cannot_escape_data_or_output_directories(tmp_path: Path) -> None:
    processor = CommandProcessor(_project(tmp_path))

    with pytest.raises(CommandProcessingError, match="relative"):
        processor.validate_rows(
            [_command_row("process_ecr", ecr_file="..\\outside.csv",
                          wages_at_joining="UAN-1=1000")]
        )


def test_all_commands_are_prevalidated_before_any_command_executes(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    _commands_file(
        root,
        [
            _command_row("register"),
            _command_row("unknown"),
        ],
    )
    processor = CommandProcessor(root)

    assert processor.run_file() == 2
    assert dict(processor.state.registration.members) == {}
    assert dict(processor.state.registration.establishments) == {}


def test_sequential_dispatch_shares_state_and_retries_ecr_idempotently(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    rows = [
        _command_row("register"),
        _command_row(
            "process_ecr",
            wages_at_joining="UAN-1=0",
        ),
        _command_row(
            "process_ecr",
            wages_at_joining="UAN-1=0",
        ),
        _command_row("passbook", uan="UAN-1"),
        _command_row(
            "establishment_summary",
            establishment_id="EST-1",
            period_start="2025-01-01",
            period_end="2025-01-01",
        ),
    ]
    _commands_file(root, rows)
    processor = CommandProcessor(root)

    assert processor.run_file() == 0

    assert len(processor.state.ledger.state.transactions) == 4
    assert len(processor.state.ledger.state.source_records) == 1
    assert (root / "outputs" / "passbooks" / "UAN-1.csv").is_file()
    assert (root / "outputs" / "remittance" / "EST-1_summary.csv").is_file()
    output = capsys.readouterr().out
    assert "registered 1 establishment(s) and 1 member(s)" in output
    assert "processed 1 ECR record(s)" in output
    assert "wrote passbook" in output
    assert "wrote establishment summary" in output


def test_unregistered_reference_fails_without_mutating_ledgers(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    processor = CommandProcessor(root)
    command = processor.validate_rows(
        [_command_row("passbook", uan="UNKNOWN")]
    )[0]
    original_state = processor.state.ledger.state

    with pytest.raises(ValueError, match="unknown member"):
        processor.execute(command)

    assert processor.state.ledger.state is original_state


def test_incomplete_taxable_interest_operation_is_explicit_and_atomic(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _project(tmp_path)
    _commands_file(
        root,
        [
            _command_row("register"),
            _command_row(
                "taxable_interest",
                uans="UAN-1",
                financial_year_start="2025",
            ),
        ],
    )
    processor = CommandProcessor(root)
    tax_state = processor.state.taxable_interest.state

    assert processor.run_file() == 2

    assert processor.state.taxable_interest.state is tax_state
    assert "annual_interest_result must be an AnnualInterestResult" in (
        capsys.readouterr().out
    )


def test_cli_help_and_exit_status(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])

    assert exit_info.value.code == 0
    assert "--commands" in capsys.readouterr().out


def test_cli_returns_success_for_valid_command_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    _commands_file(root, [_command_row("register")])
    monkeypatch.chdir(root)

    assert main([]) == 0
    assert "registered 1 establishment(s) and 1 member(s)" in (
        capsys.readouterr().out
    )


def test_cli_reports_failure_exit_status_for_invalid_command_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _project(tmp_path)
    _commands_file(root, [_command_row("not-supported")])
    monkeypatch.chdir(root)

    assert main(["--commands", "commands.csv"]) == 2
    assert "unsupported command" in capsys.readouterr().out


def test_annual_interest_command_initial_balances_are_explicit_and_staged(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    processor = CommandProcessor(root)
    commands = processor.validate_rows(
        [
            _command_row("register"),
            _command_row(
                "annual_interest",
                uans="UAN-1",
                financial_year_start="2025",
                annual_interest_rate="8.25",
                initial_balances=(
                    "UAN-1:EMPLOYEE_EPF=0;"
                    "UAN-1:EMPLOYER_EPF=0;UAN-1:EPS=0"
                ),
            ),
        ]
    )
    processor.execute(commands[0])

    processor.execute(commands[1])
    committed_state = processor.state.ledger.state
    processor.execute(commands[1])

    assert processor.state.ledger.state is not None
    assert len(processor.state.annual_interest_results) == 1
    assert len(processor.state.ledger.state.transactions) == 3
    assert processor.state.ledger.state is committed_state


def test_failed_annual_interest_command_keeps_live_state_unchanged(
    tmp_path: Path,
) -> None:
    processor = CommandProcessor(_project(tmp_path))
    commands = processor.validate_rows(
        [
            _command_row("register"),
            _command_row(
                "annual_interest",
                uans="UAN-1",
                financial_year_start="2025",
                annual_interest_rate="8.25",
                initial_balances="UAN-1:EMPLOYEE_EPF=0",
            ),
        ]
    )
    processor.execute(commands[0])
    original_state = processor.state.ledger.state

    with pytest.raises(ValueError, match="history|balance"):
        processor.execute(commands[1])

    assert processor.state.ledger.state is original_state


def test_taxable_interest_executes_after_annual_interest_in_same_run(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    processor = CommandProcessor(root)
    commands = processor.validate_rows(
        [
            _command_row("register"),
            _command_row(
                "annual_interest",
                uans="UAN-1",
                financial_year_start="2025",
                annual_interest_rate="8.25",
                initial_balances=(
                    "UAN-1:EMPLOYEE_EPF=0;"
                    "UAN-1:EMPLOYER_EPF=0;UAN-1:EPS=0"
                ),
            ),
            _command_row(
                "taxable_interest",
                uans="UAN-1",
                financial_year_start="2025",
            ),
        ]
    )

    for command in commands:
        processor.execute(command)

    assert (("UAN-1", 2025) in processor.state.taxable_interest.state.records)
    assert len(processor.state.annual_interest_results) == 1


def test_withdrawal_command_delegates_to_existing_workflow(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    claims_headers = (
        "claim_id",
        "uan",
        "category",
        "claim_date",
        "effective_withdrawal_date",
        "requested_amount",
        "status",
    )
    _write_csv(
        root / "data" / "claims.csv",
        claims_headers,
        [
            {
                "claim_id": "CLAIM-1",
                "uan": "UAN-1",
                "category": "PRE_RETIREMENT",
                "claim_date": "2025-03-15",
                "effective_withdrawal_date": "2025-03-20",
                "requested_amount": "10",
                "status": "PENDING",
            }
        ],
    )
    processor = CommandProcessor(root)
    commands = processor.validate_rows(
        [
            _command_row("register"),
            _command_row("process_ecr", wages_at_joining="UAN-1=0"),
            _command_row(
                "withdrawal",
                claim_id="CLAIM-1",
                claim_history_complete="true",
            ),
        ]
    )

    for command in commands:
        processor.execute(command)

    assert processor.state.ledger.state.withdrawal_claims[
        "CLAIM-1"
    ].status.value == "PAID"


def test_remittance_command_requires_and_records_explicit_payment_data(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    processor = CommandProcessor(root)
    commands = processor.validate_rows(
        [
            _command_row("register"),
            _command_row("process_ecr", wages_at_joining="UAN-1=0"),
            _command_row(
                "remittance_charge",
                remittance_event_id="PAY-1",
                source_record_id="ECR-ROW-1",
                uan="UAN-1",
                wage_month="2025-01-01",
                remittance_date="2025-02-20",
                amount_paid="1000",
                amount_due="1000",
                day_count_basis="365",
                section_7q_delay_days="5",
            ),
        ]
    )

    for command in commands:
        processor.execute(command)

    assert len(processor.state.remittance_charges.state.assessments) == 1

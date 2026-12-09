"""Provisional, sequential command-file orchestration for the application."""

import argparse
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping, Sequence

from src.models.remittance import Remittance
from src.models.ledger_transaction import LedgerType
from src.services.annual_interest_service import AnnualInterestResult
from src.services.annual_interest_workflow import AnnualInterestWorkflow
from src.services.csv_registration_service import CsvRegistrationService
from src.services.ecr_processing_service import ECRProcessingService
from src.services.ledger_posting_service import (
    InMemoryLedgerRepository,
    LedgerPostingService,
)
from src.services.registration_service import RegistrationService
from src.services.remittance_charge_service import (
    InMemoryRemittanceChargeRepository,
)
from src.services.remittance_charge_workflow import (
    RemittanceAssessmentRequest,
    RemittanceChargeWorkflow,
)
from src.services.taxable_interest_service import (
    InMemoryTaxableInterestRepository,
)
from src.services.taxable_interest_workflow import TaxableInterestWorkflow
from src.services.withdrawal_workflow import (
    WithdrawalRequest,
    WithdrawalWorkflow,
)
from src.reports.establishment_remittance_summary import (
    EstablishmentRemittanceSummaryService,
)
from src.reports.passbook_report import PassbookReportService
from src.utils.csv_inputs import read_claims_csv, read_commands_csv
from src.utils.csv_reader import CsvInputError


COMMAND_FIELDS = (
    "command",
    "establishments_file",
    "members_file",
    "ecr_file",
    "claims_file",
    "output_file",
    "uan",
    "uans",
    "source_batch_id",
    "wages_at_joining",
    "financial_year_start",
    "annual_interest_rate",
    "initial_balances",
    "remittance_event_id",
    "source_record_id",
    "wage_month",
    "remittance_date",
    "amount_paid",
    "amount_due",
    "day_count_basis",
    "section_7q_delay_days",
    "claim_id",
    "claim_history_complete",
    "attributable_employee_interest",
    "establishment_id",
    "period_start",
    "period_end",
)

COMMAND_NAMES = {
    "register",
    "process_ecr",
    "opening_balances",
    "annual_interest",
    "taxable_interest",
    "remittance_charge",
    "withdrawal",
    "passbook",
    "establishment_summary",
}

_COMMAND_ARGUMENTS: Mapping[str, frozenset[str]] = {
    "register": frozenset({"establishments_file", "members_file"}),
    "process_ecr": frozenset(
        {"ecr_file", "source_batch_id", "wages_at_joining"}
    ),
    "opening_balances": frozenset(
        {"uans", "initial_balances"}
    ),
    "annual_interest": frozenset(
        {
            "uans",
            "financial_year_start",
            "annual_interest_rate",
            "initial_balances",
        }
    ),
    "taxable_interest": frozenset({"uans", "financial_year_start"}),
    "remittance_charge": frozenset(
        {
            "remittance_event_id",
            "source_record_id",
            "uan",
            "wage_month",
            "remittance_date",
            "amount_paid",
            "amount_due",
            "day_count_basis",
            "section_7q_delay_days",
        }
    ),
    "withdrawal": frozenset(
        {
            "claims_file",
            "claim_id",
            "claim_history_complete",
            "attributable_employee_interest",
        }
    ),
    "passbook": frozenset({"uan", "output_file"}),
    "establishment_summary": frozenset(
        {"establishment_id", "period_start", "period_end", "output_file"}
    ),
}


class CommandProcessingError(ValueError):
    """A command row is invalid or could not be safely executed."""

    def __init__(self, row_number: int | None, message: str) -> None:
        self.row_number = row_number
        location = (
            f"commands.csv row {row_number}" if row_number is not None
            else "command file"
        )
        super().__init__(f"{location}: {message}")


@dataclass(frozen=True)
class ValidatedCommand:
    """One syntactically checked command and its normalized values."""

    row_number: int
    name: str
    arguments: Mapping[str, str]


@dataclass
class ApplicationState:
    """Shared in-memory stores for one sequential application run."""

    registration: RegistrationService = field(default_factory=RegistrationService)
    ledger: InMemoryLedgerRepository = field(
        default_factory=InMemoryLedgerRepository
    )
    taxable_interest: InMemoryTaxableInterestRepository = field(
        default_factory=InMemoryTaxableInterestRepository
    )
    remittance_charges: InMemoryRemittanceChargeRepository = field(
        default_factory=InMemoryRemittanceChargeRepository
    )
    annual_interest_results: dict[tuple[str, int], AnnualInterestResult] = field(
        default_factory=dict
    )


class CommandProcessor:
    """Validate and execute supported provisional commands sequentially."""

    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.data_directory = (self.project_root / "data").resolve()
        self.output_directory = (self.project_root / "outputs").resolve()
        self.state = ApplicationState()

    def run_file(self, commands_path: str | Path = "commands.csv") -> int:
        """Validate the entire command file, then execute commands in order."""
        try:
            path = self._safe_path(commands_path, self.data_directory, input_path=True)
            rows = read_commands_csv(path)
            commands = self.validate_rows(rows)
            for command in commands:
                try:
                    message = self.execute(command)
                except (OSError, TypeError, ValueError, ArithmeticError) as error:
                    raise CommandProcessingError(
                        command.row_number, str(error)
                    ) from error
                print(f"commands.csv row {command.row_number}: {message}")
            return 0
        except (CsvInputError, CommandProcessingError, OSError, ValueError) as error:
            print(f"Error: {error}")
            return 2

    def validate_rows(
        self,
        rows: Sequence[dict[str, str]],
    ) -> tuple[ValidatedCommand, ...]:
        """Validate command names, arguments, values, and all supplied paths."""
        commands: list[ValidatedCommand] = []
        for row_number, raw in enumerate(rows, start=2):
            unknown_fields = set(raw) - set(COMMAND_FIELDS)
            if unknown_fields:
                raise CommandProcessingError(
                    row_number,
                    "unknown column(s): " + ", ".join(sorted(unknown_fields)),
                )
            values = {
                key: value.strip()
                for key, value in raw.items()
                if key in COMMAND_FIELDS and value.strip()
            }
            name = values.get("command", "").casefold()
            if not name:
                raise CommandProcessingError(row_number, "command is required")
            if name not in COMMAND_NAMES:
                raise CommandProcessingError(
                    row_number,
                    f"unsupported command {name!r}; supported commands: "
                    + ", ".join(sorted(COMMAND_NAMES)),
                )

            irrelevant = set(values) - {"command"} - _COMMAND_ARGUMENTS[name]
            if irrelevant:
                raise CommandProcessingError(
                    row_number,
                    f"argument(s) not supported for {name}: "
                    + ", ".join(sorted(irrelevant)),
                )
            self._validate_required_arguments(row_number, name, values)
            normalized = self._normalize_arguments(row_number, name, values)
            self._validate_command_paths(row_number, name, normalized)
            commands.append(
                ValidatedCommand(row_number, name, normalized)
            )
        return tuple(commands)

    def execute(self, command: ValidatedCommand) -> str:
        """Run one validated command using this processor's shared state."""
        args = command.arguments
        if command.name == "register":
            result = CsvRegistrationService(self.state.registration).register_files(
                self._data_file(
                    args.get("establishments_file", "establishments.csv")
                ),
                self._data_file(args.get("members_file", "members.csv")),
            )
            return (
                f"registered {len(result.establishments)} establishment(s) "
                f"and {len(result.members)} member(s)"
            )

        if command.name == "process_ecr":
            result = ECRProcessingService(
                self.state.registration,
                LedgerPostingService(self.state.ledger),
            ).process_csv(
                self._data_file(args.get("ecr_file", "ecr.csv")),
                wages_at_joining=_parse_wages_map(args["wages_at_joining"]),
                source_batch_id=args.get("source_batch_id"),
            )
            return f"processed {len(result.postings)} ECR record(s)"

        if command.name == "opening_balances":
            uans = _parse_uans(args["uans"])
            for uan in uans:
                self._validate_registered_member(uan)

            new_balances = _parse_initial_balances(args["initial_balances"])
            live_state = self.state.ledger.state
            for uan in uans:
                if any(
                    transaction.uan == uan
                    for transaction in live_state.transactions.values()
                ):
                    raise ValueError(
                        f"cannot set opening balances for UAN {uan!r} "
                        "after ledger transactions exist"
                    )

            all_balances = dict(live_state.initial_balances)
            for key, amount in new_balances.items():
                if key[0] not in uans:
                    raise ValueError(
                        f"initial balance UAN {key[0]!r} is not in this "
                        "opening_balances command"
                    )
                existing = all_balances.get(key)
                if existing is not None and existing != amount:
                    raise ValueError(
                        f"initial balance for {key[0]!r}/{key[1].value} "
                        "conflicts with the repository"
                    )
                all_balances[key] = amount

            self.state.ledger.state = replace(
                live_state,
                initial_balances=all_balances,
            )
            return f"recorded opening balances for {len(uans)} member(s)"

        if command.name == "annual_interest":
            uans = _parse_uans(args["uans"])
            for uan in uans:
                self._validate_registered_member(uan)
            annual_interest_rate = Decimal(args["annual_interest_rate"])
            financial_year_start = int(args["financial_year_start"])
            live_state = self.state.ledger.state
            staged_repository = InMemoryLedgerRepository()
            staged_repository.state = deepcopy(live_state)
            if args.get("initial_balances"):
                new_balances = _parse_initial_balances(
                    args["initial_balances"]
                )
                all_balances = dict(staged_repository.state.initial_balances)
                for key, amount in new_balances.items():
                    if key[0] not in uans:
                        raise ValueError(
                            f"initial balance UAN {key[0]!r} is not in this "
                            "annual_interest command"
                        )
                    existing = all_balances.get(key)
                    if existing is not None and existing != amount:
                        raise ValueError(
                            f"initial balance for {key[0]!r}/{key[1].value} "
                            "conflicts with the repository"
                        )
                    all_balances[key] = amount
                staged_repository.state = replace(
                    staged_repository.state,
                    initial_balances=all_balances,
                )
            results = AnnualInterestWorkflow(staged_repository).process(
                uans,
                financial_year_start=financial_year_start,
                annual_interest_rate=annual_interest_rate,
            )
            if staged_repository.state != live_state:
                self.state.ledger.state = staged_repository.state
            for item in results.member_results:
                self.state.annual_interest_results[
                    (item.uan, item.financial_year_start)
                ] = item
            return f"recorded annual interest for {len(results.member_results)} member(s)"

        if command.name == "taxable_interest":
            uans = _parse_uans(args["uans"])
            for uan in uans:
                self._validate_registered_member(uan)
            financial_year_start = int(args["financial_year_start"])
            interest_results = {
                uan: self.state.annual_interest_results[(uan, financial_year_start)]
                for uan in uans
                if (uan, financial_year_start)
                in self.state.annual_interest_results
            }
            result = TaxableInterestWorkflow(
                self.state.ledger,
                self.state.taxable_interest,
            ).process(
                uans,
                financial_year_start=financial_year_start,
                annual_interest_results=interest_results,
            )
            return (
                f"recorded taxable-interest information for "
                f"{len(result.member_records)} member(s)"
            )

        if command.name == "remittance_charge":
            self._validate_registered_member(args["uan"])
            self._validate_source_reference(
                args["source_record_id"],
                args["uan"],
                _parse_month(args["wage_month"]),
            )
            remittance = Remittance(
                remittance_event_id=args["remittance_event_id"],
                source_record_id=args["source_record_id"],
                uan=args["uan"],
                wage_month=_parse_month(args["wage_month"]),
                remittance_date=_parse_date(args["remittance_date"]),
                amount_paid=Decimal(args["amount_paid"]),
            )
            result = RemittanceChargeWorkflow(
                self.state.remittance_charges
            ).process(
                [
                    RemittanceAssessmentRequest(
                        remittance=remittance,
                        amount_due=Decimal(args["amount_due"]),
                        section_7q_delay_days=(
                            int(args["section_7q_delay_days"])
                            if args.get("section_7q_delay_days")
                            else None
                        ),
                    )
                ],
                day_count_basis=int(args["day_count_basis"]),
            )
            return (
                f"assessed remittance event "
                f"{result.assessments[0].assessment.remittance_event_id}"
            )

        if command.name == "withdrawal":
            return self._process_withdrawal(command)

        if command.name == "passbook":
            self._validate_registered_member(args["uan"])
            report = PassbookReportService(
                self.state.registration,
                self.state.ledger,
                self.state.taxable_interest,
            ).generate(args["uan"])
            output_path = self._output_file(
                args.get("output_file", f"passbooks/{args['uan']}.csv")
            )
            PassbookReportService.export_csv(report, output_path)
            return f"wrote passbook to {output_path.relative_to(self.project_root)}"

        if command.name == "establishment_summary":
            establishment_id = args["establishment_id"]
            if self.state.registration.get_establishment(establishment_id) is None:
                raise ValueError(
                    f"unknown establishment ID {establishment_id!r}"
                )
            report = EstablishmentRemittanceSummaryService(
                self.state.registration,
                self.state.ledger,
                self.state.remittance_charges,
            ).generate(
                establishment_id,
                _parse_month(args["period_start"]),
                _parse_month(args["period_end"]),
            )
            output_path = self._output_file(
                args.get(
                    "output_file",
                    f"remittance/{establishment_id}_summary.csv",
                )
            )
            EstablishmentRemittanceSummaryService.export_csv(
                report, output_path
            )
            return (
                f"wrote establishment summary to "
                f"{output_path.relative_to(self.project_root)}"
            )

        raise CommandProcessingError(
            command.row_number,
            f"unsupported command {command.name!r}",
        )

    def _process_withdrawal(self, command: ValidatedCommand) -> str:
        args = command.arguments
        claims = read_claims_csv(
            self._data_file(args.get("claims_file", "claims.csv"))
        )
        claim = next(
            (
                item
                for item in claims
                if item.claim_id == args["claim_id"]
            ),
            None,
        )
        if claim is None:
            raise ValueError(
                f"claim ID {args['claim_id']!r} was not found in claims CSV"
            )
        member = self.state.registration.get_member(claim.uan)
        if member is None:
            raise ValueError(f"claim references unknown UAN {claim.uan!r}")
        history = tuple(item for item in claims if item.uan == claim.uan)
        result = WithdrawalWorkflow(self.state.ledger).process(
            [
                WithdrawalRequest(
                    member=member,
                    claim=claim,
                    claim_history=history,
                    claim_history_complete=(
                        args["claim_history_complete"] == "true"
                    ),
                    attributable_employee_interest=(
                        Decimal(args["attributable_employee_interest"])
                        if args.get("attributable_employee_interest")
                        else None
                    ),
                )
            ]
        )
        posting = result.postings[0]
        return (
            f"{'retried' if posting.already_posted else 'processed'} "
            f"withdrawal claim {posting.claim.claim_id}"
        )

    def _validate_registered_member(self, uan: str) -> None:
        if self.state.registration.get_member(uan) is None:
            raise ValueError(f"unknown member UAN {uan!r}")

    def _validate_source_reference(
        self,
        source_record_id: str,
        uan: str,
        wage_month: date,
    ) -> None:
        source = self.state.ledger.state.source_records.get(source_record_id)
        if source is None:
            raise ValueError(
                f"unknown contribution source_record_id {source_record_id!r}"
            )
        if source.uan != uan or source.wage_month != wage_month:
            raise ValueError(
                f"source record {source_record_id!r} does not match the "
                "supplied UAN and wage month"
            )

    def _data_file(self, relative_path: str) -> Path:
        return self._safe_path(relative_path, self.data_directory, input_path=True)

    def _output_file(self, relative_path: str) -> Path:
        return self._safe_path(
            relative_path, self.output_directory, input_path=False
        )

    def _safe_path(
        self,
        value: str | Path,
        base_directory: Path,
        *,
        input_path: bool,
    ) -> Path:
        relative = Path(value)
        if relative.is_absolute() or any(
            part in {"..", ""} for part in relative.parts
        ):
            raise ValueError("paths must be relative and cannot contain '..'")
        resolved = (base_directory / relative).resolve()
        if not resolved.is_relative_to(base_directory):
            raise ValueError("resolved path must remain inside its allowed directory")
        if input_path:
            if not resolved.is_file():
                raise ValueError(f"input file does not exist: {resolved}")
        elif not resolved.parent.is_dir():
            raise ValueError(
                f"output directory does not exist: {resolved.parent}"
            )
        return resolved

    def _validate_required_arguments(
        self,
        row_number: int,
        name: str,
        values: Mapping[str, str],
    ) -> None:
        required: Mapping[str, frozenset[str]] = {
            "register": frozenset(),
            "process_ecr": frozenset({"wages_at_joining"}),
            "opening_balances": frozenset({"uans", "initial_balances"}),
            "annual_interest": frozenset(
                {"uans", "financial_year_start", "annual_interest_rate"}
            ),
            "taxable_interest": frozenset(
                {"uans", "financial_year_start"}
            ),
            "remittance_charge": frozenset(
                {
                    "remittance_event_id",
                    "source_record_id",
                    "uan",
                    "wage_month",
                    "remittance_date",
                    "amount_paid",
                    "amount_due",
                    "day_count_basis",
                }
            ),
            "withdrawal": frozenset(
                {"claim_id", "claim_history_complete"}
            ),
            "passbook": frozenset({"uan"}),
            "establishment_summary": frozenset(
                {"establishment_id", "period_start", "period_end"}
            ),
        }
        missing = sorted(required[name] - values.keys())
        if missing:
            raise CommandProcessingError(
                row_number,
                f"{name} requires: " + ", ".join(missing),
            )

    def _normalize_arguments(
        self,
        row_number: int,
        name: str,
        values: Mapping[str, str],
    ) -> dict[str, str]:
        normalized = dict(values)
        try:
            if name == "opening_balances":
                uans = _parse_uans(values["uans"])
                normalized["uans"] = ";".join(uans)
                new_balances = _parse_initial_balances(
                    values["initial_balances"]
                )
                for balance_uan, _ledger_type in new_balances:
                    if balance_uan not in uans:
                        raise ValueError(
                            f"initial balance UAN {balance_uan!r} is not "
                            "in this opening_balances command"
                        )
                for uan in uans:
                    missing_ledgers = {
                        ledger_type
                        for ledger_type in LedgerType
                        if (uan, ledger_type) not in new_balances
                    }
                    if missing_ledgers:
                        raise ValueError(
                            f"initial balances for {uan!r} require all three "
                            "ledger types"
                        )
            if name in {"annual_interest", "taxable_interest"}:
                normalized["financial_year_start"] = str(
                    _parse_integer(values["financial_year_start"], "financial_year_start")
                )
            if name == "annual_interest":
                normalized["annual_interest_rate"] = str(
                    _parse_decimal(
                        values["annual_interest_rate"],
                        "annual_interest_rate",
                    )
                )
                if Decimal(normalized["annual_interest_rate"]) < 0:
                    raise ValueError("annual_interest_rate cannot be negative")
                _parse_uans(values["uans"])
                if values.get("initial_balances"):
                    _parse_initial_balances(values["initial_balances"])
            if name == "taxable_interest":
                _parse_uans(values["uans"])
            if name == "process_ecr":
                _parse_wages_map(values["wages_at_joining"])
            if name == "remittance_charge":
                normalized["wage_month"] = _parse_month(
                    values["wage_month"]
                ).isoformat()
                normalized["remittance_date"] = _parse_date(
                    values["remittance_date"]
                ).isoformat()
                for field_name in ("amount_paid", "amount_due"):
                    _parse_decimal(values[field_name], field_name)
                normalized["day_count_basis"] = str(
                    _parse_integer(values["day_count_basis"], "day_count_basis")
                )
                if int(normalized["day_count_basis"]) <= 0:
                    raise ValueError("day_count_basis must be greater than zero")
                if values.get("section_7q_delay_days"):
                    normalized["section_7q_delay_days"] = str(
                        _parse_integer(
                            values["section_7q_delay_days"],
                            "section_7q_delay_days",
                        )
                    )
            if name == "withdrawal":
                if values["claim_history_complete"].casefold() not in {
                    "true",
                    "false",
                }:
                    raise ValueError(
                        "claim_history_complete must be true or false"
                    )
                normalized["claim_history_complete"] = (
                    values["claim_history_complete"].casefold()
                )
                if values.get("attributable_employee_interest"):
                    _parse_decimal(
                        values["attributable_employee_interest"],
                        "attributable_employee_interest",
                    )
            if name == "establishment_summary":
                normalized["period_start"] = _parse_month(
                    values["period_start"]
                ).isoformat()
                normalized["period_end"] = _parse_month(
                    values["period_end"]
                ).isoformat()
                if normalized["period_end"] < normalized["period_start"]:
                    raise ValueError("period_end cannot precede period_start")
        except (KeyError, TypeError, ValueError) as error:
            raise CommandProcessingError(row_number, str(error)) from error
        return normalized

    def _validate_command_paths(
        self,
        row_number: int,
        name: str,
        values: Mapping[str, str],
    ) -> None:
        try:
            input_fields = {
                "register": (
                    ("establishments_file", "establishments.csv"),
                    ("members_file", "members.csv"),
                ),
                "process_ecr": (("ecr_file", "ecr.csv"),),
                "withdrawal": (("claims_file", "claims.csv"),),
            }.get(name, ())
            for field_name, default in input_fields:
                self._data_file(values.get(field_name, default))
            if name in {"passbook", "establishment_summary"}:
                default = (
                    f"passbooks/{values['uan']}.csv"
                    if name == "passbook"
                    else f"remittance/{values['establishment_id']}_summary.csv"
                )
                self._output_file(values.get("output_file", default))
        except (OSError, ValueError) as error:
            raise CommandProcessingError(row_number, str(error)) from error


def build_argument_parser() -> argparse.ArgumentParser:
    """Return CLI help for the provisional command-file runner."""
    parser = argparse.ArgumentParser(
        prog="python -m src.main",
        description=(
            "Run the project's provisional sequential command CSV. "
            "The instructor's official command format is not yet available."
        ),
    )
    parser.add_argument(
        "--commands",
        default="commands.csv",
        help="commands CSV filename relative to data/ (default: commands.csv)",
    )
    return parser


def run_cli(
    argv: Sequence[str] | None = None,
    *,
    project_root: str | Path | None = None,
) -> int:
    """Parse CLI arguments and run a command file with standard exit status."""
    parser = build_argument_parser()
    arguments = parser.parse_args(argv)
    root = Path(project_root) if project_root is not None else Path.cwd()
    return CommandProcessor(root).run_file(arguments.commands)


def _parse_wages_map(value: str) -> dict[str, Decimal]:
    result: dict[str, Decimal] = {}
    for pair in value.split(";"):
        uan, separator, amount = pair.partition("=")
        if not separator or not uan.strip() or not amount.strip():
            raise ValueError(
                "wages_at_joining must use UAN=decimal pairs separated by ';'"
            )
        normalized_uan = uan.strip()
        if normalized_uan in result:
            raise ValueError(
                f"duplicate wages_at_joining entry for {normalized_uan!r}"
            )
        result[normalized_uan] = _parse_decimal(
            amount.strip(), "wages_at_joining"
        )
    return result


def _parse_uans(value: str) -> tuple[str, ...]:
    uans = tuple(item.strip() for item in value.split(";") if item.strip())
    if not uans:
        raise ValueError("uans must contain at least one semicolon-separated UAN")
    if len(set(uans)) != len(uans):
        raise ValueError("uans contains duplicate values")
    return uans


def _parse_initial_balances(
    value: str,
) -> dict[tuple[str, LedgerType], Decimal]:
    result: dict[tuple[str, LedgerType], Decimal] = {}
    for pair in value.split(";"):
        key_text, separator, amount_text = pair.partition("=")
        uan, colon, ledger_name = key_text.partition(":")
        if (
            not separator
            or not colon
            or not uan.strip()
            or not ledger_name.strip()
            or not amount_text.strip()
        ):
            raise ValueError(
                "initial_balances must use UAN:LEDGER=decimal pairs "
                "separated by ';'"
            )
        try:
            ledger_type = LedgerType(ledger_name.strip().upper())
        except ValueError as error:
            raise ValueError(
                f"unknown ledger type {ledger_name.strip()!r}"
            ) from error
        key = (uan.strip(), ledger_type)
        if key in result:
            raise ValueError(
                f"duplicate initial balance for {key[0]!r}/{ledger_type.value}"
            )
        amount = _parse_decimal(amount_text.strip(), "initial_balances")
        if amount < 0:
            raise ValueError("initial balances cannot be negative")
        result[key] = amount
    return result


def _parse_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"expected ISO date YYYY-MM-DD, got {value!r}") from error
    if parsed.isoformat() != value:
        raise ValueError(f"expected ISO date YYYY-MM-DD, got {value!r}")
    return parsed


def _parse_month(value: str) -> date:
    parsed = _parse_date(value)
    if parsed.day != 1:
        raise ValueError("month values must be first-of-month ISO dates")
    return parsed


def _parse_decimal(value: str, field_name: str) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"{field_name} must be a decimal number") from error
    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return result


def _parse_integer(value: str, field_name: str) -> int:
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"{field_name} must be an integer") from error

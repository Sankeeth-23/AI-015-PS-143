"""File-specific CSV schemas for the supported project input files."""

from datetime import date
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import cast

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.member import Member
from src.models.withdrawal_claim import (
    WithdrawalCategory,
    WithdrawalClaim,
    WithdrawalClaimStatus,
)
from src.utils.csv_reader import CsvSchema, parse_text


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
)
CLAIM_HEADERS = (
    "claim_id",
    "uan",
    "category",
    "claim_date",
    "effective_withdrawal_date",
    "requested_amount",
    "status",
)
CLAIM_OPTIONAL_HEADERS = ("source_reference",)


def parse_date(value: str) -> date:
    """Parse an ISO-8601 calendar date."""
    parsed = parse_text(value)
    try:
        result = date.fromisoformat(parsed)
    except ValueError as error:
        raise ValueError("expected an ISO date in YYYY-MM-DD format") from error
    if result.isoformat() != parsed:
        raise ValueError("expected an ISO date in YYYY-MM-DD format")
    return result


def parse_decimal(value: str) -> Decimal:
    """Parse a finite Decimal without locale-dependent separators."""
    parsed = parse_text(value)
    try:
        amount = Decimal(parsed)
    except InvalidOperation as error:
        raise ValueError("expected a decimal number") from error
    if not amount.is_finite():
        raise ValueError("decimal value must be finite")
    return amount


def parse_integer(value: str) -> int:
    """Parse an integer without accepting fractional notation."""
    parsed = parse_text(value)
    try:
        return int(parsed)
    except ValueError as error:
        raise ValueError("expected an integer") from error


def parse_boolean(value: str) -> bool:
    """Parse only the explicit true/false boolean spellings."""
    parsed = parse_text(value).casefold()
    if parsed == "true":
        return True
    if parsed == "false":
        return False
    raise ValueError("expected 'true' or 'false'")


def _enum_value(
    enum_type: type[WithdrawalCategory] | type[WithdrawalClaimStatus],
    value: str,
) -> WithdrawalCategory | WithdrawalClaimStatus:
    parsed = parse_text(value).upper()
    try:
        return enum_type(parsed)
    except ValueError as error:
        choices = ", ".join(member.value for member in enum_type)
        raise ValueError(f"expected one of: {choices}") from error


def _string(record: dict[str, str], field: str) -> str:
    try:
        return parse_text(record[field])
    except ValueError as error:
        raise ValueError(f"{field}: {error}") from error


def _date(record: dict[str, str], field: str) -> date:
    try:
        return parse_date(record[field])
    except ValueError as error:
        raise ValueError(f"{field}: {error}") from error


def _decimal(record: dict[str, str], field: str) -> Decimal:
    try:
        return parse_decimal(record[field])
    except ValueError as error:
        raise ValueError(f"{field}: {error}") from error


def _integer(record: dict[str, str], field: str) -> int:
    try:
        return parse_integer(record[field])
    except ValueError as error:
        raise ValueError(f"{field}: {error}") from error


def _boolean(record: dict[str, str], field: str) -> bool:
    try:
        return parse_boolean(record[field])
    except ValueError as error:
        raise ValueError(f"{field}: {error}") from error


def _member(record: dict[str, str]) -> Member:
    return Member(
        uan=_string(record, "uan"),
        name=_string(record, "name"),
        date_of_birth=_date(record, "date_of_birth"),
        joining_date=_date(record, "joining_date"),
        eps_membership_status=_boolean(record, "eps_membership_status"),
        higher_pension_option=_boolean(record, "higher_pension_option"),
        member_actual_wage_option=_boolean(record, "member_actual_wage_option"),
        employer_actual_wage_option=_boolean(
            record, "employer_actual_wage_option"
        ),
        establishment_id=_string(record, "establishment_id"),
    )


def _establishment(record: dict[str, str]) -> Establishment:
    return Establishment(
        establishment_id=_string(record, "establishment_id"),
        establishment_name=_string(record, "establishment_name"),
        employee_count=_integer(record, "employee_count"),
        notified_sick_unit_status=_boolean(
            record, "notified_sick_unit_status"
        ),
    )


def _contribution(record: dict[str, str]) -> Contribution:
    return Contribution(
        uan=_string(record, "uan"),
        wage_month=_date(record, "wage_month"),
        epf_wages=_decimal(record, "epf_wages"),
        eps_wages=_decimal(record, "eps_wages"),
        basic_plus_da=_decimal(record, "basic_plus_da"),
        vpf_percentage=_decimal(record, "vpf_percentage"),
        remittance_date=_date(record, "remittance_date"),
    )


def _claim(record: dict[str, str]) -> WithdrawalClaim:
    raw_source_reference = record.get("source_reference", "").strip()
    try:
        category = _enum_value(WithdrawalCategory, record["category"])
    except ValueError as error:
        raise ValueError(f"category: {error}") from error
    try:
        status = _enum_value(WithdrawalClaimStatus, record["status"])
    except ValueError as error:
        raise ValueError(f"status: {error}") from error
    return WithdrawalClaim(
        claim_id=_string(record, "claim_id"),
        uan=_string(record, "uan"),
        category=cast(WithdrawalCategory, category),
        claim_date=_date(record, "claim_date"),
        effective_withdrawal_date=_date(
            record, "effective_withdrawal_date"
        ),
        requested_amount=_decimal(record, "requested_amount"),
        status=cast(WithdrawalClaimStatus, status),
        source_reference=raw_source_reference or None,
    )


MEMBER_SCHEMA = CsvSchema[Member](MEMBER_HEADERS, _member)
ESTABLISHMENT_SCHEMA = CsvSchema[Establishment](
    ESTABLISHMENT_HEADERS, _establishment
)
CLAIM_SCHEMA = CsvSchema[WithdrawalClaim](
    CLAIM_HEADERS,
    _claim,
    optional_headers=CLAIM_OPTIONAL_HEADERS,
)
COMMAND_SCHEMA = CsvSchema[dict[str, str]](
    ("command",),
    lambda record: dict(record),
    allow_extra_headers=True,
)


@dataclass(frozen=True)
class ECRInput:
    """An ECR contribution and an optional source-provided stable row ID."""

    contribution: Contribution
    source_record_id: str | None


def _ecr_input(record: dict[str, str]) -> ECRInput:
    source_record_id = record.get("source_record_id", "").strip() or None
    return ECRInput(
        contribution=_contribution(record),
        source_record_id=source_record_id,
    )


ECR_SCHEMA = CsvSchema[ECRInput](
    ECR_HEADERS,
    _ecr_input,
    optional_headers=("source_record_id",),
)

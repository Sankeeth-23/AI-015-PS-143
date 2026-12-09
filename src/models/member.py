"""Member data used by the EPF ledger engine."""

from dataclasses import dataclass
from datetime import date


@dataclass
class Member:
    """Stores a member's identity, dates, options, and establishment."""

    uan: str
    name: str
    date_of_birth: date
    joining_date: date
    eps_membership_status: bool
    higher_pension_option: bool
    member_actual_wage_option: bool
    employer_actual_wage_option: bool
    establishment_id: str

    def __post_init__(self) -> None:
        """Check that required identity and status fields have valid values."""
        for field_name in ("uan", "name", "establishment_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be empty")

        for field_name in ("date_of_birth", "joining_date"):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")

        for field_name in (
            "eps_membership_status",
            "higher_pension_option",
            "member_actual_wage_option",
            "employer_actual_wage_option",
        ):
            if type(getattr(self, field_name)) is not bool:
                raise TypeError(f"{field_name} must be a boolean")

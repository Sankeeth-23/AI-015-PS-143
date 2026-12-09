"""Establishment data used by the EPF ledger engine."""

from dataclasses import dataclass


@dataclass
class Establishment:
    """Stores an establishment's identity, employee count, and status."""

    establishment_id: str
    establishment_name: str
    employee_count: int
    notified_sick_unit_status: bool

    def __post_init__(self) -> None:
        """Check required text and the types and values of other fields."""
        for field_name in ("establishment_id", "establishment_name"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be empty")

        if type(self.employee_count) is not int:
            raise TypeError("employee_count must be an integer")
        if self.employee_count < 0:
            raise ValueError("employee_count cannot be negative")

        if type(self.notified_sick_unit_status) is not bool:
            raise TypeError("notified_sick_unit_status must be a boolean")

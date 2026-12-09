"""Monthly contribution input data used by the EPF ledger engine."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass
class Contribution:
    """Stores reported wages, VPF percentage, and remittance date."""

    uan: str
    wage_month: date
    epf_wages: Decimal
    eps_wages: Decimal
    basic_plus_da: Decimal
    vpf_percentage: Decimal
    remittance_date: date

    def __post_init__(self) -> None:
        """Check required identifiers, dates, and decimal values."""
        if not isinstance(self.uan, str):
            raise TypeError("uan must be a string")
        if not self.uan.strip():
            raise ValueError("uan cannot be empty")

        for field_name in ("wage_month", "remittance_date"):
            if type(getattr(self, field_name)) is not date:
                raise TypeError(f"{field_name} must be a datetime.date")

        for field_name in ("epf_wages", "eps_wages", "basic_plus_da"):
            value = getattr(self, field_name)
            if not isinstance(value, Decimal):
                raise TypeError(f"{field_name} must be a Decimal")
            if not value.is_finite():
                raise ValueError(f"{field_name} must be finite")
            if value < Decimal("0"):
                raise ValueError(f"{field_name} cannot be negative")

        if not isinstance(self.vpf_percentage, Decimal):
            raise TypeError("vpf_percentage must be a Decimal")
        if not self.vpf_percentage.is_finite():
            raise ValueError("vpf_percentage must be finite")
        if not Decimal("0") <= self.vpf_percentage <= Decimal("100"):
            raise ValueError("vpf_percentage must be between 0 and 100")

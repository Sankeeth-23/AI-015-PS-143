"""Auditable monthly Basic + DA history linked to contribution source rows."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class MemberWageRecord:
    """Basic + DA reported for one member and one source contribution row."""

    uan: str
    wage_month: date
    basic_plus_da: Decimal
    source_record_id: str
    correction_of_source_record_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("uan", "source_record_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str):
                raise TypeError(f"{field_name} must be a string")
            if not value.strip():
                raise ValueError(f"{field_name} cannot be blank")

        if type(self.wage_month) is not date:
            raise TypeError("wage_month must be a datetime.date")
        if self.wage_month.day != 1:
            raise ValueError("wage_month must be the first day of its month")

        if not isinstance(self.basic_plus_da, Decimal):
            raise TypeError("basic_plus_da must be a Decimal")
        if not self.basic_plus_da.is_finite():
            raise ValueError("basic_plus_da must be finite")
        if self.basic_plus_da < Decimal("0"):
            raise ValueError("basic_plus_da cannot be negative")

        if self.correction_of_source_record_id is not None:
            if not isinstance(self.correction_of_source_record_id, str):
                raise TypeError(
                    "correction_of_source_record_id must be a string or None"
                )
            if not self.correction_of_source_record_id.strip():
                raise ValueError(
                    "correction_of_source_record_id cannot be blank"
                )
            if (
                self.correction_of_source_record_id
                == self.source_record_id
            ):
                raise ValueError(
                    "a wage record cannot correct its own source record"
                )

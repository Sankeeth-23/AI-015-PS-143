from datetime import date, datetime
from decimal import Decimal

import pytest

from src.models.member_wage_record import MemberWageRecord


def make_record(**overrides) -> MemberWageRecord:
    values = {
        "uan": "001234567890",
        "wage_month": date(2025, 1, 1),
        "basic_plus_da": Decimal("1200.00"),
        "source_record_id": "ECR-ROW-1",
    }
    values.update(overrides)
    return MemberWageRecord(**values)


def test_member_wage_record_accepts_valid_monthly_wages() -> None:
    record = make_record()

    assert record.uan == "001234567890"
    assert record.wage_month == date(2025, 1, 1)
    assert record.basic_plus_da == Decimal("1200.00")
    assert record.source_record_id == "ECR-ROW-1"
    assert record.correction_of_source_record_id is None


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("uan", " ", ValueError),
        ("source_record_id", "", ValueError),
        ("wage_month", "2025-01-01", TypeError),
        ("wage_month", datetime(2025, 1, 1), TypeError),
        ("wage_month", date(2025, 1, 2), ValueError),
        ("basic_plus_da", 1200.0, TypeError),
        ("basic_plus_da", Decimal("-0.01"), ValueError),
        ("basic_plus_da", Decimal("NaN"), ValueError),
        ("basic_plus_da", Decimal("Infinity"), ValueError),
    ],
)
def test_member_wage_record_rejects_invalid_values(
    field: str, value: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        make_record(**{field: value})


def test_member_wage_record_preserves_explicit_correction_link() -> None:
    record = make_record(
        source_record_id="ECR-CORRECTION-1",
        correction_of_source_record_id="ECR-ROW-1",
    )

    assert record.correction_of_source_record_id == "ECR-ROW-1"


def test_member_wage_record_rejects_self_correction() -> None:
    with pytest.raises(ValueError, match="cannot correct its own"):
        make_record(correction_of_source_record_id="ECR-ROW-1")

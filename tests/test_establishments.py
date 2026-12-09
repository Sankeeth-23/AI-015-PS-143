import pytest

from src.models.establishment import Establishment


def test_establishment_accepts_valid_values() -> None:
    establishment = Establishment(
        establishment_id="EST-001",
        establishment_name="Example Works",
        employee_count=25,
        notified_sick_unit_status=False,
    )

    assert establishment.establishment_id == "EST-001"
    assert establishment.employee_count == 25
    assert establishment.notified_sick_unit_status is False


def test_establishment_rejects_empty_name() -> None:
    with pytest.raises(ValueError, match="establishment_name cannot be empty"):
        Establishment(
            establishment_id="EST-001",
            establishment_name=" ",
            employee_count=25,
            notified_sick_unit_status=False,
        )


def test_establishment_rejects_negative_employee_count() -> None:
    with pytest.raises(ValueError, match="employee_count cannot be negative"):
        Establishment(
            establishment_id="EST-001",
            establishment_name="Example Works",
            employee_count=-1,
            notified_sick_unit_status=False,
        )


def test_establishment_rejects_boolean_employee_count() -> None:
    with pytest.raises(TypeError, match="employee_count must be an integer"):
        Establishment(
            establishment_id="EST-001",
            establishment_name="Example Works",
            employee_count=True,
            notified_sick_unit_status=False,
        )

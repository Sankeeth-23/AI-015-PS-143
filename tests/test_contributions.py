from datetime import date
from decimal import Decimal

import pytest

from src.models.contribution import Contribution


def test_contribution_accepts_valid_values() -> None:
    contribution = Contribution(
        uan="001234567890",
        wage_month=date(2025, 1, 1),
        epf_wages=Decimal("15000.00"),
        eps_wages=Decimal("15000.00"),
        basic_plus_da=Decimal("18000.00"),
        vpf_percentage=Decimal("5.5"),
        remittance_date=date(2025, 2, 10),
    )

    assert contribution.uan == "001234567890"
    assert contribution.wage_month == date(2025, 1, 1)
    assert contribution.epf_wages == Decimal("15000.00")
    assert contribution.vpf_percentage == Decimal("5.5")


def test_contribution_rejects_empty_uan() -> None:
    with pytest.raises(ValueError, match="uan cannot be empty"):
        Contribution(
            uan="",
            wage_month=date(2025, 1, 1),
            epf_wages=Decimal("15000"),
            eps_wages=Decimal("15000"),
            basic_plus_da=Decimal("18000"),
            vpf_percentage=Decimal("5"),
            remittance_date=date(2025, 2, 10),
        )


def test_contribution_rejects_non_decimal_wages() -> None:
    with pytest.raises(TypeError, match="epf_wages must be a Decimal"):
        Contribution(
            uan="001234567890",
            wage_month=date(2025, 1, 1),
            epf_wages=15000,  # type: ignore[arg-type]
            eps_wages=Decimal("15000"),
            basic_plus_da=Decimal("18000"),
            vpf_percentage=Decimal("5"),
            remittance_date=date(2025, 2, 10),
        )


def test_contribution_rejects_negative_wages() -> None:
    with pytest.raises(ValueError, match="epf_wages cannot be negative"):
        Contribution(
            uan="001234567890",
            wage_month=date(2025, 1, 1),
            epf_wages=Decimal("-1"),
            eps_wages=Decimal("15000"),
            basic_plus_da=Decimal("18000"),
            vpf_percentage=Decimal("5"),
            remittance_date=date(2025, 2, 10),
        )


def test_contribution_rejects_vpf_percentage_over_100() -> None:
    with pytest.raises(ValueError, match="vpf_percentage must be between 0 and 100"):
        Contribution(
            uan="001234567890",
            wage_month=date(2025, 1, 1),
            epf_wages=Decimal("15000"),
            eps_wages=Decimal("15000"),
            basic_plus_da=Decimal("18000"),
            vpf_percentage=Decimal("100.01"),
            remittance_date=date(2025, 2, 10),
        )


def test_contribution_rejects_non_date_remittance_date() -> None:
    with pytest.raises(TypeError, match="remittance_date must be a datetime.date"):
        Contribution(
            uan="001234567890",
            wage_month=date(2025, 1, 1),
            epf_wages=Decimal("15000"),
            eps_wages=Decimal("15000"),
            basic_plus_da=Decimal("18000"),
            vpf_percentage=Decimal("5"),
            remittance_date="2025-02-10",  # type: ignore[arg-type]
        )

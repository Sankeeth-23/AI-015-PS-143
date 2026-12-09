from datetime import date

import pytest

from src.models.member import Member


def test_member_accepts_valid_values() -> None:
    member = Member(
        uan="001234567890",
        name="Asha Kumar",
        date_of_birth=date(1995, 4, 12),
        joining_date=date(2020, 6, 1),
        eps_membership_status=True,
        higher_pension_option=False,
        member_actual_wage_option=False,
        employer_actual_wage_option=False,
        establishment_id="EST-001",
    )

    assert member.uan == "001234567890"
    assert member.date_of_birth == date(1995, 4, 12)
    assert member.establishment_id == "EST-001"


def test_member_rejects_empty_uan() -> None:
    with pytest.raises(ValueError, match="uan cannot be empty"):
        Member(
            uan=" ",
            name="Asha Kumar",
            date_of_birth=date(1995, 4, 12),
            joining_date=date(2020, 6, 1),
            eps_membership_status=True,
            higher_pension_option=False,
            member_actual_wage_option=False,
            employer_actual_wage_option=False,
            establishment_id="EST-001",
        )


def test_member_rejects_non_date_birth_date() -> None:
    with pytest.raises(TypeError, match="date_of_birth must be a datetime.date"):
        Member(
            uan="001234567890",
            name="Asha Kumar",
            date_of_birth="1995-04-12",  # type: ignore[arg-type]
            joining_date=date(2020, 6, 1),
            eps_membership_status=True,
            higher_pension_option=False,
            member_actual_wage_option=False,
            employer_actual_wage_option=False,
            establishment_id="EST-001",
        )


def test_member_rejects_non_boolean_status() -> None:
    with pytest.raises(TypeError, match="eps_membership_status must be a boolean"):
        Member(
            uan="001234567890",
            name="Asha Kumar",
            date_of_birth=date(1995, 4, 12),
            joining_date=date(2020, 6, 1),
            eps_membership_status="yes",  # type: ignore[arg-type]
            higher_pension_option=False,
            member_actual_wage_option=False,
            employer_actual_wage_option=False,
            establishment_id="EST-001",
        )

from datetime import date
from decimal import Decimal

import pytest

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.member import Member
from src.services.contribution_service import calculate_contribution


def make_member(
    *,
    date_of_birth: date = date(1990, 1, 1),
    joining_date: date = date(2020, 1, 1),
    eps_membership_status: bool = True,
    member_actual_wage_option: bool = False,
    employer_actual_wage_option: bool = False,
) -> Member:
    return Member(
        uan="001234567890",
        name="Asha Kumar",
        date_of_birth=date_of_birth,
        joining_date=joining_date,
        eps_membership_status=eps_membership_status,
        higher_pension_option=False,
        member_actual_wage_option=member_actual_wage_option,
        employer_actual_wage_option=employer_actual_wage_option,
        establishment_id="EST-001",
    )


def make_establishment(
    *,
    employee_count: int = 20,
    notified_sick_unit_status: bool = False,
) -> Establishment:
    return Establishment(
        establishment_id="EST-001",
        establishment_name="Example Works",
        employee_count=employee_count,
        notified_sick_unit_status=notified_sick_unit_status,
    )


def make_contribution(
    *,
    epf_wages: Decimal = Decimal("15000"),
    eps_wages: Decimal = Decimal("15000"),
    basic_plus_da: Decimal = Decimal("20000"),
    vpf_percentage: Decimal = Decimal("0"),
    wage_month: date = date(2025, 1, 1),
) -> Contribution:
    return Contribution(
        uan="001234567890",
        wage_month=wage_month,
        epf_wages=epf_wages,
        eps_wages=eps_wages,
        basic_plus_da=basic_plus_da,
        vpf_percentage=vpf_percentage,
        remittance_date=date(2025, 2, 10),
    )


def calculate(
    *,
    member: Member | None = None,
    establishment: Establishment | None = None,
    contribution: Contribution | None = None,
    wages_at_joining: Decimal = Decimal("10000"),
):
    return calculate_contribution(
        member or make_member(),
        establishment or make_establishment(),
        contribution or make_contribution(),
        wages_at_joining=wages_at_joining,
    )


@pytest.mark.parametrize(
    ("epf_wages", "expected_wages"),
    [
        (Decimal("15000"), Decimal("15000")),
        (Decimal("15001"), Decimal("15000")),
    ],
)
def test_statutory_wages_use_15000_ceiling(
    epf_wages: Decimal, expected_wages: Decimal
) -> None:
    result = calculate(contribution=make_contribution(epf_wages=epf_wages))

    assert result.contributory_wages == expected_wages


def test_both_actual_wage_options_use_actual_epf_wages() -> None:
    member = make_member(
        member_actual_wage_option=True,
        employer_actual_wage_option=True,
    )

    result = calculate(
        member=member,
        contribution=make_contribution(epf_wages=Decimal("18000")),
    )

    assert result.contributory_wages == Decimal("18000")


def test_only_one_actual_wage_option_uses_wage_ceiling() -> None:
    member = make_member(
        member_actual_wage_option=True,
        employer_actual_wage_option=False,
    )

    result = calculate(
        member=member,
        contribution=make_contribution(epf_wages=Decimal("18000")),
    )

    assert result.contributory_wages == Decimal("15000")


def test_employee_contribution_uses_12_percent_for_regular_establishment() -> None:
    result = calculate()

    assert result.employee_rate == Decimal("12")
    assert result.employee_epf == Decimal("1800")


@pytest.mark.parametrize(
    "establishment",
    [
        make_establishment(employee_count=19),
        make_establishment(notified_sick_unit_status=True),
    ],
)
def test_employee_contribution_uses_10_percent_when_required(
    establishment: Establishment,
) -> None:
    result = calculate(establishment=establishment)

    assert result.employee_rate == Decimal("10")
    assert result.employee_epf == Decimal("1500")


def test_employer_contribution_is_split_between_eps_and_employer_epf() -> None:
    result = calculate(
        contribution=make_contribution(eps_wages=Decimal("10000"))
    )

    assert result.employer_total == Decimal("1800")
    assert result.eps_contribution == Decimal("833")
    assert result.employer_epf == Decimal("967")
    assert result.total_employer_contribution == result.employer_total


def test_eps_is_not_applied_for_ineligible_post_cutoff_joiner() -> None:
    result = calculate(
        member=make_member(
            joining_date=date(2014, 9, 2),
            eps_membership_status=True,
        ),
        wages_at_joining=Decimal("15001"),
    )

    assert result.eps_contribution == Decimal("0")
    assert result.employer_epf == result.employer_total
    assert any("Stored EPS membership is True" in note for note in result.warnings)


def test_eps_diversion_stops_in_the_month_member_turns_58() -> None:
    member = make_member(
        date_of_birth=date(1967, 6, 15),
        eps_membership_status=True,
    )

    result = calculate(
        member=member,
        contribution=make_contribution(wage_month=date(2025, 6, 1)),
    )

    assert result.eps_contribution == Decimal("0")
    assert result.employer_epf == result.employer_total
    assert any("month the member turns 58" in note for note in result.warnings)


def test_vpf_at_zero_percent_is_zero() -> None:
    result = calculate(
        contribution=make_contribution(vpf_percentage=Decimal("0"))
    )

    assert result.vpf_contribution == Decimal("0")
    assert result.total_employee_contribution == result.employee_epf


def test_vpf_at_100_percent_uses_actual_epf_wages() -> None:
    result = calculate(
        contribution=make_contribution(
            epf_wages=Decimal("10000"),
            basic_plus_da=Decimal("12000"),
            vpf_percentage=Decimal("100"),
        )
    )

    assert result.vpf_contribution == Decimal("10000")


def test_vpf_is_capped_at_basic_plus_da() -> None:
    result = calculate(
        contribution=make_contribution(
            epf_wages=Decimal("20000"),
            basic_plus_da=Decimal("15000"),
            vpf_percentage=Decimal("100"),
        )
    )

    assert result.vpf_contribution == Decimal("15000")
    assert any("limited to Basic + DA" in note for note in result.warnings)


def test_contribution_amounts_round_half_up() -> None:
    result = calculate(
        member=make_member(eps_membership_status=False),
        contribution=make_contribution(
            epf_wages=Decimal("12.50"),
            eps_wages=Decimal("12.50"),
            basic_plus_da=Decimal("100"),
            vpf_percentage=Decimal("100"),
        ),
    )

    assert result.employee_epf == Decimal("2")
    assert result.employer_total == Decimal("2")
    assert result.vpf_contribution == Decimal("13")


def test_eps_cannot_exceed_employer_total() -> None:
    result = calculate(
        member=make_member(
            member_actual_wage_option=True,
            employer_actual_wage_option=True,
        ),
        contribution=make_contribution(
            epf_wages=Decimal("1000"),
            eps_wages=Decimal("15000"),
        ),
    )

    assert result.eps_contribution == result.employer_total
    assert result.employer_epf == Decimal("0")
    assert any("EPS was limited to the employer total" in note for note in result.warnings)


def test_wages_at_joining_must_be_non_negative_decimal() -> None:
    with pytest.raises(ValueError, match="wages_at_joining cannot be negative"):
        calculate(wages_at_joining=Decimal("-1"))


def test_only_employer_actual_wage_option_uses_wage_ceiling() -> None:
    member = make_member(
        member_actual_wage_option=False,
        employer_actual_wage_option=True,
    )

    result = calculate(
        member=member,
        contribution=make_contribution(epf_wages=Decimal("18000")),
    )

    assert result.contributory_wages == Decimal("15000")
    assert any("Both actual-wage options are not enabled" in note for note in result.warnings)


def test_joining_on_cutoff_date_with_wages_above_ceiling_still_applies_eps() -> None:
    result = calculate(
        member=make_member(joining_date=date(2014, 9, 1)),
        wages_at_joining=Decimal("15001"),
    )

    assert result.eps_contribution == Decimal("1250")
    assert result.employer_epf == Decimal("550")
    assert not any("BR-04 eligibility check" in note for note in result.warnings)


def test_joining_after_cutoff_with_exact_ceiling_wages_still_applies_eps() -> None:
    result = calculate(
        member=make_member(joining_date=date(2014, 9, 2)),
        wages_at_joining=Decimal("15000"),
    )

    assert result.eps_contribution == Decimal("1250")
    assert result.employer_epf == Decimal("550")
    assert not any("BR-04 eligibility check" in note for note in result.warnings)


def test_eps_uses_eps_wages_above_epf_wages_when_within_employer_total() -> None:
    member = make_member(
        member_actual_wage_option=True,
        employer_actual_wage_option=True,
    )

    result = calculate(
        member=member,
        contribution=make_contribution(
            epf_wages=Decimal("12000"),
            eps_wages=Decimal("15000"),
        ),
    )

    assert result.employer_total == Decimal("1440")
    assert result.eps_contribution == Decimal("1250")
    assert result.employer_epf == Decimal("190")
    assert result.eps_contribution < result.employer_total


def test_vpf_exactly_reaches_basic_plus_da_cap_without_limiting() -> None:
    result = calculate(
        contribution=make_contribution(
            epf_wages=Decimal("20000"),
            basic_plus_da=Decimal("15000"),
            vpf_percentage=Decimal("75"),
        )
    )

    assert result.vpf_contribution == Decimal("15000")
    assert not any("limited to Basic + DA" in note for note in result.warnings)


def test_missing_wages_at_joining_argument_is_rejected() -> None:
    with pytest.raises(TypeError, match="wages_at_joining"):
        calculate_contribution(
            make_member(),
            make_establishment(),
            make_contribution(),
        )


def test_float_wages_at_joining_are_rejected() -> None:
    with pytest.raises(TypeError, match="wages_at_joining must be a Decimal"):
        calculate(wages_at_joining=15001.0)  # type: ignore[arg-type]


def test_nan_wages_at_joining_are_rejected() -> None:
    with pytest.raises(ValueError, match="wages_at_joining must be finite"):
        calculate(wages_at_joining=Decimal("NaN"))


def test_infinite_wages_at_joining_are_rejected() -> None:
    with pytest.raises(ValueError, match="wages_at_joining must be finite"):
        calculate(wages_at_joining=Decimal("Infinity"))


def test_member_turning_58_on_first_day_of_month_has_no_eps() -> None:
    member = make_member(date_of_birth=date(1967, 6, 1))

    result = calculate(
        member=member,
        contribution=make_contribution(wage_month=date(2025, 6, 1)),
    )

    assert result.eps_contribution == Decimal("0")
    assert result.employer_epf == result.employer_total
    assert any("month the member turns 58" in note for note in result.warnings)


def test_member_turning_58_on_last_day_of_month_has_no_eps() -> None:
    member = make_member(date_of_birth=date(1967, 6, 30))

    result = calculate(
        member=member,
        contribution=make_contribution(wage_month=date(2025, 6, 1)),
    )

    assert result.eps_contribution == Decimal("0")
    assert result.employer_epf == result.employer_total
    assert any("month the member turns 58" in note for note in result.warnings)

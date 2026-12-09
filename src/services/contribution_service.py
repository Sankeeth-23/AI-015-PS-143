"""Calculate monthly EPF, EPS, and VPF contribution amounts."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from src.models.contribution import Contribution
from src.models.establishment import Establishment
from src.models.member import Member


WAGE_CEILING = Decimal("15000")
STANDARD_EMPLOYEE_RATE = Decimal("12")
REDUCED_EMPLOYEE_RATE = Decimal("10")
EMPLOYER_RATE = Decimal("12")
EPS_RATE = Decimal("8.33")
EPS_JOINING_RULE_START = date(2014, 9, 1)
RUPEE = Decimal("1")
ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


@dataclass
class ContributionCalculationResult:
    """Contains the calculated amounts and notes explaining the result."""

    contributory_wages: Decimal
    employee_rate: Decimal
    employee_epf: Decimal
    employer_total: Decimal
    employer_epf: Decimal
    eps_contribution: Decimal
    vpf_contribution: Decimal
    total_employee_contribution: Decimal
    total_employer_contribution: Decimal
    warnings: list[str]


def _round_to_rupee(amount: Decimal) -> Decimal:
    """Round a contribution to whole rupees, with halves rounded upward."""
    return amount.quantize(RUPEE, rounding=ROUND_HALF_UP)


def _is_in_eps_turning_58_month(member: Member, wage_month: date) -> bool:
    """Return whether the wage month is the member's 58th-birthday month or later."""
    turning_58_year = member.date_of_birth.year + 58
    turning_58_month = member.date_of_birth.month
    return (wage_month.year, wage_month.month) >= (
        turning_58_year,
        turning_58_month,
    )


def _validate_wages_at_joining(wages_at_joining: Decimal) -> None:
    """Ensure the BR-04 input is a valid, non-negative monetary amount."""
    if not isinstance(wages_at_joining, Decimal):
        raise TypeError("wages_at_joining must be a Decimal")
    if not wages_at_joining.is_finite():
        raise ValueError("wages_at_joining must be finite")
    if wages_at_joining < ZERO:
        raise ValueError("wages_at_joining cannot be negative")


def calculate_contribution(
    member: Member,
    establishment: Establishment,
    contribution: Contribution,
    *,
    wages_at_joining: Decimal,
) -> ContributionCalculationResult:
    """Calculate contribution amounts for one member and one wage month.

    ``employee_rate`` is returned as a percentage value, such as Decimal("12").
    ``wages_at_joining`` is a separate required input because the current
    Member and Contribution models do not store that historical wage.
    """
    _validate_wages_at_joining(wages_at_joining)

    actual_wage_options_enabled = (
        member.member_actual_wage_option
        and member.employer_actual_wage_option
    )
    if actual_wage_options_enabled:
        contributory_wages = contribution.epf_wages
        wage_note = "Both actual-wage options are enabled; actual EPF wages are used."
    else:
        contributory_wages = min(contribution.epf_wages, WAGE_CEILING)
        wage_note = (
            "Both actual-wage options are not enabled; EPF wages are limited "
            "to the Rs. 15,000 wage ceiling."
        )

    if (
        establishment.employee_count < 20
        or establishment.notified_sick_unit_status
    ):
        employee_rate = REDUCED_EMPLOYEE_RATE
    else:
        employee_rate = STANDARD_EMPLOYEE_RATE

    employee_epf = _round_to_rupee(
        contributory_wages * employee_rate / ONE_HUNDRED
    )
    employer_total = _round_to_rupee(
        contributory_wages * EMPLOYER_RATE / ONE_HUNDRED
    )

    eps_exclusion_applies = (
        member.joining_date > EPS_JOINING_RULE_START
        and wages_at_joining > WAGE_CEILING
    )
    warnings: list[str] = [wage_note]

    if eps_exclusion_applies:
        warnings.append(
            "BR-04 eligibility check: the member joined after 1 September "
            "2014 with wages above Rs. 15,000 at joining and is not eligible "
            "for EPS."
        )
        if member.eps_membership_status:
            warnings.append(
                "Stored EPS membership is True, which conflicts with the "
                "BR-04 eligibility check; EPS is not applied."
            )
    elif not member.eps_membership_status:
        warnings.append(
            "Stored EPS membership is False; no EPS contribution is allocated."
        )

    eps_applies = (
        member.eps_membership_status
        and not eps_exclusion_applies
        and not _is_in_eps_turning_58_month(member, contribution.wage_month)
    )
    if (
        member.eps_membership_status
        and not eps_exclusion_applies
        and _is_in_eps_turning_58_month(member, contribution.wage_month)
    ):
        warnings.append(
            "EPS diversion stops in the month the member turns 58."
        )

    if eps_applies:
        eps_wage_base = min(contribution.eps_wages, WAGE_CEILING)
        calculated_eps = _round_to_rupee(
            eps_wage_base * EPS_RATE / ONE_HUNDRED
        )
        eps_contribution = min(calculated_eps, employer_total)
        if eps_contribution < calculated_eps:
            warnings.append(
                "EPS was limited to the employer total because the calculated "
                "EPS amount exceeded it."
            )
    else:
        eps_contribution = ZERO

    employer_epf = employer_total - eps_contribution

    calculated_vpf = _round_to_rupee(
        contribution.epf_wages * contribution.vpf_percentage / ONE_HUNDRED
    )
    vpf_contribution = min(calculated_vpf, contribution.basic_plus_da)
    if vpf_contribution < calculated_vpf:
        warnings.append(
            "VPF was limited to Basic + DA so it does not exceed the permitted cap."
        )

    total_employee_contribution = employee_epf + vpf_contribution

    return ContributionCalculationResult(
        contributory_wages=contributory_wages,
        employee_rate=employee_rate,
        employee_epf=employee_epf,
        employer_total=employer_total,
        employer_epf=employer_epf,
        eps_contribution=eps_contribution,
        vpf_contribution=vpf_contribution,
        total_employee_contribution=total_employee_contribution,
        total_employer_contribution=employer_total,
        warnings=warnings,
    )

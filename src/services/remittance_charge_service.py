"""Calculate BR-08 late-remittance damages and Section 7Q interest."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, DecimalException

from src.models.remittance import Remittance
from src.models.remittance_charge_assessment import RemittanceChargeAssessment


ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")
SECTION_7Q_RATE = Decimal("12")
DAMAGES_RATE_UP_TO_TWO_MONTHS = Decimal("5")
DAMAGES_RATE_UP_TO_FOUR_MONTHS = Decimal("10")
DAMAGES_RATE_UP_TO_SIX_MONTHS = Decimal("15")
DAMAGES_RATE_AFTER_SIX_MONTHS = Decimal("25")


@dataclass(frozen=True)
class RemittanceChargeState:
    """Payment events and charge records replaced together on successful work."""

    remittances: dict[str, Remittance] = field(default_factory=dict)
    assessments: dict[str, RemittanceChargeAssessment] = field(
        default_factory=dict
    )


class InMemoryRemittanceChargeRepository:
    """Small store for idempotent remittance events and separate assessments."""

    def __init__(self) -> None:
        self.state = RemittanceChargeState()


class RemittanceChargeError(ValueError):
    """Base error for BR-08 assessment failures."""


class PartialRemittanceUnsupportedError(RemittanceChargeError):
    """Raised when a partial settlement lacks approved allocation data."""


class RemittanceEventConflictError(RemittanceChargeError):
    """Raised when an event ID is reused with different remittance data."""


class RemittanceAssessmentConflictError(RemittanceChargeError):
    """Raised when a deterministic assessment would differ from stored data."""


class RemittanceCalculationConfigurationError(RemittanceChargeError):
    """Raised when an unresolved calculation convention was not supplied."""


@dataclass(frozen=True)
class RemittanceChargeResult:
    """Assessment result and whether the same event was previously processed."""

    assessment: RemittanceChargeAssessment
    already_assessed: bool


class RemittanceChargeService:
    """Assess one full-settlement payment without changing member PF ledgers.

    The day-count denominator and Section 7Q delay interval remain open
    decisions. Callers must supply both explicitly; the service does not
    silently choose a statutory convention. Charge values are retained
    unrounded as Decimal values.
    """

    def __init__(
        self,
        repository: InMemoryRemittanceChargeRepository | None = None,
    ) -> None:
        self.repository = repository or InMemoryRemittanceChargeRepository()

    def assess_remittance(
        self,
        remittance: Remittance,
        amount_due: Decimal,
        *,
        day_count_basis: int,
        section_7q_delay_days: int | None,
    ) -> RemittanceChargeResult:
        """Calculate, stage, and store an assessment for a full payment event."""
        self._validate_inputs(remittance, amount_due, day_count_basis)
        existing_remittance = self.repository.state.remittances.get(
            remittance.remittance_event_id
        )
        if existing_remittance is not None and existing_remittance != remittance:
            raise RemittanceEventConflictError(
                f"remittance event ID {remittance.remittance_event_id!r} "
                "is already used for different data"
            )
        if remittance.amount_paid < amount_due:
            raise PartialRemittanceUnsupportedError(
                "partial remittance requires explicit allocation data and an "
                "approved allocation policy"
            )
        if remittance.amount_paid > amount_due:
            raise ValueError(
                "remittance amount_paid cannot exceed amount_due for a "
                "single-row full-settlement assessment"
            )

        due_date = statutory_due_date(remittance.wage_month)
        is_late = remittance.remittance_date > due_date
        delay_days = (
            (remittance.remittance_date - due_date).days if is_late else 0
        )
        if is_late:
            if section_7q_delay_days is None:
                raise RemittanceCalculationConfigurationError(
                    "section_7q_delay_days must be supplied while the Section "
                    "7Q delay convention is unresolved"
                )
            if type(section_7q_delay_days) is not int or section_7q_delay_days < 0:
                raise ValueError(
                    "section_7q_delay_days must be a nonnegative integer"
                )
            if section_7q_delay_days > delay_days:
                raise ValueError(
                    "section_7q_delay_days cannot exceed elapsed remittance delay"
                )
            damages_rate = applicable_damages_rate(
                due_date, remittance.remittance_date
            )
            assessed_principal = amount_due
            damages_amount = _simple_interest(
                assessed_principal,
                damages_rate,
                delay_days,
                day_count_basis,
            )
            section_7q_amount = _simple_interest(
                assessed_principal,
                SECTION_7Q_RATE,
                section_7q_delay_days,
                day_count_basis,
            )
        else:
            if section_7q_delay_days not in (None, 0):
                raise ValueError(
                    "on-time remittance cannot have Section 7Q delay days"
                )
            section_7q_delay_days = 0
            damages_rate = ZERO
            assessed_principal = ZERO
            damages_amount = ZERO
            section_7q_amount = ZERO

        assessment = RemittanceChargeAssessment(
            assessment_id=_assessment_id(remittance.remittance_event_id),
            source_record_id=remittance.source_record_id,
            remittance_event_id=remittance.remittance_event_id,
            uan=remittance.uan,
            wage_month=remittance.wage_month,
            statutory_due_date=due_date,
            remittance_date=remittance.remittance_date,
            original_amount_due=amount_due,
            amount_settled=remittance.amount_paid,
            outstanding_principal=amount_due - remittance.amount_paid,
            assessed_principal=assessed_principal,
            delay_days=delay_days,
            section_7q_delay_days=section_7q_delay_days,
            damages_rate=damages_rate,
            section_7q_rate=SECTION_7Q_RATE,
            day_count_basis=day_count_basis,
            damages_amount=damages_amount,
            section_7q_interest_amount=section_7q_amount,
            calculation_basis=(
                "Simple annual rate: principal * rate / 100 * days / "
                "caller-supplied day_count_basis. Calendar-month anniversaries "
                "select the damages band; the selected band applies over the "
                "full damages delay. Amounts are unrounded."
            ),
        )

        return self._record_idempotently(remittance, assessment)

    @staticmethod
    def _validate_inputs(
        remittance: Remittance,
        amount_due: Decimal,
        day_count_basis: int,
    ) -> None:
        if not isinstance(remittance, Remittance):
            raise TypeError("remittance must be a Remittance")
        _validate_money("amount_due", amount_due)
        if type(day_count_basis) is not int:
            raise TypeError("day_count_basis must be an integer")
        if day_count_basis <= 0:
            raise ValueError("day_count_basis must be greater than zero")

    def _record_idempotently(
        self,
        remittance: Remittance,
        assessment: RemittanceChargeAssessment,
    ) -> RemittanceChargeResult:
        state = self.repository.state
        existing_remittance = state.remittances.get(
            remittance.remittance_event_id
        )
        existing_assessment = state.assessments.get(assessment.assessment_id)
        if existing_remittance is not None and existing_remittance != remittance:
            raise RemittanceEventConflictError(
                f"remittance event ID {remittance.remittance_event_id!r} "
                "is already used for different data"
            )
        if existing_assessment is not None:
            if existing_assessment != assessment:
                raise RemittanceAssessmentConflictError(
                    f"assessment ID {assessment.assessment_id!r} conflicts "
                    "with the existing calculation"
                )
            if existing_remittance is None:
                raise RemittanceEventConflictError(
                    "existing assessment has no matching remittance event"
                )
            return RemittanceChargeResult(
                assessment=existing_assessment,
                already_assessed=True,
            )
        if existing_remittance is not None:
            raise RemittanceAssessmentConflictError(
                "remittance event exists without its corresponding assessment"
            )
        if any(
            existing.source_record_id == remittance.source_record_id
            for existing in state.remittances.values()
        ):
            raise PartialRemittanceUnsupportedError(
                "multiple remittance events for one source ECR row require "
                "an approved payment-allocation policy"
            )

        staged_remittances = dict(state.remittances)
        staged_assessments = dict(state.assessments)
        staged_remittances[remittance.remittance_event_id] = remittance
        staged_assessments[assessment.assessment_id] = assessment
        self.repository.state = RemittanceChargeState(
            remittances=staged_remittances,
            assessments=staged_assessments,
        )
        return RemittanceChargeResult(
            assessment=assessment,
            already_assessed=False,
        )


def statutory_due_date(wage_month: date) -> date:
    """Return the 15th of the calendar month following wage_month."""
    if type(wage_month) is not date:
        raise TypeError("wage_month must be a datetime.date")
    if wage_month.day != 1:
        raise ValueError("wage_month must be the first day of its month")
    if wage_month.month == 12:
        return date(wage_month.year + 1, 1, 15)
    return date(wage_month.year, wage_month.month + 1, 15)


def applicable_damages_rate(due_date: date, remittance_date: date) -> Decimal:
    """Choose a rate using calendar anniversaries and lower-band endpoints."""
    if remittance_date <= due_date:
        return ZERO
    if remittance_date <= _add_calendar_months(due_date, 2):
        return DAMAGES_RATE_UP_TO_TWO_MONTHS
    if remittance_date <= _add_calendar_months(due_date, 4):
        return DAMAGES_RATE_UP_TO_FOUR_MONTHS
    if remittance_date <= _add_calendar_months(due_date, 6):
        return DAMAGES_RATE_UP_TO_SIX_MONTHS
    return DAMAGES_RATE_AFTER_SIX_MONTHS


def _simple_interest(
    principal: Decimal,
    annual_rate: Decimal,
    delay_days: int,
    day_count_basis: int,
) -> Decimal:
    try:
        return (
            principal
            * annual_rate
            / ONE_HUNDRED
            * Decimal(delay_days)
            / Decimal(day_count_basis)
        )
    except DecimalException as error:
        raise RemittanceChargeError(
            "charge calculation exceeded Decimal arithmetic limits"
        ) from error


def _add_calendar_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, month_zero_based = divmod(month_index, 12)
    return date(year, month_zero_based + 1, value.day)


def _assessment_id(remittance_event_id: str) -> str:
    return (
        f"REMITTANCE-CHARGE:{len(remittance_event_id)}:"
        f"{remittance_event_id}"
    )


def _validate_money(field_name: str, amount: Decimal) -> None:
    if not isinstance(amount, Decimal):
        raise TypeError(f"{field_name} must be a Decimal")
    if not amount.is_finite():
        raise ValueError(f"{field_name} must be finite")
    if amount < ZERO:
        raise ValueError(f"{field_name} cannot be negative")

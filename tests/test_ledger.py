from dataclasses import FrozenInstanceError
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.models.ledger import (
    EPSMonthlyLedgerRecord,
    EmployeeEPFMonthlyLedgerRecord,
    EmployerEPFMonthlyLedgerRecord,
    MonthlyLedgerRecord,
)


def test_employee_ledger_record_accepts_valid_balances() -> None:
    record = EmployeeEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("1000"),
        employee_epf_credit=Decimal("120"),
        vpf_credit=Decimal("30"),
        withdrawal_debit=Decimal("50"),
        interest_credit=Decimal("10"),
        closing_balance=Decimal("1110"),
    )

    assert record.contribution_credit == Decimal("150")
    assert record.closing_balance == Decimal("1110")


def test_employer_epf_ledger_record_accepts_valid_balances() -> None:
    record = EmployerEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("1000"),
        employer_epf_credit=Decimal("80"),
        withdrawal_debit=Decimal("20"),
        interest_credit=Decimal("10"),
        closing_balance=Decimal("1070"),
    )

    assert record.contribution_credit == Decimal("80")
    assert record.closing_balance == Decimal("1070")


def test_eps_ledger_record_accepts_valid_balances() -> None:
    record = EPSMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("1000"),
        eps_credit=Decimal("70"),
        withdrawal_debit=Decimal("0"),
        interest_credit=Decimal("10"),
        closing_balance=Decimal("1080"),
    )

    assert record.contribution_credit == Decimal("70")
    assert record.closing_balance == Decimal("1080")


def test_employee_epf_and_vpf_credits_are_counted_once() -> None:
    record = EmployeeEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("100"),
        employee_epf_credit=Decimal("40"),
        vpf_credit=Decimal("10"),
        withdrawal_debit=Decimal("0"),
        interest_credit=Decimal("0"),
        closing_balance=Decimal("150"),
    )

    assert record.contribution_credit == Decimal("50")
    assert record.closing_balance == record.opening_balance + record.contribution_credit


@pytest.mark.parametrize(
    ("record_type", "credits"),
    [
        (
            EmployeeEPFMonthlyLedgerRecord,
            {"employee_epf_credit": Decimal("10"), "vpf_credit": Decimal("5")},
        ),
        (EmployerEPFMonthlyLedgerRecord, {"employer_epf_credit": Decimal("10")}),
        (EPSMonthlyLedgerRecord, {"eps_credit": Decimal("10")}),
    ],
)
def test_snapshot_rejects_inconsistent_closing_balance(
    record_type: type,
    credits: dict[str, Decimal],
) -> None:
    with pytest.raises(ValueError, match="closing_balance must equal"):
        record_type(
            uan="001234567890",
            posting_month=date(2025, 2, 1),
            opening_balance=Decimal("100"),
            **credits,
            withdrawal_debit=(
                Decimal("0")
                if record_type is EPSMonthlyLedgerRecord
                else Decimal("5")
            ),
            interest_credit=Decimal("2"),
            closing_balance=Decimal("100"),
        )


def test_snapshot_rejects_blank_uan() -> None:
    with pytest.raises(ValueError, match="uan cannot be empty"):
        EPSMonthlyLedgerRecord(
            uan=" ",
            posting_month=date(2025, 2, 1),
            opening_balance=Decimal("0"),
            eps_credit=Decimal("0"),
            withdrawal_debit=Decimal("0"),
            interest_credit=Decimal("0"),
            closing_balance=Decimal("0"),
        )


def test_snapshot_requires_first_day_posting_month() -> None:
    with pytest.raises(ValueError, match="posting_month must be the first day"):
        EPSMonthlyLedgerRecord(
            uan="001234567890",
            posting_month=date(2025, 2, 2),
            opening_balance=Decimal("0"),
            eps_credit=Decimal("0"),
            withdrawal_debit=Decimal("0"),
            interest_credit=Decimal("0"),
            closing_balance=Decimal("0"),
        )


def test_snapshot_rejects_datetime_posting_month() -> None:
    with pytest.raises(TypeError, match="posting_month must be a datetime.date"):
        EPSMonthlyLedgerRecord(
            uan="001234567890",
            posting_month=datetime(2025, 2, 1),
            opening_balance=Decimal("0"),
            eps_credit=Decimal("0"),
            withdrawal_debit=Decimal("0"),
            interest_credit=Decimal("0"),
            closing_balance=Decimal("0"),
        )


@pytest.mark.parametrize(
    ("field", "value", "error", "message"),
    [
        ("withdrawal_debit", Decimal("-1"), ValueError, "withdrawal_debit cannot be negative"),
        ("employee_epf_credit", 1, TypeError, "employee_epf_credit must be a Decimal"),
        ("employee_epf_credit", 1.0, TypeError, "employee_epf_credit must be a Decimal"),
        ("vpf_credit", Decimal("NaN"), ValueError, "vpf_credit must be finite"),
        ("withdrawal_debit", Decimal("Infinity"), ValueError, "withdrawal_debit must be finite"),
        ("interest_credit", Decimal("-1"), ValueError, "interest_credit cannot be negative"),
    ],
)
def test_employee_snapshot_rejects_invalid_money(
    field: str, value: Decimal | int, error: type[Exception], message: str
) -> None:
    values = {
        "uan": "001234567890",
        "posting_month": date(2025, 2, 1),
        "opening_balance": Decimal("0"),
        "employee_epf_credit": Decimal("0"),
        "vpf_credit": Decimal("0"),
        "withdrawal_debit": Decimal("0"),
        "interest_credit": Decimal("0"),
        "closing_balance": Decimal("0"),
    }
    values[field] = value

    with pytest.raises(error, match=message):
        EmployeeEPFMonthlyLedgerRecord(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("record_type", "credit_field"),
    [
        (EmployeeEPFMonthlyLedgerRecord, "employee_epf_credit"),
        (EmployerEPFMonthlyLedgerRecord, "employer_epf_credit"),
        (EPSMonthlyLedgerRecord, "eps_credit"),
    ],
)
def test_each_snapshot_type_rejects_float_credit(
    record_type: type,
    credit_field: str,
) -> None:
    values = {
        "uan": "001234567890",
        "posting_month": date(2025, 2, 1),
        "opening_balance": Decimal("0"),
        "withdrawal_debit": Decimal("0"),
        "interest_credit": Decimal("0"),
        "closing_balance": Decimal("0"),
        credit_field: 1.0,
    }
    if record_type is EmployeeEPFMonthlyLedgerRecord:
        values["vpf_credit"] = Decimal("0")

    with pytest.raises(TypeError, match=f"{credit_field} must be a Decimal"):
        record_type(**values)  # type: ignore[arg-type]


@pytest.mark.parametrize("withdrawal_debit", [Decimal("1"), Decimal("-1")])
def test_eps_snapshot_rejects_nonzero_withdrawal(
    withdrawal_debit: Decimal,
) -> None:
    expected_error = ValueError
    expected_message = (
        "EPS withdrawal_debit must be zero"
        if withdrawal_debit > Decimal("0")
        else "withdrawal_debit cannot be negative"
    )
    with pytest.raises(expected_error, match=expected_message):
        EPSMonthlyLedgerRecord(
            uan="001234567890",
            posting_month=date(2025, 2, 1),
            opening_balance=Decimal("0"),
            eps_credit=Decimal("0"),
            withdrawal_debit=withdrawal_debit,
            interest_credit=Decimal("0"),
            closing_balance=Decimal("0"),
        )


def test_snapshot_allows_negative_closing_balance_when_arithmetic_matches() -> None:
    record = EmployerEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("10"),
        employer_epf_credit=Decimal("0"),
        withdrawal_debit=Decimal("15"),
        interest_credit=Decimal("0"),
        closing_balance=Decimal("-5"),
    )

    assert record.closing_balance == Decimal("-5")


def test_negative_closing_balance_can_roll_forward_as_opening_balance() -> None:
    prior_month = EmployerEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 1, 1),
        opening_balance=Decimal("10"),
        employer_epf_credit=Decimal("0"),
        withdrawal_debit=Decimal("15"),
        interest_credit=Decimal("0"),
        closing_balance=Decimal("-5"),
    )
    next_month = EmployerEPFMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=prior_month.closing_balance,
        employer_epf_credit=Decimal("10"),
        withdrawal_debit=Decimal("0"),
        interest_credit=Decimal("0"),
        closing_balance=Decimal("5"),
    )

    assert next_month.opening_balance == prior_month.closing_balance
    assert next_month.closing_balance == Decimal("5")


@pytest.mark.parametrize(
    ("record", "field", "new_value"),
    [
        (
            EmployeeEPFMonthlyLedgerRecord(
                uan="001234567890",
                posting_month=date(2025, 2, 1),
                opening_balance=Decimal("0"),
                employee_epf_credit=Decimal("10"),
                vpf_credit=Decimal("5"),
                withdrawal_debit=Decimal("0"),
                interest_credit=Decimal("0"),
                closing_balance=Decimal("15"),
            ),
            "closing_balance",
            Decimal("999"),
        ),
        (
            EmployerEPFMonthlyLedgerRecord(
                uan="001234567890",
                posting_month=date(2025, 2, 1),
                opening_balance=Decimal("0"),
                employer_epf_credit=Decimal("10"),
                withdrawal_debit=Decimal("0"),
                interest_credit=Decimal("0"),
                closing_balance=Decimal("10"),
            ),
            "employer_epf_credit",
            Decimal("999"),
        ),
        (
            EPSMonthlyLedgerRecord(
                uan="001234567890",
                posting_month=date(2025, 2, 1),
                opening_balance=Decimal("0"),
                eps_credit=Decimal("10"),
                withdrawal_debit=Decimal("0"),
                interest_credit=Decimal("0"),
                closing_balance=Decimal("10"),
            ),
            "eps_credit",
            Decimal("999"),
        ),
    ],
)
def test_snapshot_fields_cannot_be_modified_after_creation(
    record: MonthlyLedgerRecord, field: str, new_value: Decimal
) -> None:
    with pytest.raises(FrozenInstanceError):
        setattr(record, field, new_value)


def test_eps_withdrawal_debit_cannot_be_changed_after_creation() -> None:
    record = EPSMonthlyLedgerRecord(
        uan="001234567890",
        posting_month=date(2025, 2, 1),
        opening_balance=Decimal("0"),
        eps_credit=Decimal("10"),
        withdrawal_debit=Decimal("0"),
        interest_credit=Decimal("0"),
        closing_balance=Decimal("10"),
    )

    with pytest.raises(FrozenInstanceError):
        record.withdrawal_debit = Decimal("1")  # type: ignore[misc]


def test_monthly_ledger_base_cannot_be_instantiated_directly() -> None:
    with pytest.raises(TypeError, match="abstract"):
        MonthlyLedgerRecord(
            uan="001234567890",
            posting_month=date(2025, 2, 1),
            opening_balance=Decimal("0"),
            withdrawal_debit=Decimal("0"),
            interest_credit=Decimal("0"),
            closing_balance=Decimal("0"),
        )

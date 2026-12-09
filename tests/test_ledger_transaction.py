from datetime import date, datetime
from decimal import Decimal

import pytest

from src.models.ledger_transaction import (
    LedgerTransaction,
    LedgerType,
    TransactionType,
)


def make_transaction(
    *,
    transaction_id: str = "TX-001",
    uan: str = "001234567890",
    ledger_type: LedgerType = LedgerType.EMPLOYEE_EPF,
    transaction_type: TransactionType = TransactionType.EMPLOYEE_EPF_CREDIT,
    posting_date: date = date(2025, 2, 15),
    posting_month: date = date(2025, 2, 1),
    amount: Decimal = Decimal("1800"),
    source_wage_month: date | None = date(2025, 1, 1),
) -> LedgerTransaction:
    return LedgerTransaction(
        transaction_id=transaction_id,
        uan=uan,
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=posting_date,
        posting_month=posting_month,
        amount=amount,
        source_wage_month=source_wage_month,
    )


def test_transaction_accepts_valid_contribution() -> None:
    transaction = make_transaction()

    assert transaction.ledger_type is LedgerType.EMPLOYEE_EPF
    assert transaction.transaction_type is TransactionType.EMPLOYEE_EPF_CREDIT
    assert transaction.posting_month == date(2025, 2, 1)
    assert transaction.source_wage_month == date(2025, 1, 1)


def test_transaction_accepts_zero_amount() -> None:
    transaction = make_transaction(amount=Decimal("0"))

    assert transaction.amount == Decimal("0")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("transaction_id", "", "transaction_id cannot be empty"),
        ("transaction_id", "  ", "transaction_id cannot be empty"),
        ("uan", "", "uan cannot be empty"),
        ("uan", "  ", "uan cannot be empty"),
    ],
)
def test_transaction_rejects_blank_identifiers(
    field: str, value: str, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        make_transaction(**{field: value})


def test_transaction_rejects_non_date_posting_date() -> None:
    with pytest.raises(TypeError, match="posting_date must be a datetime.date"):
        make_transaction(posting_date="2025-02-15")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("posting_date", datetime(2025, 2, 15)),
        ("posting_month", datetime(2025, 2, 1)),
        ("source_wage_month", datetime(2025, 1, 1)),
    ],
)
def test_transaction_rejects_datetime_for_date_fields(
    field: str, value: datetime
) -> None:
    with pytest.raises(TypeError, match="must be a datetime.date"):
        make_transaction(**{field: value})


def test_transaction_rejects_non_date_source_wage_month() -> None:
    with pytest.raises(TypeError, match="source_wage_month must be a datetime.date"):
        make_transaction(source_wage_month="2025-01-01")  # type: ignore[arg-type]


def test_transaction_rejects_posting_month_that_is_not_first_day() -> None:
    with pytest.raises(ValueError, match="posting_month must be the first day"):
        make_transaction(posting_month=date(2025, 2, 2))


def test_transaction_rejects_posting_month_not_containing_posting_date() -> None:
    with pytest.raises(ValueError, match="posting_month must contain posting_date"):
        make_transaction(posting_month=date(2025, 1, 1))


def test_january_contribution_is_posted_in_february() -> None:
    transaction = make_transaction(
        source_wage_month=date(2025, 1, 1),
        posting_month=date(2025, 2, 1),
        posting_date=date(2025, 2, 15),
    )

    assert transaction.source_wage_month == date(2025, 1, 1)
    assert transaction.posting_month == date(2025, 2, 1)


def test_december_contribution_is_posted_in_january_next_year() -> None:
    transaction = make_transaction(
        source_wage_month=date(2024, 12, 1),
        posting_month=date(2025, 1, 1),
        posting_date=date(2025, 1, 15),
    )

    assert transaction.posting_month == date(2025, 1, 1)


@pytest.mark.parametrize(
    "posting_month",
    [date(2025, 1, 1), date(2025, 3, 1)],
)
def test_contribution_rejects_same_month_or_two_month_later_posting(
    posting_month: date,
) -> None:
    with pytest.raises(
        ValueError, match="contribution posting_month must be the month after"
    ):
        make_transaction(
            source_wage_month=date(2025, 1, 1),
            posting_month=posting_month,
            posting_date=posting_month,
        )


def test_contribution_rejects_source_wage_month_not_first_day() -> None:
    with pytest.raises(ValueError, match="source_wage_month must be the first day"):
        make_transaction(source_wage_month=date(2025, 1, 2))


@pytest.mark.parametrize(
    ("posting_date", "posting_month"),
    [
        (date(2025, 3, 31), date(2025, 3, 1)),
        (date(2026, 3, 31), date(2026, 3, 1)),
    ],
)
def test_interest_credit_is_accepted_on_march_31(
    posting_date: date, posting_month: date
) -> None:
    transaction = make_transaction(
        ledger_type=LedgerType.EPS,
        transaction_type=TransactionType.INTEREST_CREDIT,
        posting_date=posting_date,
        posting_month=posting_month,
        source_wage_month=None,
    )

    assert transaction.posting_date == posting_date
    assert transaction.posting_month == posting_month


@pytest.mark.parametrize(
    ("posting_date", "posting_month"),
    [
        (date(2025, 3, 30), date(2025, 3, 1)),
        (date(2025, 4, 1), date(2025, 4, 1)),
    ],
)
def test_interest_credit_rejects_dates_other_than_march_31(
    posting_date: date, posting_month: date
) -> None:
    with pytest.raises(ValueError, match="interest transactions must be posted"):
        make_transaction(
            ledger_type=LedgerType.EPS,
            transaction_type=TransactionType.INTEREST_CREDIT,
            posting_date=posting_date,
            posting_month=posting_month,
            source_wage_month=None,
        )


@pytest.mark.parametrize(
    ("amount", "error", "message"),
    [
        (Decimal("-1"), ValueError, "amount cannot be negative"),
        (1500, TypeError, "amount must be a Decimal"),
        (1500.0, TypeError, "amount must be a Decimal"),
        (Decimal("NaN"), ValueError, "amount must be finite"),
        (Decimal("Infinity"), ValueError, "amount must be finite"),
    ],
)
def test_transaction_rejects_invalid_amount(
    amount: Decimal | int, error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        make_transaction(amount=amount)  # type: ignore[arg-type]


def test_transaction_rejects_non_enum_ledger_type() -> None:
    with pytest.raises(TypeError, match="ledger_type must be a LedgerType"):
        make_transaction(ledger_type="EMPLOYEE_EPF")  # type: ignore[arg-type]


def test_transaction_rejects_invalid_ledger_transaction_combination() -> None:
    with pytest.raises(ValueError, match="EPS_CREDIT is not valid for EMPLOYEE_EPF"):
        make_transaction(transaction_type=TransactionType.EPS_CREDIT)


def test_eps_rejects_withdrawal_transaction() -> None:
    with pytest.raises(ValueError, match="WITHDRAWAL_DEBIT is not valid for EPS"):
        make_transaction(
            ledger_type=LedgerType.EPS,
            transaction_type=TransactionType.WITHDRAWAL_DEBIT,
            source_wage_month=None,
        )


def test_contribution_transaction_requires_source_wage_month() -> None:
    with pytest.raises(ValueError, match="require source_wage_month"):
        make_transaction(source_wage_month=None)


@pytest.mark.parametrize(
    ("ledger_type", "transaction_type"),
    [
        (LedgerType.EMPLOYEE_EPF, TransactionType.WITHDRAWAL_DEBIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.WITHDRAWAL_DEBIT),
        (LedgerType.EMPLOYEE_EPF, TransactionType.INTEREST_CREDIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.INTEREST_CREDIT),
        (LedgerType.EPS, TransactionType.INTEREST_CREDIT),
    ],
)
def test_withdrawal_and_interest_do_not_require_source_wage_month(
    ledger_type: LedgerType, transaction_type: TransactionType
) -> None:
    is_interest = transaction_type is TransactionType.INTEREST_CREDIT
    transaction = make_transaction(
        ledger_type=ledger_type,
        transaction_type=transaction_type,
        posting_date=date(2025, 3, 31) if is_interest else date(2025, 2, 15),
        posting_month=date(2025, 3, 1) if is_interest else date(2025, 2, 1),
        source_wage_month=None,
    )

    assert transaction.source_wage_month is None


def test_interest_transaction_can_omit_source_wage_month() -> None:
    transaction = LedgerTransaction(
        transaction_id="INT-001",
        uan="001234567890",
        ledger_type=LedgerType.EPS,
        transaction_type=TransactionType.INTEREST_CREDIT,
        posting_date=date(2025, 3, 31),
        posting_month=date(2025, 3, 1),
        amount=Decimal("100"),
    )

    assert transaction.source_wage_month is None


@pytest.mark.parametrize(
    ("ledger_type", "transaction_type"),
    [
        (LedgerType.EMPLOYEE_EPF, TransactionType.EMPLOYER_EPF_CREDIT),
        (LedgerType.EMPLOYEE_EPF, TransactionType.EPS_CREDIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.EMPLOYEE_EPF_CREDIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.VPF_CREDIT),
        (LedgerType.EMPLOYER_EPF, TransactionType.EPS_CREDIT),
        (LedgerType.EPS, TransactionType.EMPLOYEE_EPF_CREDIT),
        (LedgerType.EPS, TransactionType.VPF_CREDIT),
        (LedgerType.EPS, TransactionType.EMPLOYER_EPF_CREDIT),
        (LedgerType.EPS, TransactionType.WITHDRAWAL_DEBIT),
    ],
)
def test_transaction_rejects_each_unsupported_ledger_type_pair(
    ledger_type: LedgerType, transaction_type: TransactionType
) -> None:
    with pytest.raises(ValueError, match="is not valid for"):
        make_transaction(
            ledger_type=ledger_type,
            transaction_type=transaction_type,
            source_wage_month=(
                date(2025, 1, 1)
                if transaction_type
                in {
                    TransactionType.EMPLOYEE_EPF_CREDIT,
                    TransactionType.VPF_CREDIT,
                    TransactionType.EMPLOYER_EPF_CREDIT,
                    TransactionType.EPS_CREDIT,
                }
                else None
            ),
            posting_date=(
                date(2025, 3, 31)
                if transaction_type is TransactionType.INTEREST_CREDIT
                else date(2025, 2, 15)
            ),
            posting_month=(
                date(2025, 3, 1)
                if transaction_type is TransactionType.INTEREST_CREDIT
                else date(2025, 2, 1)
            ),
        )

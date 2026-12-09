import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from src.models.ledger_transaction import LedgerType, TransactionType
from src.models.withdrawal_assessment import WithdrawalAssessmentOutcome
from src.services.command_processor import COMMAND_FIELDS, CommandProcessor
from src.utils.input_schemas import ECR_HEADERS


MEMBER_HEADERS = (
    "uan",
    "name",
    "date_of_birth",
    "joining_date",
    "eps_membership_status",
    "higher_pension_option",
    "member_actual_wage_option",
    "employer_actual_wage_option",
    "establishment_id",
)
ESTABLISHMENT_HEADERS = (
    "establishment_id",
    "establishment_name",
    "employee_count",
    "notified_sick_unit_status",
)
CLAIM_HEADERS = (
    "claim_id",
    "uan",
    "category",
    "claim_date",
    "effective_withdrawal_date",
    "requested_amount",
    "status",
)
UAN = "UAN-SYNTHETIC"
ESTABLISHMENT_ID = "EST-SYNTHETIC"


def _write_csv(
    path: Path,
    headers: tuple[str, ...],
    rows: list[dict[str, str]],
) -> None:
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _command(command: str, **arguments: str) -> dict[str, str]:
    row = {field: "" for field in COMMAND_FIELDS}
    row.update(command=command, **arguments)
    return row


def _project(root: Path) -> None:
    (root / "data").mkdir()
    (root / "outputs" / "passbooks").mkdir(parents=True)
    (root / "outputs" / "remittance").mkdir(parents=True)
    _write_csv(
        root / "data" / "establishments.csv",
        ESTABLISHMENT_HEADERS,
        [
            {
                "establishment_id": ESTABLISHMENT_ID,
                "establishment_name": "Synthetic Demonstration Unit",
                "employee_count": "25",
                "notified_sick_unit_status": "false",
            }
        ],
    )
    _write_csv(
        root / "data" / "members.csv",
        MEMBER_HEADERS,
        [
            {
                "uan": UAN,
                "name": "Synthetic Member",
                "date_of_birth": "1970-01-01",
                "joining_date": "2000-01-01",
                "eps_membership_status": "true",
                "higher_pension_option": "false",
                "member_actual_wage_option": "false",
                "employer_actual_wage_option": "false",
                "establishment_id": ESTABLISHMENT_ID,
            }
        ],
    )
    _write_csv(
        root / "data" / "ecr.csv",
        ECR_HEADERS + ("source_record_id",),
        [
            {
                "uan": UAN,
                "wage_month": "2024-03-01",
                "epf_wages": "15000",
                "eps_wages": "15000",
                "basic_plus_da": "15000",
                "vpf_percentage": "5",
                "remittance_date": "2024-04-20",
                "source_record_id": "SYN-ECR-MAR-2024",
            },
            {
                "uan": UAN,
                "wage_month": "2025-02-01",
                "epf_wages": "15000",
                "eps_wages": "15000",
                "basic_plus_da": "15000",
                "vpf_percentage": "5",
                "remittance_date": "2025-03-20",
                "source_record_id": "SYN-ECR-FEB-2025",
            },
        ],
    )
    _write_csv(
        root / "data" / "claims.csv",
        CLAIM_HEADERS,
        [
            {
                "claim_id": "SYN-CLAIM-1",
                "uan": UAN,
                "category": "PRE_RETIREMENT",
                "claim_date": "2025-04-15",
                "effective_withdrawal_date": "2025-04-20",
                "requested_amount": "5800",
                "status": "PENDING",
            }
        ],
    )


def _full_command_rows() -> list[dict[str, str]]:
    initial_balances = ";".join(
        f"{UAN}:{ledger.value}=0" for ledger in LedgerType
    )
    return [
        _command("register"),
        _command("process_ecr", wages_at_joining=f"{UAN}=0"),
        _command("process_ecr", wages_at_joining=f"{UAN}=0"),
        _command(
            "annual_interest",
            uans=UAN,
            financial_year_start="2024",
            annual_interest_rate="12",
            initial_balances=initial_balances,
        ),
        _command(
            "annual_interest",
            uans=UAN,
            financial_year_start="2024",
            annual_interest_rate="12",
            initial_balances=initial_balances,
        ),
        _command(
            "taxable_interest",
            uans=UAN,
            financial_year_start="2024",
        ),
        _command(
            "taxable_interest",
            uans=UAN,
            financial_year_start="2024",
        ),
        _command(
            "remittance_charge",
            remittance_event_id="SYN-PAYMENT-1",
            source_record_id="SYN-ECR-FEB-2025",
            uan=UAN,
            wage_month="2025-02-01",
            remittance_date="2025-03-20",
            amount_paid="4350",
            amount_due="4350",
            day_count_basis="365",
            section_7q_delay_days="5",
        ),
        _command(
            "remittance_charge",
            remittance_event_id="SYN-PAYMENT-1",
            source_record_id="SYN-ECR-FEB-2025",
            uan=UAN,
            wage_month="2025-02-01",
            remittance_date="2025-03-20",
            amount_paid="4350",
            amount_due="4350",
            day_count_basis="365",
            section_7q_delay_days="5",
        ),
        _command(
            "withdrawal",
            claim_id="SYN-CLAIM-1",
            claim_history_complete="true",
        ),
        _command(
            "withdrawal",
            claim_id="SYN-CLAIM-1",
            claim_history_complete="true",
        ),
        _command("passbook", uan=UAN),
        _command(
            "establishment_summary",
            establishment_id=ESTABLISHMENT_ID,
            period_start="2024-03-01",
            period_end="2025-02-01",
        ),
    ]


def test_end_to_end_command_workflow_uses_shared_state_and_retries(
    tmp_path: Path,
    capsys,
) -> None:
    _project(tmp_path)
    _write_csv(
        tmp_path / "data" / "commands.csv",
        COMMAND_FIELDS,
        _full_command_rows(),
    )
    processor = CommandProcessor(tmp_path)

    assert processor.run_file() == 0

    state = processor.state.ledger.state
    transactions = tuple(state.transactions.values())
    contributions = tuple(
        transaction
        for transaction in transactions
        if transaction.transaction_type
        in {
            TransactionType.EMPLOYEE_EPF_CREDIT,
            TransactionType.VPF_CREDIT,
            TransactionType.EMPLOYER_EPF_CREDIT,
            TransactionType.EPS_CREDIT,
        }
    )
    assert len(contributions) == 8
    assert {
        (transaction.transaction_type, transaction.amount)
        for transaction in contributions
    } == {
        (TransactionType.EMPLOYEE_EPF_CREDIT, Decimal("1800")),
        (TransactionType.VPF_CREDIT, Decimal("750")),
        (TransactionType.EMPLOYER_EPF_CREDIT, Decimal("550")),
        (TransactionType.EPS_CREDIT, Decimal("1250")),
    }
    assert all(
        sum(
            transaction.transaction_type is transaction_type
            for transaction in contributions
        )
        == 2
        for transaction_type in (
            TransactionType.EMPLOYEE_EPF_CREDIT,
            TransactionType.VPF_CREDIT,
            TransactionType.EMPLOYER_EPF_CREDIT,
            TransactionType.EPS_CREDIT,
        )
    )

    annual_result = processor.state.annual_interest_results[(UAN, 2024)]
    assert annual_result.already_posted
    interest_by_ledger = {
        result.ledger_type: (result.balance_sum, result.interest_amount)
        for result in annual_result.ledger_results
    }
    assert interest_by_ledger == {
        LedgerType.EMPLOYEE_EPF: (Decimal("28050"), Decimal("281")),
        LedgerType.EMPLOYER_EPF: (Decimal("6050"), Decimal("61")),
        LedgerType.EPS: (Decimal("13750"), Decimal("138")),
    }
    march_posted_contributions = tuple(
        transaction
        for transaction in contributions
        if transaction.posting_month == date(2025, 3, 1)
    )
    assert len(march_posted_contributions) == 4
    assert all(
        result.balance_sum
        == sum(
            (
                transaction.amount
                for transaction in contributions
                if transaction.posting_month < date(2025, 3, 1)
                and transaction.ledger_type is result.ledger_type
            ),
            Decimal("0"),
        )
        * 11
        for result in annual_result.ledger_results
    )
    interest_credits = tuple(
        transaction
        for transaction in transactions
        if transaction.transaction_type is TransactionType.INTEREST_CREDIT
    )
    assert len(interest_credits) == 3
    assert all(
        transaction.posting_date == date(2025, 3, 31)
        for transaction in interest_credits
    )

    tax_record = processor.state.taxable_interest.state.records[(UAN, 2024)]
    assert tax_record.applicable
    assert tax_record.threshold == Decimal("250000")
    assert len(processor.state.taxable_interest.state.records) == 1

    assert len(processor.state.remittance_charges.state.assessments) == 1
    assessment = next(
        iter(processor.state.remittance_charges.state.assessments.values())
    )
    assert assessment.damages_amount > Decimal("0")
    assert assessment.section_7q_interest_amount > Decimal("0")
    assert len(processor.state.ledger.state.transactions) == 13
    assert all(
        transaction.transaction_type
        is not TransactionType.WITHDRAWAL_DEBIT
        or transaction.ledger_type is not LedgerType.EPS
        for transaction in transactions
    )

    claim_assessment = state.withdrawal_assessments["SYN-CLAIM-1"]
    assert claim_assessment.outcome is WithdrawalAssessmentOutcome.APPROVED
    assert claim_assessment.employee_debit == Decimal("5381")
    assert claim_assessment.employer_debit == Decimal("419")
    withdrawal_debits = tuple(
        transaction
        for transaction in transactions
        if transaction.transaction_type is TransactionType.WITHDRAWAL_DEBIT
    )
    assert len(withdrawal_debits) == 2
    assert {
        transaction.ledger_type: transaction.amount
        for transaction in withdrawal_debits
    } == {
        LedgerType.EMPLOYEE_EPF: Decimal("5381"),
        LedgerType.EMPLOYER_EPF: Decimal("419"),
    }

    passbook_path = tmp_path / "outputs" / "passbooks" / f"{UAN}.csv"
    summary_path = (
        tmp_path
        / "outputs"
        / "remittance"
        / f"{ESTABLISHMENT_ID}_summary.csv"
    )
    assert passbook_path.is_file()
    assert summary_path.is_file()
    with passbook_path.open(encoding="utf-8", newline="") as source:
        passbook_rows = list(csv.DictReader(source))
    assert any(row["transaction_type"] == "WITHDRAWAL_DEBIT" for row in passbook_rows)
    assert any(row["transaction_type"] == "INTEREST_CREDIT" for row in passbook_rows)
    assert any(row["transaction_type"] == "VPF_CREDIT" for row in passbook_rows)
    assert any(
        row["record_type"] == "TAXABLE_INTEREST" for row in passbook_rows
    )

    with summary_path.open(encoding="utf-8", newline="") as source:
        summary_rows = list(csv.DictReader(source))
    period_total = next(
        row for row in summary_rows if row["record_type"] == "PERIOD_TOTAL"
    )
    assert period_total["employee_epf_total"] == "3600"
    assert period_total["vpf_total"] == "1500"
    assert period_total["employer_epf_total"] == "1100"
    assert period_total["eps_total"] == "2500"
    assessment_rows = [
        row for row in summary_rows if row["record_type"] == "REMITTANCE_ASSESSMENT"
    ]
    assert len(assessment_rows) == 1
    assert assessment_rows[0]["damages_amount"] == str(
        assessment.damages_amount
    )
    assert not any(
        row["record_type"] == "REMITTANCE_ASSESSMENT"
        and row["amount"] == "4350"
        for row in summary_rows
    )

    output = capsys.readouterr().out
    assert "registered 1 establishment(s) and 1 member(s)" in output
    assert output.count("processed 2 ECR record(s)") == 2
    assert output.count("recorded annual interest for 1 member(s)") == 2
    assert output.count("recorded taxable-interest information for 1 member(s)") == 2
    assert output.count("assessed remittance event SYN-PAYMENT-1") == 2
    assert output.count("withdrawal claim SYN-CLAIM-1") == 2
    assert "wrote passbook" in output
    assert "wrote establishment summary" in output


def test_failed_ecr_command_does_not_partially_post_batch(
    tmp_path: Path,
    capsys,
) -> None:
    _project(tmp_path)
    with (tmp_path / "data" / "ecr.csv").open(
        encoding="utf-8", newline=""
    ) as source:
        rows = list(csv.DictReader(source))
    rows[1]["uan"] = "UNKNOWN-UAN"
    _write_csv(tmp_path / "data" / "ecr.csv", ECR_HEADERS + ("source_record_id",), rows)
    _write_csv(
        tmp_path / "data" / "commands.csv",
        COMMAND_FIELDS,
        [
            _command("register"),
            _command("process_ecr", wages_at_joining=f"{UAN}=0"),
        ],
    )
    processor = CommandProcessor(tmp_path)

    assert processor.run_file() == 2

    assert processor.state.registration.get_member(UAN) is not None
    assert processor.state.ledger.state.transactions == {}
    assert processor.state.ledger.state.source_records == {}
    assert "unknown member UAN 'UNKNOWN-UAN'" in capsys.readouterr().out


def test_failed_annual_interest_command_preserves_contribution_state(
    tmp_path: Path,
    capsys,
) -> None:
    _project(tmp_path)
    _write_csv(
        tmp_path / "data" / "commands.csv",
        COMMAND_FIELDS,
        [
            _command("register"),
            _command("process_ecr", wages_at_joining=f"{UAN}=0"),
            _command(
                "annual_interest",
                uans=UAN,
                financial_year_start="2024",
                annual_interest_rate="12",
            ),
        ],
    )
    processor = CommandProcessor(tmp_path)

    assert processor.run_file() == 2

    assert len(processor.state.ledger.state.transactions) == 8
    assert not processor.state.annual_interest_results
    assert "no known opening balance" in capsys.readouterr().out

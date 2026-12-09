# AI-015-PS-143
# AI-015-PS-143 – EPF Contribution and Interest Ledger Engine

College capstone for **Problem Statement PS-143**, Team **AI-015**. The
application is a Python command-line tool that reads provisional CSV inputs,
validates EPF contribution and member records, processes ledger workflows,
and writes project-defined CSV reports. It has no graphical user interface.

## Team

| Member | Student ID |
|---|---:|
| SANKEETH V E | 2463050 |
| SHALINI T | 2463052 |

### TEAM-CONFIRMED PLANNED OWNERSHIP

The workspace has no Git metadata or attributable commit history, so actual
individual contributions and historical ownership could not be verified.
This allocation describes agreed responsibilities and does not independently
verify past contributions.

| Member | Planned areas |
|---|---|
| SANKEETH V E — 2463050 | Domain models, registration/contribution/ECR/ledger services, BR-06/BR-07 workflows |
| SHALINI T — 2463052 | CSV/command integration, BR-08/withdrawal workflows, reports |
| Both members | Integration testing, documentation, review and final verification |

## Technology

- Python 3.10 or newer (the current development environment may be newer).
- Standard-library CSV, `Decimal`, and `dataclasses`.
- pytest for automated tests.
- CSV input/output; no GUI.

## Setup and execution

From the project root in PowerShell:

```powershell
# Run this only if the project venv does not already exist:
python -m venv venv
& '.\venv\Scripts\python.exe' -m pip install -r requirements.txt
& '.\venv\Scripts\python.exe' -m src.main --help
& '.\venv\Scripts\python.exe' -m src.main
```

Run the complete test suite with one command:

```powershell
& '.\venv\Scripts\python.exe' -m pytest
```

The CLI reads `data\commands.csv` by default. `--commands <filename.csv>`
selects a different command file relative to `data\`. Commands execute
sequentially in one process. Exit status is `0` on success and `2` on input
or command failure.

## Supported provisional commands

The command format and names below are project-defined and **not official**;
the instructor's command specification and sample files have not been
verified.

| Command | Purpose |
|---|---|
| `register` | Read establishments and members and register them atomically. |
| `process_ecr` | Calculate contributions and post ECR rows; requires explicit `wages_at_joining`. |
| `opening_balances` | Set all three ledger opening balances for registered members before any ledger transactions are posted. |
| `annual_interest` | Post BR-06 interest for requested members using explicit FY and rate; starting history must be known. |
| `taxable_interest` | Run BR-07 classification using matching annual-interest results from this same process when applicable. |
| `remittance_charge` | Assess one explicit full-settlement payment event separately from member ledgers. |
| `withdrawal` | Process one pending claim through existing eligibility and posting safeguards. |
| `passbook` | Export a member passbook CSV. |
| `establishment_summary` | Export an establishment contribution/remittance summary CSV for an inclusive wage-month period. |

See [`docs/input_output_contract.md`](docs/input_output_contract.md) for all
provisional command columns, required fields, CSV schemas, and output details.

## Input and output files

Expected input files are under `data\`:

- `members.csv` — member identity, dates, options, and establishment link.
- `establishments.csv` — establishment identity and attributes.
- `ecr.csv` — wage-month contribution inputs; optional source row ID.
- `claims.csv` — withdrawal claim data.
- `commands.csv` — sequential operation requests.

Output reports are written under existing subdirectories in `outputs\`:
`passbooks\` and `remittance\`. `outputs\withdrawals\`, `interest\`, and
`errors\` are reserved scaffold directories; the current CLI does not export
those report/error files.

The input headers and report layouts are provisional model-based formats.
They must not be presented as instructor-approved or as matching official
sample data. Do not populate the real input files with synthetic financial
records.

## Implemented features and status

- Typed provisional CSV readers and atomic registration of establishments
  and members.
- Contribution calculation and staged ECR posting with source references and
  retries.
- BR-06 annual interest and BR-07 taxable-interest workflows.
- BR-08 remittance assessment workflow with explicit payment and calculation
  conventions.
- BR-09–BR-12 withdrawal eligibility, allocation, and staged posting.
- Read-only passbook and establishment summary CSV reports.
- Sequential command-file CLI wiring and temporary-fixture end-to-end tests.

All repositories are in-memory: state is discarded when the process exits.
Each workflow stages its own state changes, but a later command failure does
not undo earlier successful commands. The full command file is not
transactional.

Known pending items include official input/output/command format confirmation,
official sample-data validation, several financial interpretation questions
listed in the decision log, and instructor clarification of initial-balance,
joining-wage, and payment-data sources. Passing local tests does not establish
compliance with hidden tests or instructor-provided expected outputs.

## Synthetic end-to-end demonstration

The automated integration test creates clearly synthetic CSV fixtures in
pytest's temporary directory, runs the actual command processor, and removes
the fixtures with the test cleanup. It does not write synthetic data to the
project's real `data\` files and is not official sample data.

Run it from the project root:

```powershell
& '.\venv\Scripts\python.exe' -m pytest tests\test_end_to_end_command_workflow.py -v
```

Expected result: three passing tests, including a successful sequential
workflow with contribution, interest, remittance, withdrawal, and report
commands, plus rollback checks for failed ECR and annual-interest operations.
The demonstration is a test run, not the separate final demo/submission task.

## Project documents

- [`docs/design_document.md`](docs/design_document.md) — architecture, rule
  register, diagrams, module roles, validation, tests, and limitations.
- [`docs/decision_log.md`](docs/decision_log.md) — implementation choices and
  unresolved decisions.

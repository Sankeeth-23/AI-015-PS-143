# Design Document

## 1. Project overview and objectives

**Project:** AI-015-PS-143 – EPF Contribution and Interest Ledger Engine  
**Team:** AI-015  
**Problem statement:** PS-143  
**Application:** Python command-line application using CSV input/output; no GUI.

The project provides typed member and establishment registration, contribution
calculation and posting, financial-year interest workflows, withdrawal and
remittance assessments, and read-only reports. It aims to retain auditable
transaction identities and preserve ledger consistency using exact
`Decimal` arithmetic and staged state replacement.

This is an incremental capstone implementation, not a declaration of complete
assignment compliance. CSV and command conventions remain provisional. The
in-memory repositories do not persist data between invocations. Official
sample-data validation and hidden-test results are not available.

## 2. Current team and planned module ownership

| Member | Student ID |
|---|---:|
| SANKEETH V E | 2463050 |
| SHALINI T | 2463052 |

### TEAM-CONFIRMED PLANNED OWNERSHIP

The workspace does not contain a `.git` directory, and `git rev-parse` and
`git log` cannot run here. The available files therefore do not establish
individual code contributions or historical ownership. Both members agreed
to the following allocation of responsibilities. It does not independently
verify historical contributions:

| Member | Planned modules/areas |
|---|---|
| SANKEETH V E — 2463050 | Domain models, registration/contribution/ECR/ledger services, BR-06/BR-07 workflows |
| SHALINI T — 2463052 | CSV/command integration, BR-08/withdrawal workflows, reports |
| Both members | Integration tests, documentation, review and final verification |

## 3. Glossary

| Term | Meaning in this implementation |
|---|---|
| UAN | Member identifier used to associate inputs, transactions and reports. |
| Establishment | Employer/work-unit record linked to a member. |
| ECR | Electronic contribution-return input row for a member and wage month. |
| Wage month | Month whose wages are used as the contribution basis. |
| Posting month | Accounting month in which the contribution is credited; currently the month following wage month. |
| EPF | Provident fund account. Employee and employer EPF balances are separate ledgers. |
| VPF | Voluntary employee contribution, posted to and included in employee EPF balance. |
| EPS | Pension contribution tracked in a separate ledger; excluded from withdrawal drawable balance. |
| Snapshot | Per-member/per-ledger monthly opening, movement, and closing record derived from transactions. |
| Source record ID | Stable identity linking ledger posting(s) to an imported ECR row. |
| BR-06 | Annual interest credit workflow. |
| BR-07 | Taxable-interest classification stored separately from account ledger transactions. |
| BR-08 | Late-remittance damages and Section 7Q interest assessment. |
| Atomic workflow | Process against staged copies and replace live in-memory state only after the requested operation succeeds. |

## 4. System architecture

```mermaid
flowchart TD
    CLI[src/main.py] --> RUN[run_cli]
    RUN --> CP[CommandProcessor]
    CMDCSV[data/commands.csv] --> READCMD[Command CSV reader]
    READCMD --> CP
    CP --> APP[ApplicationState: shared in-memory stores]
    APP --> REG[RegistrationService]
    CSVINPUT[data/member, establishment, ECR and claim CSVs] --> LOAD[Workflow CSV readers]
    CP --> LOAD
    LOAD --> CSVREG[CsvRegistrationService]
    CSVREG --> REG
    APP --> ECR[ECRProcessingService]
    ECR --> CALC[calculate_contribution]
    ECR --> POST[LedgerPostingService]
    APP --> AI[AnnualInterestWorkflow]
    APP --> TAX[TaxableInterestWorkflow]
    APP --> REM[RemittanceChargeWorkflow]
    APP --> WD[WithdrawalWorkflow]
    APP --> PASS[PassbookReportService]
    APP --> EST[EstablishmentRemittanceSummaryService]
    PASS --> OUT[outputs/passbooks/*.csv]
    EST --> OUT2[outputs/remittance/*.csv]
```

`CommandProcessor` validates all command rows and paths before execution,
then executes rows in order. One `ApplicationState` is shared during a
process run. The state contains registration, the ledger repository, separate
taxable-interest and remittance repositories, and annual-interest results
needed by BR-07. There is no database or persistence across runs. Concurrency
is not supported; the documented operating assumption is sequential
single-writer processing.

Most financial workflows delegate calculations to their corresponding
service and stage repository updates. This gives per-workflow atomicity, not
whole-command-file transactionality. If a later command fails, earlier
successful commands and already-written report files are not rolled back.

## 5. Class diagram

The diagram shows the core application collaborators and domain relationships
present in the source. It is intentionally not an exhaustive field listing.

```mermaid
classDiagram
    class CommandProcessor
    class ApplicationState
    class RegistrationService
    class CsvRegistrationService
    class ECRProcessingService
    class InMemoryLedgerRepository
    class LedgerPostingService
    class InMemoryTaxableInterestRepository
    class InMemoryRemittanceChargeRepository
    class Member
    class Establishment
    class Contribution
    class LedgerTransaction
    class WithdrawalClaim
    class AnnualInterestWorkflow
    class AnnualInterestService
    class TaxableInterestWorkflow
    class TaxableInterestService
    class RemittanceChargeWorkflow
    class RemittanceChargeService
    class WithdrawalWorkflow
    class WithdrawalService
    class PassbookReportService
    class EstablishmentRemittanceSummaryService

    CommandProcessor *-- ApplicationState
    ApplicationState *-- RegistrationService
    ApplicationState *-- InMemoryLedgerRepository
    ApplicationState *-- InMemoryTaxableInterestRepository
    ApplicationState *-- InMemoryRemittanceChargeRepository
    CommandProcessor --> CsvRegistrationService
    CsvRegistrationService --> RegistrationService
    CommandProcessor --> ECRProcessingService
    ECRProcessingService --> RegistrationService
    ECRProcessingService --> LedgerPostingService
    LedgerPostingService --> InMemoryLedgerRepository
    Member --> Establishment : establishment_id
    Contribution --> Member : uan
    LedgerTransaction --> Member : uan
    WithdrawalClaim --> Member : uan
    CommandProcessor --> AnnualInterestWorkflow
    CommandProcessor --> TaxableInterestWorkflow
    CommandProcessor --> RemittanceChargeWorkflow
    CommandProcessor --> WithdrawalWorkflow
    CommandProcessor --> PassbookReportService
    CommandProcessor --> EstablishmentRemittanceSummaryService
    AnnualInterestWorkflow --> InMemoryLedgerRepository
    AnnualInterestWorkflow --> AnnualInterestService
    TaxableInterestWorkflow --> InMemoryLedgerRepository
    TaxableInterestWorkflow --> InMemoryTaxableInterestRepository
    TaxableInterestWorkflow --> TaxableInterestService
    WithdrawalWorkflow --> InMemoryLedgerRepository
    WithdrawalWorkflow --> WithdrawalService
    RemittanceChargeWorkflow --> InMemoryRemittanceChargeRepository
    RemittanceChargeWorkflow --> RemittanceChargeService
    PassbookReportService --> RegistrationService
    PassbookReportService --> InMemoryLedgerRepository
    PassbookReportService --> InMemoryTaxableInterestRepository
    EstablishmentRemittanceSummaryService --> RegistrationService
    EstablishmentRemittanceSummaryService --> InMemoryLedgerRepository
    EstablishmentRemittanceSummaryService --> InMemoryRemittanceChargeRepository
```

## 6. Main-entity state diagram: withdrawal claim

`WithdrawalClaimStatus` defines `PENDING`, `APPROVED`, `PAID`, `REJECTED`,
and `CANCELLED`. The current posting service accepts a new claim only when it
is `PENDING`. On successful eligibility assessment and staged posting, it
stores the claim as `PAID`. A failed/incomplete assessment raises an error
and does not commit the staged claim or ledger state. Existing `APPROVED`,
`REJECTED`, and `CANCELLED` values can describe records but are not transition
targets created by the current posting service.

```mermaid
stateDiagram-v2
    [*] --> PENDING : claims CSV / request
    PENDING --> PAID : eligible and atomic posting commits
    PENDING --> PENDING : failure; no staged state committed
    PAID --> PAID : identical claim retry (idempotent)
    PAID --> [*]
```

Conflicting reuse of a claim ID is rejected; it is not a transition.

## 7. Business-rule register (BR-01 to BR-12)

The workspace does not include the instructor's complete assignment text.
The BR-01–BR-05 labels below map the implemented calculation behavior to the
project's working rule references. Confirm that mapping against the official
brief before submission. The register describes code behavior and tests; it
does not validate official sample outputs or settle unresolved
interpretations.

| Rule | Implemented behavior/status | Primary implementation and test evidence |
|---|---|---|
| **BR-01** | EPF contributory wage is capped at ₹15,000 unless both member and employer actual-wage options are enabled. Employee rates are calculated from this basis. Implemented working mapping; confirm official label. | `src/services/contribution_service.py`; `tests/test_contribution_service.py` |
| **BR-02** | Employee rate is 10% when establishment employee count is below 20 or notified sick-unit status is true; otherwise 12%. Employer total is calculated at 12%. Implemented working mapping; confirm official label. | Contribution service; contribution-service rate and establishment tests. |
| **BR-03** | EPS, when eligible, is 8.33% of EPS wages capped at ₹15,000 and cannot exceed employer total; employer EPF receives the remainder. EPS has its own ledger. Implemented working mapping; confirm official label. | Contribution service and ledger-posting tests. |
| **BR-04** | EPS exclusion applies when joining is after 1 September 2014 and wages at joining exceed ₹15,000. The value is an explicit `Decimal`; current wages are not substituted. The authoritative data source is unresolved. | Contribution service; `test_missing_wages_at_joining_argument_is_rejected` and related eligibility tests. |
| **BR-05** | VPF is calculated from EPF wages and supplied percentage, rounded to whole rupees then capped at Basic + DA; it is posted with employee EPF. EPS diversion stops in the month the member turns 58. Contributions post in the month following wage month. Mapping to BR-05 is provisional; confirm official text. | Contribution and ledger-posting services; VPF, age-boundary, and posting-month tests. |
| **BR-06** | For each ledger, interest is the April–February closing-balance sum × annual percentage / 1200, rounded to whole rupees using `ROUND_HALF_UP`, credited on March 31. March contribution postings are excluded from that FY's balance sum. Requires known opening history or explicit balances; all ledgers/members stage atomically. | `annual_interest_service.py`, `annual_interest_workflow.py`; `tests/test_annual_interest_service.py`, `tests/test_annual_interest_workflow.py`. |
| **BR-07** | Applicable from FY 2021–22. Employee EPF and VPF count toward the threshold: ₹250,000 when employer contributions exist, ₹500,000 otherwise. Excess allocation and associated interest are recorded separately and reconciled to existing BR-06 employee interest; no extra ledger credit is created. | `taxable_interest_service.py`, `taxable_interest_workflow.py`; `tests/test_taxable_interest_service.py`, `tests/test_taxable_interest_workflow.py`. |
| **BR-08** | Due date is implemented as the 15th of the following month; late payment damages rates are 5%, 10%, 15%, or 25% by delay band, plus 12% Section 7Q simple interest. Payment facts and day-count conventions are explicit; only full settlement is supported. Assessment stays separate from PF ledgers. Bands/interval assumptions remain open. | `remittance_charge_service.py`, `remittance_charge_workflow.py`; `tests/test_remittance_charge_service.py`, `tests/test_remittance_charge_workflow.py`. |
| **BR-09** | Withdrawal eligibility/category and membership-age checks, lifetime limits, requested amount and available balance checks are assessed before posting. Incomplete history blocks lifetime-limited claims. | `withdrawal_eligibility_service.py`; `tests/test_withdrawal_eligibility_service.py`. |
| **BR-10** | Attributable-interest inputs are not invented. Illness requires explicit attributable employee interest; marriage/education interest ceiling remains blocked as unresolved. House-purchase assessment requires complete wage history. | Withdrawal eligibility service; incomplete-interest and history tests. |
| **BR-11** | House purchase uses latest 36 complete monthly Basic + DA records; incomplete/conflicting history blocks assessment. Pre-retirement uses the implemented age-54 interpretation. February 29 and continuity assumptions remain provisional. | Withdrawal eligibility service; house-purchase history and pre-retirement boundary tests. |
| **BR-12** | Approved amount debits employee EPF (including VPF) first, then employer EPF; EPS is excluded. Claims, debits and snapshots commit atomically; identical retries are idempotent and conflicting IDs rejected. | `withdrawal_service.py`, `withdrawal_workflow.py`; service and workflow tests. |

### Rule-level open decisions

- BR-01–BR-05 assignment numbering/wording must be reconciled with the
  official brief. `wages_at_joining` source and effective-date interpretation
  are not supplied by current models.
- BR-06 negative-balance interpretation and reversal/recalculation policy
  after a later correction are unresolved. Negative interest cannot be posted
  with the current nonnegative transaction model.
- BR-07 whether EPS counts when determining employer contributions is a
  proposed interpretation. Withdrawal allocation between covered/excess
  contribution balances and taxation of interest on prior taxable interest
  remain unresolved; safeguards reject unsupported cases.
- BR-08 calendar-month boundaries, day-count basis, start/end convention,
  progressive vs full-period bands, Section 7Q interval, amount-due
  components, rounding, and partial-payment allocation await confirmation.
- BR-09–BR-12 attributable-interest source and formulas, marriage/education
  50% interpretation, February 29 anniversary, establishment-transfer
  continuity, authoritative historical claim completeness, wage corrections,
  and withdrawals conflicting with posted BR-06 interest remain open.

## 8. Module responsibilities

| Module | Responsibility |
|---|---|
| `src/main.py` | Python module entry point; returns CLI status via `SystemExit`. |
| `src/models/` | Typed records for members, establishments, contributions, ledger transactions/snapshots, wage history, remittance, tax, and withdrawals. |
| `src/utils/csv_reader.py` | Generic CSV shape/header/row validation with file/row/field errors. |
| `src/utils/input_schemas.py`, `csv_inputs.py` | Provisional typed schemas and CSV readers. |
| `src/services/registration_service.py` | In-memory registration and duplicate/reference validation. |
| `csv_registration_service.py` | Loads and registers establishment/member CSV files atomically. |
| `contribution_service.py` | BR-01–BR-05 contribution calculations using `Decimal`. |
| `ledger_posting_service.py` | In-memory transaction/source/wage/snapshot repository and posting operations. |
| `ecr_processing_service.py` | Resolve ECR references, call contribution calculator, stage batch posting. |
| `annual_interest_service.py`, `annual_interest_workflow.py` | BR-06 calculation and staged batch workflow. |
| `taxable_interest_service.py`, `taxable_interest_workflow.py` | BR-07 contribution allocation/classification and staged tax records. |
| `remittance_charge_service.py`, `remittance_charge_workflow.py` | BR-08 assessment and separate atomic charge repository. |
| `withdrawal_eligibility_service.py`, `withdrawal_service.py`, `withdrawal_workflow.py` | BR-09–BR-12 assessment, staged posting, claim idempotency and snapshots. |
| `command_processor.py` | Provisional command validation/dispatch, one shared in-memory state, path constraints. |
| `src/reports/passbook_report.py` | Read-only member report and CSV export from recorded data. |
| `src/reports/establishment_remittance_summary.py` | Read-only establishment contribution/assessment summary and CSV export. |
| `tests/` | Unit, workflow, CSV, report, command, and temporary-fixture integration tests. |
| `docs/` | Provisional contracts, implementation decisions, and this design. |

## 9. Input and output design

Expected files are `data/members.csv`, `establishments.csv`, `ecr.csv`,
`claims.csv`, and `commands.csv`. The column names and types implemented by
`input_schemas.py` are provisional and documented in
[`input_output_contract.md`](./input_output_contract.md). The command runner
supports `register`, `process_ecr`, `annual_interest`, `taxable_interest`,
`remittance_charge`, `withdrawal`, `passbook`, and `establishment_summary`.

Reports are project-defined CSV files under existing `outputs/passbooks/` and
`outputs/remittance/` directories. The passbook distinguishes ledger summary,
transaction, and stored taxable-interest rows. The establishment report
provides monthly/period totals and contribution/assessment details; BR-08
charges are separate from contribution totals. Exact `Decimal` strings are
preserved. These are not verified official output layouts.

The command file accepts known columns only. Paths must be relative and stay
within `data/` for inputs or `outputs/` for reports. Output subdirectories
must already exist. See the input/output contract for all command fields and
formats.

## 10. Validation and error handling

- CSV reader trims header names and text values; rejects blank, duplicate,
  missing required, and unexpected headers (except command extra headers,
  which are checked by the dispatcher); validates row widths and parser
  values; reports filename, row and field.
- Decimal inputs must be finite; date inputs use ISO `YYYY-MM-DD`; booleans
  use explicit true/false forms; enums are validated.
- Registration rejects duplicate IDs/UANs and unknown establishment links.
- ECR processing rejects unknown members/establishments, missing joining
  wages, and invalid/calculation failures. Whole-batch state is staged.
- Command file rows are all syntax/path validated before any command runs.
  Execution stops at the first failure and reports a nonzero exit status.
- Domain workflows use deterministic source/claim/event IDs and preserve
  existing conflict and idempotency behavior.
- Errors go to the console; the CLI does not currently export an error CSV.
- Atomicity is per workflow, not across the whole command file. No database or
  durable recovery mechanism exists.

## 11. Testing approach and current results

The project uses pytest with domain unit tests, service tests, workflow
atomicity/idempotency tests, CSV validation tests, report tests, CLI tests,
and end-to-end command tests. End-to-end tests create synthetic files under
pytest temporary directories; no fabricated official data is written to
project input files.

Run all tests from the project root:

```powershell
& '.\venv\Scripts\python.exe' -m pytest
```

**Task 12 verification:** 489 tests passed in the full local suite. This is
the observed repository suite result, not a claim about hidden tests or
official sample validation.

Synthetic end-to-end test command:

```powershell
& '.\venv\Scripts\python.exe' -m pytest tests\test_end_to_end_command_workflow.py -v
```

That test exercises registration, ECR, annual/taxable interest, remittance,
withdrawal, retries, reports, and failed-operation state preservation through
the actual `CommandProcessor` using synthetic temporary fixtures.

## 12. Known limitations and pending work

1. Official sample CSVs, command syntax, and expected reports have not been
   received/validated; current schemas and report formats are provisional.
2. No hidden-test results are available.
3. Repositories are in-memory only; data does not survive process exit.
4. Joining wages, initial balances, remittance amounts, day-count conventions,
   and Section 7Q intervals require caller input; some authoritative sources
   remain unknown.
5. BR-06 negative balance and reversal/correction policy are unresolved.
6. BR-07 employer-contribution interpretation and withdrawal/tax-interest
   allocation safeguards remain unresolved.
7. BR-08 conventions and partial settlement are unresolved/unsupported.
8. BR-09–BR-12 interest formulas, wage history gaps/corrections, membership
   continuity, February 29 treatment, and annual-interest conflicts remain
   open. Marriage/education attributable-interest calculations are blocked.
9. The command file is not a single transaction; earlier successful commands
   are not rolled back if a later command fails.
10. Establishment transfer history, concurrency, error CSV output, and
    durable audit/persistence are not implemented.
11. Team module ownership is team-confirmed as a planned allocation; the
    workspace has no Git history to independently establish past contributions.

Task 13 demonstration/submission packaging has not been started.

# Input and Output Contract

## Status and scope

This document records the current, provisional interface for
AI-015-PS-143 – EPF Contribution and Interest Ledger Engine.

The project brief and conversation identify five CSV inputs and describe
financial processing and reporting requirements. They do **not** provide
authoritative input column headers or command syntax. The Week 2 sample files
have not been received or verified. Accordingly, every field list below is a
proposed mapping from the current Python models unless explicitly identified
otherwise. Do not treat these tables as the official CSV specification.

The current reader is implemented in `src/utils/csv_reader.py`,
`src/utils/input_schemas.py`, and `src/utils/csv_inputs.py`. It converts
structured rows into existing models. `src/services/command_processor.py`
validates and dispatches a provisional command CSV through the existing
workflows and report generators; it does not implement financial formulas.

## 1. Project scope and purpose

The intended application reads member, establishment, ECR, withdrawal-claim,
and command data; validates the inputs; calculates and posts EPF-related
transactions; and produces member and establishment reports. It is a Python
command-line project with CSV input/output and no graphical user interface.

The calculation and posting services are connected by sequential command
dispatch. The command syntax remains provisional until it can be checked
against the instructor's official specification and sample files. See the
status summary and decision log for implementation boundaries and unresolved
business rules.

### Field-source labels used below

- **Brief (limited):** The project requirements identify the input file or
  functional purpose, but do not confirm this column name or its representation.
- **Model/service:** The field corresponds to an existing Python model or
  service input. That does not make the proposed CSV header official.
- **Proposal:** A provisional input-layer choice, such as a header spelling,
  optional column, or conversion format.
- **Unknown:** The official field or representation cannot be established
  without the assignment supplement or sample files.

No field-level CSV header is currently confirmed by an official sample file.

## 2. Input files

All paths are relative to the project root. The current reader trims column
headers, rejects duplicate or blank header names, and requires exact matching
header spellings. Structured readers reject headers not listed as required or
optional. These are implementation choices pending sample-file verification.

### `data/members.csv`

**Purpose:** Create member identity and contribution-option records that
contribution and withdrawal services consume.

| Currently proposed field/header | Source and notes | Relevant rules |
|---|---|---|
| `uan` | Model: `Member.uan`; header spelling is proposed. | Connects a member to contributions, ledgers, and claims. |
| `name` | Model: `Member.name`; header spelling is proposed. | Identity/report display; no calculation rule is implied. |
| `date_of_birth` | Model: `Member.date_of_birth`; date representation is unconfirmed. | BR-01–BR-05 age/EPS treatment and BR-11 pre-retirement age. |
| `joining_date` | Model: `Member.joining_date`; header is proposed. | BR-04 eligibility and BR-09–BR-11 membership/age checks. |
| `eps_membership_status` | Model: `Member.eps_membership_status`; header is proposed. | EPS contribution calculation. |
| `higher_pension_option` | Model: `Member.higher_pension_option`; header is proposed. | Retained member option; exact assignment use must be confirmed. |
| `member_actual_wage_option` | Model: `Member.member_actual_wage_option`; header is proposed. | BR-01–BR-05 wage-ceiling option. |
| `employer_actual_wage_option` | Model: `Member.employer_actual_wage_option`; header is proposed. | BR-01–BR-05 wage-ceiling option. |
| `establishment_id` | Model: `Member.establishment_id`; header is proposed. | Relates a member to an establishment. |

**Unconfirmed:** Official headers, identifier formatting, date format, boolean
format, and whether the file contains additional assignment-specific member
attributes.

### `data/establishments.csv`

**Purpose:** Provide establishment attributes used in contribution
calculations and intended establishment summaries.

| Currently proposed field/header | Source and notes | Relevant rules |
|---|---|---|
| `establishment_id` | Model: `Establishment.establishment_id`; header is proposed. | Member-to-establishment association. |
| `establishment_name` | Model: `Establishment.establishment_name`; header is proposed. | Intended report display. |
| `employee_count` | Model: `Establishment.employee_count`; integer format is unconfirmed. | BR-02 employee-rate selection as implemented. |
| `notified_sick_unit_status` | Model: `Establishment.notified_sick_unit_status`; boolean format is unconfirmed. | BR-02 reduced-rate selection as implemented. |

**Unconfirmed:** Official headers, field formats, and whether more
establishment data is required by the assignment.

### `data/ecr.csv`

**Purpose:** Represent monthly contribution-source rows. The current reader
constructs the existing `Contribution` model and wraps it in an `ECRInput`
that can optionally retain a source record ID.

| Currently proposed field/header | Source and notes | Relevant rules |
|---|---|---|
| `uan` | Model: `Contribution.uan`; header is proposed. | Associates contribution with a member. |
| `wage_month` | Model: `Contribution.wage_month`; ISO date is the current parser choice. | BR-01–BR-05 calculation and monthly ledger posting. |
| `epf_wages` | Model: `Contribution.epf_wages`; Decimal conversion is provided. | BR-01–BR-05 contribution calculation. |
| `eps_wages` | Model: `Contribution.eps_wages`; Decimal conversion is provided. | EPS calculation and ledger posting. |
| `basic_plus_da` | Model: `Contribution.basic_plus_da`; Decimal conversion is provided. | VPF cap and BR-11 house-purchase wage history. |
| `vpf_percentage` | Model: `Contribution.vpf_percentage`; Decimal conversion is provided. | VPF contribution calculation; employee EPF balance includes VPF. |
| `remittance_date` | Model: `Contribution.remittance_date`; date representation is unconfirmed. | Contribution audit and BR-08 remittance assessment. |
| `source_record_id` (optional) | Proposed optional column informed by the ledger-posting decision log; not a `Contribution` field. | Stable transaction identity, retry idempotency, and source audit. |

**Unconfirmed:** Official ECR headers and whether an ID is supplied by the
sample. The reader allows a missing or blank `source_record_id`. The ECR
processing service prefers a source-supplied ID. If it is absent, it requires
a caller-supplied `source_batch_id` and provisionally forms an ID from that
value and the record's one-based ordinal in the validated record sequence.
The reader does not retain physical CSV line numbers, so this fallback is
order-dependent and is not an authoritative permanent identity scheme. A
reordered file or a different batch ID can conflict with existing postings
or create new postings; verify the official ID and retry requirements before
relying on it.

`wages_at_joining` is not present in the ECR model or current ECR schema.
`calculate_contribution()` requires it separately. The ECR processing service
requires an explicit mapping keyed by member UAN for each member in the batch.
Its authoritative source and effective date remain unresolved; current wages
must not be silently substituted.

The ECR schema does not contain a remittance event ID, amount paid, or
authoritative amount due. `RemittanceChargeWorkflow` therefore accepts
separately supplied, validated `RemittanceAssessmentRequest` records; it does
not infer payment amounts from contribution calculations or use the ECR
remittance date alone as a payment event. Its day-count basis and each late
event's Section 7Q delay days must be explicitly supplied.

### `data/claims.csv`

**Purpose:** Represent withdrawal claims using the existing immutable
`WithdrawalClaim` model.

| Currently proposed field/header | Source and notes | Relevant rules |
|---|---|---|
| `claim_id` | Model: `WithdrawalClaim.claim_id`; header is proposed. | BR-09–BR-12 audit and idempotency. |
| `uan` | Model: `WithdrawalClaim.uan`; header is proposed. | Member match, balances, and claim history. |
| `category` | Model enum: illness, marriage, education, house purchase, pre-retirement; values currently case-insensitive enum names. | BR-09–BR-11 eligibility ceilings and history limits. |
| `claim_date` | Model: `WithdrawalClaim.claim_date`; date representation is unconfirmed. | Membership duration and age facts. |
| `effective_withdrawal_date` | Model: `WithdrawalClaim.effective_withdrawal_date`; date representation is unconfirmed. | BR-12 posting date and snapshot month. |
| `requested_amount` | Model: positive finite `Decimal`; CSV format is unconfirmed. | Ceiling/available-balance checks; request is not silently reduced. |
| `status` | Model enum: `PENDING`, `APPROVED`, `PAID`, `REJECTED`, `CANCELLED`; currently case-insensitive enum names. | Claim lifecycle and lifetime counts; only paid claims count under the documented decision. |
| `source_reference` (optional) | Model: optional audit reference; optional CSV header is a proposal. | Claim audit only. |

**Unconfirmed:** Whether the official claims file contains all these fields,
whether historical statuses are supplied this way, and whether additional
claim data or an authoritative claim-history completeness indicator is
required.

### `data/commands.csv`

**Purpose:** The project identifies a command-file input, but the official
command schema and command language are not available in the workspace. The
current **provisional** reader requires a `command` header, returns each row
as strings, and permits extra headers at the reader layer. The command
processor then checks the exact supported field names, supported operation
names, required arguments, formats, and safe paths before execution.

The current provisional command fields and per-operation requirements are
specified in [Section 9](#9-provisional-command-file-contract). This
project-defined schema is not an instructor-approved interface and must be
reconciled with official command files when received.

## 3. Important unresolved input questions

1. **Stable ECR `source_record_id`:** Does the official data supply a stable
   row ID? If not, which import-batch identity and row-number convention
   should be used so retries produce the same transaction IDs and distinct
   ECR rows remain distinct?
2. **`wages_at_joining`:** Which authoritative file or member record supplies
   this required BR-04 service input, and how is it associated with a member?
3. **Command-file format:** What are the exact headers, command names,
   argument fields, order, and validation rules?
4. **Date format:** Is `YYYY-MM-DD` required, or does the assignment use
   another date representation?
5. **Decimal format:** Are plain base-10 decimal strings required? Are
   thousands separators, currency symbols, fixed scales, or blank/zero
   values permitted?
6. **Boolean format:** Are `true`/`false` values required, or are other
   spellings such as `Y`/`N` or `1`/`0` used?
7. **Enum format:** Are category and lifecycle values the model's enum names,
   or are official labels/codes used?
8. **Blank lines:** The current reader skips physically blank CSV rows.
   Confirm whether the official files allow them or whether they must be
   reported as malformed input.
9. **Columns and extras:** Confirm exact required, optional, and additional
   headers for all files, including whether column order matters.
10. **Missing and empty files:** The current loader treats a missing file or
    a zero-byte file as an error, but accepts a header-only file as zero
    records. Confirm this matches the assignment.

## 4. Expected outputs

The output names, exact CSV contracts, and rounding/display conventions must
be verified against the official assignment and expected files. Unless marked
otherwise, output generation is **not implemented**; existing calculation or
posting services do not by themselves create output CSV files.

| Expected output | Source service and business rules | Status |
|---|---|---|
| Member passbooks | `PassbookReportService` reads registered member details, stored transactions, monthly ledger snapshots, and optional stored BR-07 records. It reports employee EPF (including VPF), employer EPF, EPS, annual-interest credits, withdrawals, and trace references without recalculating interest or tax. | **Implemented as a read-only report and CSV export.** The CSV layout is a project implementation format, not an instructor-confirmed output schema. |
| Monthly employee EPF contributions | `calculate_contribution()` returns employee EPF; `LedgerPostingService` posts the employee EPF credit. BR-01–BR-05 apply. | **Calculation/posting implemented; CSV output not implemented.** |
| Monthly employer EPF contributions | `calculate_contribution()` allocates the employer share after EPS; `LedgerPostingService` posts employer EPF. BR-01–BR-05 apply. | **Calculation/posting implemented; CSV output not implemented.** |
| EPS contributions | `calculate_contribution()` produces EPS subject to member eligibility and age rules; `LedgerPostingService` posts to the separate EPS ledger. | **Calculation/posting implemented; CSV output not implemented.** |
| Running balances | `InMemoryLedgerRepository.build_snapshots()` builds monthly employee, employer, and EPS snapshots from transactions. | **In-memory snapshots implemented; export not implemented.** |
| Annual interest credits | `AnnualInterestService.calculate_and_post()` implements BR-06 using the recorded April–February basis and posts March credits. | **Service, workflow, and provisional command implemented.** Annual rate and FY start are explicit; missing opening history still blocks unless valid initial balances are supplied. |
| Taxable interest records | `TaxableInterestService.calculate_and_record()` implements a separate BR-07 classification and rejects unresolved withdrawal allocation. | **Service, workflow, and provisional command implemented.** Applicable years require matching annual-interest results from the same run; open decisions remain. |
| Withdrawal decisions and debit details | `WithdrawalEligibilityService` assesses; `WithdrawalService` posts approved claims, debiting employee EPF then employer EPF and excluding EPS (BR-09–BR-12). `WithdrawalWorkflow` stages a request batch and commits only after every claim succeeds. | **Services, atomic batch workflow, and provisional command implemented subject to documented open formulas/interpretations.** |
| Late-remittance damages and Section 7Q interest | `RemittanceChargeWorkflow` batches explicit remittance events and delegates each assessment to `RemittanceChargeService.assess_remittance()`, separately from member ledgers. Caller supplies payment facts, amount due, day-count basis, and late Section 7Q interval. | **Batch workflow and provisional command implemented.** Partial remittances remain unsupported; required payment facts and conventions are not inferred. |
| Establishment remittance summaries | `EstablishmentRemittanceSummaryService` groups recorded contribution transactions by wage month for members in the registered establishment, reports employee EPF and VPF separately, employer EPF and EPS separately, and includes stored BR-08 assessments as separate detail and charge totals. | **Implemented as a read-only report and CSV export.** The CSV format is project-defined and has not been verified against instructor-provided expected output. |
| Input validation and error reports | `read_csv()` and `load_input_files()` raise `CsvInputError` with file, row, field, and message. | **Validation layer implemented; persisted/user-facing error report not implemented.** |

## 5. Intended end-to-end workflow

1. Read the five input files and validate their headers, row shapes, and
   values. `csv_inputs.load_input_files()` currently performs typed loading
   for four model-oriented files and raw-row loading for commands.
2. Resolve member and establishment references and registration
   consistency. A CSV-to-registration service now reads both files completely
   and submits them to the in-memory registration service as one atomic batch.
   The provisional `register` command invokes this service.
3. Supply the authoritative BR-04 `wages_at_joining` mapping and stable ECR
   source IDs. The ECR processing service requires the wages explicitly and
   supports source IDs from the input; its batch-ID/record-ordinal fallback
   remains provisional. The provisional `process_ecr` command requires
   `wages_at_joining` explicitly and optionally accepts `source_batch_id`.
4. For each valid ECR row, `ECRProcessingService` resolves the registered
   member and establishment, calls `calculate_contribution()`, and reuses
   `LedgerPostingService.post_contribution()`. It stages all rows against a
   copied in-memory repository state and commits only after the whole batch
   succeeds.
5. When instructed for a financial year, supply the declared annual rate and
   financial-year start year to `AnnualInterestWorkflow` for the required
   member UANs. It delegates BR-06 calculations to `AnnualInterestService`,
   processes employee EPF, employer EPF, and EPS, and commits the batch only
   after every member succeeds. The existing April–February basis, March 31
   credit date, and missing-opening-history rejection remain in force.
6. For BR-07 in applicable financial years, supply the explicit financial-year
   start, requested UANs, and matching `AnnualInterestResult` values to
   `TaxableInterestWorkflow`. It reuses `TaxableInterestService`, stages tax
   metadata separately, and commits only after every requested member
   succeeds. It does not change ledger transactions or balances. Existing
   history, withdrawal, and unresolved-allocation safeguards continue to
   apply; the documented BR-07 interpretations remain unconfirmed.
7. Process remittance and withdrawal work as separate workflows when
   specified. `RemittanceChargeWorkflow` stages explicit full-settlement
   remittance events in a separate charge repository and commits a batch only
   if all assessments succeed. `WithdrawalWorkflow` stages claims sequentially
   through `WithdrawalService`, preserving lifetime checks across claims, and
   commits ledger and claim state only after the entire batch succeeds. Both
   workflows preserve the separation between remittance charges and member
   ledgers. The ECR schema still lacks payment event IDs, paid amounts, and
   authoritative amount due. The provisional `remittance_charge` and
   `withdrawal` commands require the relevant values from the command file or
   claims CSV; they do not infer missing payment data.
8. Build passbooks and establishment reports from shared in-memory state.
   The `passbook` and `establishment_summary` commands export project-defined
   CSV layouts under `outputs/`.
9. The command runner reports validation and execution errors and returns a
   nonzero status; it does not write an error CSV. Each financial workflow
   stages its own state changes, but a later command failure does not roll
   back earlier successful commands or files written by them.

The decision log documents sequential, single-writer processing as the
current assumption; concurrent repository updates are not supported.

## 6. Official Week 2 sample-file verification checklist

The instructor is expected to provide a 30-member dataset, a 36-month ECR
command file, 25 claims, and expected passbooks for 15 members. These files
have **not** been received or verified. When they arrive:

### 30-member dataset

- [ ] Record the exact filenames, headers, header order, encodings, and row
  counts; verify all 30 distinct member records are represented.
- [ ] Map each supplied member column to the proposed schema and existing
  `Member` fields; identify extra, missing, or differently named fields.
- [ ] Confirm identifier formats and member-to-establishment references.
- [ ] Confirm date and boolean representations using actual sample values.
- [ ] Identify the authoritative joining-wage field/source required for
  `wages_at_joining`; do not infer it from current wages.

### 36-month ECR and command file

- [ ] Verify the actual ECR and command filenames, headers, row counts, date
  coverage, and whether 36 months is inclusive for each member.
- [ ] Determine whether source row IDs are supplied; if absent, confirm a
  stable import-batch and original-row-number strategy across retries.
- [ ] Check duplicate source IDs, repeated member-month rows, corrections,
  blank lines, missing fields, and malformed row widths.
- [ ] Confirm wage, Decimal, remittance-date, and boolean formats.
- [ ] Record exact command headers, command names, arguments, execution order,
  and error behavior from the supplied command file/instructions.
- [ ] Check whether commands identify financial years, rates, claims, or
  report selections, without assuming these inputs in advance.

### 25 claims

- [ ] Verify the exact claim columns and which fields identify category,
  member, request, lifecycle status, and effective payment date.
- [ ] Map categories and statuses to the existing enums; record any official
  labels or codes that differ.
- [ ] Confirm whether the 25 rows include historical claims needed for
  lifetime limits and how claim-history completeness is established.
- [ ] Check claim-ID uniqueness, duplicate/retried claims, references, date
  formats, and Decimal formats.
- [ ] Identify any additional facts needed for eligibility or audit and avoid
  inventing absent data.

### Expected passbooks for 15 members

- [ ] Record all provided filenames, headers, member coverage, and monthly
  period boundaries.
- [ ] Compare transaction-level employee EPF, employer EPF, EPS, VPF, interest,
  and withdrawal rows where included.
- [ ] Compare monthly opening, credit/debit, interest, and closing balances
  against generated ledger snapshots, keeping EPS separate from drawable EPF.
- [ ] Verify BR-06 interest periods and credits using only the instructor's
  specified rate and expected calculations.
- [ ] Check BR-12 withdrawal dates and employee-first allocation where shown.
- [ ] Compare values and rounding at the documented output precision; log
  every discrepancy rather than tuning formulas to unexplained totals.
- [ ] Use the 15 supplied expected passbooks as an oracle only for the
  corresponding members; do not assume they specify the other 15.

## 7. Open business-rule decisions

Do not resolve these from the CSV layer. Refer to
[`decision_log.md`](./decision_log.md) for the full context and history.

- **BR-06 negative balances:** The business treatment of negative balances
  remains unresolved; no interest convention for negative balances is asserted
  here. Current implementation behavior is separate: the annual-interest
  service rejects a calculation if its resulting interest amount is negative,
  because ledger transactions cannot represent negative credit amounts. This
  is an implementation constraint, not a confirmed business rule for
  calculating interest on negative balances.
- **BR-07:** Whether EPS counts as employer contributions for threshold
  selection; excess-contribution interest attribution; withdrawal allocation
  between threshold-covered and excess balances; historical opening-balance
  treatment; taxable-interest rounding and reconciliation.
- **BR-08:** Day-count denominator and start/end convention, calendar-month
  boundaries, full-period versus progressive damages, Section 7Q period,
  contribution components included in the amount due, partial payment
  allocation, and rounding.
- **BR-09–BR-12:** Attributable-interest source/formula for illness and
  marriage/education; precise marriage/education 50% interpretation;
  February 29 membership-anniversary convention; transfer continuity;
  historical claim completeness and authoritative claim statuses; wage
  history correction and completeness; and handling of withdrawals that
  conflict with already-posted annual interest.
- **CSV contract:** Official column names, data representations, command
  syntax, stable ECR source IDs, and `wages_at_joining` source are not
  business rules settled by the current models.

## 8. Implementation status

| Area | Status | Notes |
|---|---|---|
| Domain models and field-level validation | **Implemented** | Member, establishment, contribution, ledger, wage-history, remittance, and withdrawal models exist. |
| CSV parsing and typed validation | **Partial** | Five readers exist. The command header and accepted arguments are provisional. CSV-to-registration and ECR-to-ledger integration services exist; the ECR source-ID fallback is provisional. |
| Contribution calculation and ledger posting | **Integrated service and provisional command** | ECR processing reuses calculation and posting services with batch staging. `wages_at_joining` remains an explicit caller-supplied mapping without an authoritative input source. |
| Annual interest (BR-06) | **Implemented as service and batch workflow** | Caller supplies members, FY start, and declared rate. Workflow stages all members atomically; required starting balances and complete ledger history remain enforced. Corrections after posting remain unresolved. |
| Taxable interest (BR-07) | **Service and batch workflow implemented; open decisions remain** | Workflow delegates to `TaxableInterestService` and stages multiple members atomically. Requires matching BR-06 results for applicable years; no ledger mutation or output export. Safe rejections and all open decisions listed above remain. |
| Remittance charges (BR-08) | **Partial / open decisions** | Assessment service exists; requires caller-supplied conventions and does not support partial payments. |
| Withdrawal eligibility and posting (BR-09–BR-12) | **Implemented as services, atomic batch workflow, and provisional command** | Batch uses sequential staged processing and commits only after all claims succeed. Marriage/education attributable-interest formula and other interpretations remain open. |
| Command execution / `main.py` orchestration | **Implemented provisionally** | `python -m src.main` validates and runs sequential commands against shared in-memory state. The command syntax is not official and state is not persisted between runs. |
| Passbooks | **Implemented as read-only report and CSV export** | Emits ledger summaries, transaction detail, and any stored BR-07 taxable-interest records. History without an explicit opening balance or complete snapshots is flagged and unavailable balances remain blank. The output contract has not been verified against official expected files. |
| Establishment remittance summaries | **Implemented as read-only report and CSV export** | Inclusive first-of-month reporting periods are grouped by ECR wage month. Monthly and period totals cover employee EPF, VPF, employer EPF, and EPS separately; stored damages and Section 7Q assessments remain separate. Missing source links or snapshots are flagged. The output layout is provisional, and historical establishment transfers are not tracked. |
| Official sample verification | **Pending** | Week 2 dataset, commands, claims, and expected passbooks have not been received or verified. |

## 9. Provisional command-file contract

The syntax below is a project-defined provisional interface only. The official
instructor command format and sample command files have not been received.
One CSV row represents one command; applicable columns are populated and all
other command columns are left blank. Rows execute sequentially, and the
entire file is syntax- and path-validated before the first row executes.
Supported columns are:

```text
command,establishments_file,members_file,ecr_file,claims_file,output_file,uan,uans,source_batch_id,wages_at_joining,financial_year_start,annual_interest_rate,initial_balances,remittance_event_id,source_record_id,wage_month,remittance_date,amount_paid,amount_due,day_count_basis,section_7q_delay_days,claim_id,claim_history_complete,attributable_employee_interest,establishment_id,period_start,period_end
```

Command names and inputs:

| `command` | Required values | Optional values and behavior |
|---|---|---|
| `register` | None beyond `command` | Reads `data/establishments.csv` and `data/members.csv`; optional `establishments_file`, `members_file`. |
| `process_ecr` | `wages_at_joining` | Reads `data/ecr.csv`; optional `ecr_file`, `source_batch_id`. Wage format is semicolon-separated `UAN=decimal` pairs. A source-supplied `source_record_id` is preferred; if absent, the ECR service needs a stable batch ID for its provisional order-based fallback. |
| `opening_balances` | `uans`, `initial_balances` | UANs are semicolon-separated. Supply all three ledgers for each UAN as `UAN:LEDGER=decimal` pairs (`EMPLOYEE_EPF`, `EMPLOYER_EPF`, `EPS`). The command is allowed only before ledger transactions exist for any listed member; it rejects unregistered members, negative or duplicate balances, omitted/extra UANs, and conflicting stored balances atomically. It changes only initial balances and preserves transactions and snapshots. |
| `annual_interest` | `uans`, `financial_year_start`, `annual_interest_rate` | UANs are semicolon-separated. `initial_balances` may be supplied as `UAN:LEDGER=decimal` pairs, where ledger is `EMPLOYEE_EPF`, `EMPLOYER_EPF`, or `EPS`; do not use this to substitute for unknown balances. |
| `taxable_interest` | `uans`, `financial_year_start` | Reuses existing BR-07 workflow; required BR-06 results must already be produced in the same process when applicable. |
| `remittance_charge` | `remittance_event_id`, `source_record_id`, `uan`, `wage_month`, `remittance_date`, `amount_paid`, `amount_due`, `day_count_basis` | `section_7q_delay_days` must be supplied when required by the existing assessment service. The command carries one explicit event; payment conventions are never inferred and partial payment allocation is unsupported. |
| `withdrawal` | `claim_id`, `claim_history_complete` | Reads `data/claims.csv`; optional `claims_file`, `attributable_employee_interest`. Existing eligibility and unresolved-rule safeguards still apply. |
| `passbook` | `uan` | Optional `output_file`; default is `outputs/passbooks/<uan>.csv`. |
| `establishment_summary` | `establishment_id`, `period_start`, `period_end` | Period values are first-of-month ISO dates, inclusive. Optional `output_file`; default is `outputs/remittance/<establishment_id>_summary.csv`. |

The command file defaults to `data/commands.csv`. Launch from the project
root with `python -m src.main`; `--commands <filename.csv>` selects another
command file relative to `data/`, and `--help` prints usage. Every input path
must remain inside `data/`, every report path inside `outputs/`, and the
target output subdirectory must already exist.

The dispatcher returns status 0 on success and status 2 on validation or
execution errors. It stops at the first failing command and reports its row.
Each workflow stages its own financial state before committing, but the
command file is not one transaction: earlier commands and output files are
not rolled back if a later command fails. All repositories are in-memory and
are discarded when the process exits; the CLI does not claim persistence
across runs. Processing is sequential and single-writer.

Questions awaiting official clarification include the command names and row
shape, official file paths and headers, whether commands are expected to be
atomic as a whole file, and the authoritative sources for `wages_at_joining`,
initial balances, payment facts, and stable ECR IDs. Do not treat this
provisional contract as an instructor-approved interface.

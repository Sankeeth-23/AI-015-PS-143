# Decision Log

Decisions will be recorded here as the project is developed against the
official assignment requirements.

## Concise decision register

The detailed rationale and unresolved questions remain in the sections below.
This index summarizes the current implementation decisions; it does not
supersede the official assignment or confirm proposed interpretations.

1. **Provisional interface:** CSV headers, command names, field formats and
   report layouts remain provisional until official samples are verified.
2. **Registration integrity:** Duplicate member/establishment identifiers
   and invalid member-to-establishment references are rejected; batch
   registration is atomic.
3. **Joining wages:** `wages_at_joining` is explicit input; current wages are
   never substituted. The authoritative source remains open.
4. **Contribution wage basis:** Use a ₹15,000 ceiling unless both actual-wage
   options are enabled.
5. **Contribution allocation:** Employee/employer rates and EPS allocation
   follow the current contribution service; EPS is capped to employer total.
6. **VPF and posting:** VPF is calculated separately, capped by Basic + DA,
   and credited into employee EPF; wage-month credits post in the following
   month.
7. **Source identities:** Prefer supplied ECR IDs; batch/ordinal IDs are a
   documented provisional fallback. Identical retries are idempotent and
   conflicting reuse is rejected.
8. **Ledger state:** Transactions remain separately identified by type and
   ledger; snapshots are rebuilt from transactions and committed after
   validation.
9. **BR-06:** Calculate each ledger from April–February closing balances,
   exclude March from the basis, round half-up to a rupee and credit March 31.
   Starting history must be known.
10. **BR-07:** Classify taxable interest separately from BR-06 postings;
    retain thresholds and chronological allocation; reject unresolved
    histories/withdrawal allocation.
11. **BR-08:** Require explicit remittance facts and calculation conventions;
    keep charges in a repository separate from member PF ledgers. Partial
    settlement remains unsupported.
12. **BR-09–BR-11:** Preserve implemented eligibility, lifetime and history
    checks; block unsupported attributable-interest and incomplete wage
    history calculations.
13. **BR-12:** Debit employee EPF first and employer EPF second; never debit
    EPS. Claims, debits and snapshots commit atomically.
14. **Command execution:** Validate all rows before dispatch; then process
    sequentially in shared application state. Atomicity applies per workflow,
    not across the whole command file.
15. **Reports:** Passbook and establishment summary are read-only and use
    stored transactions/assessments, not duplicated financial calculations.
16. **Persistence and concurrency:** State is in-memory and discarded at
    process exit; assume one sequential writer, with no concurrency support.

## Contribution calculation service

- The in-memory registration service rejects duplicate establishment IDs and
  member UANs instead of replacing existing records. Batch registration
  validates establishment references against the staged registry and replaces
  registry state only after the complete batch succeeds. This is an
  application-level integrity and atomicity choice, not an official EPF
  eligibility or contribution rule.

- The existing `Member` and `Contribution` models do not store wages at the
  time of joining. The calculation service therefore requires an explicit
  `wages_at_joining` Decimal input for BR-04 instead of treating current wages
  as a proxy.
- If the rounded EPS amount would exceed the total employer contribution (for
  example, when actual EPF wages are much lower than EPS wages), EPS is limited
  to the employer total and employer EPF is set to the remainder. This avoids
  a negative employer EPF allocation while preserving the total.
- VPF is calculated and rounded to whole rupees first, then capped at the
  unrounded Basic + DA value. Consequently, an unusual fractional Basic + DA
  amount can produce a fractional capped VPF amount; the exact cap takes
  precedence over whole-rupee rounding in that edge case.
- The member is treated as turning 58 for the entire wage month containing
  their 58th birthday, as required by the wording that EPS diversion stops in
  that month.

## Ledger posting service

- Each imported ECR row must have a stable `source_record_id`; prefer a
  source-supplied row identifier. The current ECR reader does not preserve
  physical CSV line numbers. As a provisional fallback only, callers may
  supply a stable import-batch identifier; the ECR processing service appends
  the one-based record ordinal from the validated record sequence. This is
  stable only when the same batch identifier and record order are reused; it
  is not an authoritative or permanent identity scheme. Reordering or
  changing rows can conflict with existing IDs, and a new batch identifier
  will create new postings. Transaction IDs are deterministic combinations of
  the source ID and transaction type, so distinct IDs remain distinct and
  identical retries are idempotent.
- ECR processing requires `wages_at_joining` explicitly by member UAN because
  neither the member model nor ECR input provides it. No current-wage
  substitution is made. The processing service stages an entire input batch
  against a copy of the in-memory ledger state and commits only after every
  record succeeds. This relies on the documented sequential, single-writer
  assumption; concurrent repository updates are not supported.
- Contribution accounting posts on the first day of the month after the wage
  month. The actual remittance date is retained in the in-memory source-record
  link and is not used as the accounting posting date.
- Zero-value contribution results produce all four zero-value transactions
  for auditability and consistent source-row idempotency.
- A backdated posting rebuilds snapshots chronologically from the retained
  transactions; employee EPF, VPF, employer EPF, EPS, withdrawal, and interest
  remain separate transaction components. The in-memory repository stages the
  rebuilt state and replaces it only after every snapshot validates.

## BR-06 annual interest service

- For each ledger independently, annual interest is the sum of April through
  February month-end closing balances multiplied by the supplied annual rate
  (expressed as a percentage), divided by 1200, then rounded to a whole rupee
  with `ROUND_HALF_UP`. March is excluded from that year's balance sum; the
  result is credited as an `INTEREST_CREDIT` dated March 31 in the March
  posting month.
- The service requires a known starting balance (a prior March snapshot or an
  explicitly supplied initial balance). It carries that balance through
  transaction-free months and rejects months whose balances cannot be
  reconstructed. It stages rebuilt snapshots and all three ledger credits
  before replacing repository state.
- Negative-balance treatment remains unresolved. The service does not clamp
  negative balances; if the resulting interest is negative, it rejects the
  posting because the current transaction model only permits nonnegative
  amounts. This is an implementation constraint, not a statement of statutory
  treatment.
- Corrections after an annual interest credit has been posted remain
  unresolved. A changed calculation conflicts with the deterministic annual
  transaction IDs; no reversal or adjustment policy is defined here.
- `AnnualInterestWorkflow` requires the caller to supply member UANs, a
  financial-year start year, and the declared annual rate. It processes all
  requested members and all three ledger credits against a copied repository
  state, committing once only when every member succeeds. This is in-memory
  batch orchestration and retains the sequential, single-writer assumption;
  concurrent repository updates are not supported. The workflow delegates
  balances, formulas, missing-history rejection, transaction IDs, and
  idempotency to `AnnualInterestService`.

## BR-07 – Taxable Interest Tracking

The following items distinguish assignment requirements from proposed
interpretations. The proposed interpretations have not been confirmed by the
instructor and must not be presented as approved statutory or assignment rules.

### Assignment requirements

- BR-07 applies from FY 2021–22.
- The employee contribution threshold is ₹2,50,000 when employer
  contributions exist and ₹5,00,000 when they do not.
- Employee EPF and VPF are subject to the threshold; employer contributions
  are not included in the employee contribution total.
- Crossing the threshold does not, by itself, make all employee interest
  taxable.
- BR-07 must not change the existing BR-06 interest calculation.

### Proposed decisions and assumptions

- Group employee contributions by posting month and retain each source wage
  month for audit purposes. Represent FY 2021–22 with
  `financial_year_start=2021`.
- Accumulate employee EPF and VPF together. Do not include employer EPF, EPS,
  interest, or opening balances in the employee contribution total.
- Proposed interpretation: employer EPF and EPS both count when deciding
  whether employer contributions exist. Apply the ₹2,50,000 threshold when
  employer contributions exist, and ₹5,00,000 otherwise. Contributions equal
  to the applicable threshold do not create excess contributions.
- Maintain a separate tax-tracking schedule for the portions of employee
  contributions exceeding the applicable annual threshold. Allocate
  contributions chronologically. Do not classify all employee interest as
  taxable merely because the threshold has been crossed.
- Proposed approach: calculate interest attributable to excess contribution
  balances using the BR-06 monthly interest methodology. Taxable interest is a
  classification of the existing employee interest credit, not an additional
  ledger credit. Preserve the rounded BR-06 employee-interest total and
  reconcile taxable and non-taxable portions to it.
- Do not invent a priority between threshold-covered and excess contribution
  balances when allocating withdrawals. Withdrawal allocation within the
  BR-07 tax-tracking schedule is unresolved pending instructor clarification;
  BR-12 withdrawal allocation rules remain unchanged.
- Do not count pre-FY 2021–22 contributions as current-year contributions.
  If historical contribution details are unavailable, mark the tax
  classification incomplete rather than silently assuming a treatment.
- Use Decimal arithmetic and preserve the existing rounded BR-06
  employee-interest total. Proposed approach: round taxable interest using
  the approved whole-rupee convention and calculate non-taxable interest as
  the remainder. The taxable-interest rounding convention is an assumption
  requiring confirmation.
- BR-07 implementation must have access to the annual rate, BR-06 calculation
  basis, and the relevant interest transaction reference for audit and
  reconciliation.

### Open Questions / Pending Confirmation

- Whether EPS counts as employer contributions when selecting the threshold.
- The exact formula for attributing interest to excess employee contributions.
- How withdrawals are allocated between threshold-covered and excess
  contribution balances.
- How historical opening balances are treated when their contribution details
  are unavailable.
- The taxable-interest rounding convention and reconciliation method.

### Batch workflow implementation

- `TaxableInterestWorkflow` accepts an explicit financial-year start, member
  UANs, and the corresponding BR-06 results required by the existing
  `TaxableInterestService`. It stages tax records in a copied tax repository
  and commits them only after all requested members succeed. It does not
  change ledger state or duplicate BR-07 calculations.
- An all-retry batch does not replace the tax repository state. Applicable
  years require matching annual-interest results and retain the existing
  service safeguards for incomplete history, withdrawals, and unresolved
  tax allocation. This workflow implementation does not settle any BR-07
  open question above.

## BR-08 – Late Remittance Damages and Section 7Q Interest

### Confirmed assignment requirements

- The remittance due date is the 15th of the month following the wage month.
- Late remittance attracts damages at 5% p.a. for delay up to 2 months,
  10% p.a. for 2–4 months, 15% p.a. for 4–6 months, and 25% p.a. beyond
  6 months.
- Additional simple interest under Section 7Q is 12% p.a.
- Both damages and Section 7Q interest apply to the amount due.

### Proposed implementation decisions — assumptions requiring confirmation

- Treat payment on or before the 15th as on time.
- Measure delay from the due date using elapsed calendar days.
- Use calendar-month anniversaries for the 2, 4, and 6 month boundaries.
- At exactly 2, 4, and 6 months, use the lower rate band; the following day
  enters the higher band.
- Apply the selected damages rate to the entire overdue period rather than
  applying progressive rates by band.
- Calculate damages and Section 7Q interest separately.
- Use Decimal arithmetic and retain unrounded calculation details.
- Keep charge assessments separate from member PF ledgers.
- Use source ECR record IDs to distinguish multiple rows for the same member
  and wage month.
- Treat identical payment events as idempotent and reject conflicting reuse
  of a payment event ID.

### Partial remittance policy

- The current `Contribution` model contains one remittance date and does not
  represent multiple payment events.
- Supporting multiple partial payments requires separate remittance event and
  allocation records.
- Charges should apply only to the outstanding principal during each overdue
  interval; settled principal should not continue accruing charges.
- No allocation priority is defined across employee EPF, VPF, employer EPF,
  and EPS.
- Partial-payment support requires additional input data and instructor
  confirmation; no allocation policy is assumed here.

### Open Questions / Pending Confirmation

1. Exact interpretation of the 2, 4, and 6 month boundaries.
2. Calendar months versus fixed day counts.
3. Day-count denominator and start/end-day convention.
4. Full-period versus progressive damages rates.
5. Whether Section 7Q uses the same delay period and day-count convention.
6. Which contribution components are included in the amount due.
7. Whether partial remittances are required in the evaluation data.
8. How partial remittances should be allocated.
9. Money rounding convention.
10. Whether zero-value assessments should be retained.

### Proposed architecture

The BR-08 implementation and focused tests are present:

- `src/models/remittance.py` — remittance event data.
- `src/models/remittance_charge_assessment.py` — audited damages and Section
  7Q assessment details.
- `src/services/remittance_charge_service.py` — due-date, delay, rate-band,
  and charge calculations.
- `tests/test_remittance_charge_service.py` — BR-08 calculation and boundary
  tests.

The implementation does not settle the open assumptions above. In particular,
the day-count basis and Section 7Q delay interval are supplied by the caller;
the rounding convention and partial-remittance allocation remain unresolved.

### Batch workflow implementation

- `RemittanceChargeWorkflow` accepts explicit `RemittanceAssessmentRequest`
  values and a caller-supplied day-count basis, stages assessments in a copied
  remittance-charge repository, and commits only after every event succeeds.
  Late events still require the caller to supply `section_7q_delay_days`;
  calculations, due dates, damages bands, and deterministic IDs remain owned
  by `RemittanceChargeService`.
- The current ECR schema supplies a remittance date but not a payment-event
  ID, amount paid, or authoritative amount due. The workflow does not derive
  or invent those values and is not an ECR CSV payment importer. Full
  settlement is the only supported assessment; multiple events for one ECR
  source row remain rejected without an approved partial-payment allocation
  policy.
- Charge assessments remain in their separate repository and do not mutate PF
  ledger state. Batch processing follows the sequential, single-writer
  assumption; concurrent repository updates are not supported.

## BR-09 and BR-12 – Partial Withdrawal Eligibility and Allocation

The rules below record the BR-09/BR-12 requirements and decisions supplied
for this project. Items explicitly identified as interpretations are
implementation decisions, not statements of statutory fact.

### Assignment requirements and supplied decisions

- Total drawable balance is employee EPF plus employer EPF. EPS is excluded
  completely and is never drawable. The employee EPF balance includes VPF.
- Reject a claim when its requested amount exceeds either its permitted
  category limit or its available drawable balance. Do not silently reduce
  the requested amount.
- Count approved and paid claims only toward lifetime limits. Marriage and
  education share a maximum of three combined claims; house purchase is
  limited to once in a lifetime. Rejected, cancelled, and unpaid claims do
  not count.
- Block approval if historical claim records are incomplete and lifetime
  eligibility cannot be established.
- For illness, preserve the assignment's literal wording: employee share is
  the employee EPF balance, including VPF. Calculate candidate limits of six
  times employee share and employee share plus attributable interest; the
  permitted ceiling is the lesser amount. Do not substitute six months'
  wages.
- Marriage and education require seven years of membership and have a
  ceiling of 50% of employee EPF balance plus attributable employee interest.
  Their combined approved-and-paid claim count cannot exceed three.
- House purchase requires five years of membership. Its salary ceiling is
  based on the latest 36 complete monthly Basic + DA records; if that history
  is incomplete, mark the calculation incomplete and do not approve. The
  permitted ceiling is the lesser of the salary ceiling and total drawable
  EPF balance.
- Pre-retirement permits up to 90% of total drawable EPF balance.
- Under BR-12, debit employee EPF first, then employer EPF for any remaining
  approved amount, and never debit EPS. The total debit must equal the
  approved claim amount.
- Assess eligibility before changing the ledger. Failed claims must not
  change financial ledger state or lifetime usage counts.
- Use a stable claim ID for idempotency. An identical retry returns the
  existing result; conflicting reuse of the ID is rejected.
- Claim records, usage counts, debit transactions, and rebuilt snapshots
  must be committed atomically.
- Rebuild monthly snapshots so a withdrawal affects the closing balance from
  its withdrawal month onward. Preserve the existing BR-06 April-to-February
  interest method. Do not silently overwrite an already-posted annual
  interest credit.

### Implementation interpretations and limitations

- Calculate membership duration from `Member.joining_date` through the claim
  date. No continuity across establishments is inferred because transfer
  history is not currently implemented.
- Interpret "after age 54" to mean the member is eligible on and after the
  date they attain 54 years of age, subject to all other eligibility checks.
- For a February 29 joining date, the current anniversary calculation uses
  March 1 in non-leap years. This is a provisional implementation
  interpretation, not a confirmed statutory rule, and requires instructor
  confirmation.
- Use the employee EPF ledger balance (which combines employee EPF and VPF)
  as employee share, and employee plus employer EPF balances as total
  drawable balance. EPS and all EPS interest are excluded.
- The illness ceiling follows the two literal candidate calculations above;
  it is not replaced with a wage-based multiple.
- The house-purchase salary ceiling uses the latest 36 complete monthly
  Basic + DA records. Incomplete history is an incomplete assessment, not a
  zero or estimated wage history.
- Requested amounts above a category ceiling or available drawable balance
  are rejected rather than reduced.
- Only approved-and-paid claims consume the stated lifetime allowance.
  Historical claim data must establish those statuses and counts; otherwise
  lifetime eligibility is incomplete and approval is blocked.
- Recalculate ledger snapshots from the withdrawal posting month onward,
  while leaving BR-06's April-to-February interest basis unchanged.

### Open Questions / Integration Issues

- The exact attribution formula and source of "attributable interest" for
  illness, marriage, and education ceilings must be confirmed. In particular,
  confirm whether the marriage/education 50% applies to the employee balance
  before adding attributable interest, or to a balance that already includes
  interest.
- BR-07 withdrawal allocation between threshold-covered and excess
  contribution balances remains unresolved. Until decided, BR-07 must not
  silently classify affected interest after a withdrawal.
- A controlled reversal/recalculation process is needed when a withdrawal
  changes an annual interest calculation whose BR-06 credit has already been
  posted. No existing reversal or adjustment policy is defined.
- The project does not currently store establishment transfer or membership
  continuity history; the joining-date interpretation may not represent
  uninterrupted membership for transferred members.
- Confirm whether March 1 is the intended anniversary for February 29
  joining dates in non-leap years.
- Confirm that historical claim records will include claim category,
  approval/payment status, and stable claim identifiers sufficient to prove
  lifetime eligibility.
- Confirm the source and completeness rules for the latest 36 monthly Basic
  + DA records, including how gaps or corrected wage records are represented.
- The current ledger has generic withdrawal debits but no claim ID,
  category, or allocation metadata. A claim-linked debit and its relationship
  to the claim record must be maintained for audit and idempotency.
- Withdrawal posting implementation adds an optional `claim_id` to ledger
  transactions, permitted only on withdrawal debits, and stores claim records,
  assessments, and claim-history completeness in the shared ledger state.
  Contribution and annual-interest state replacement paths preserve these
  fields. Existing generic withdrawal transactions without a claim reference
  remain valid for compatibility.

### Implementation status and architecture

- `src/reports/passbook_report.py` reads member details from the registration
  service, ledger transactions/snapshots from `InMemoryLedgerRepository`, and
  optional BR-07 records from `InMemoryTaxableInterestRepository`. It does not
  invoke contribution, interest, tax, or withdrawal calculations.
- Passbooks are exported as UTF-8 CSV using the project-defined header in
  `PassbookReportService`. `LEDGER_SUMMARY` rows identify each ledger's
  opening/closing balances and history status; `TRANSACTION` rows retain
  transaction ID, type, amount, dates, source wage month/source record ID,
  claim reference, and running balance; `TAXABLE_INTEREST` rows are included
  only for stored BR-07 records and distinguish BR-06 employee interest from
  taxable and non-taxable portions. This is an implementation format, not an
  official instructor-provided output schema.
- Decimal amounts are written using their exact base-10 string
  representation. Transaction rows are ordered by posting date, ledger, and
  transaction ID. Running balances are calculated only for reporting from an
  explicitly stored opening balance and are checked against the existing
  monthly snapshots; this is not a replacement for ledger posting or a
  financial calculation service.
- A ledger with transactions but no explicit initial balance is marked
  `MISSING_OPENING_BALANCE`; missing monthly snapshots or inconsistent
  snapshots are marked explicitly, and unavailable closing/running balances
  are left blank in CSV. No transaction-free months or opening amounts are
  fabricated. A member with no transactions and an explicit opening balance
  shows that amount as both opening and closing balance.
- Contribution source record IDs are shown only when the stored source link
  matches the transaction ID. Older or incomplete state without that link
  leaves the field blank; the transaction ID remains available for audit.
- `tests/test_passbook_report.py` covers contribution and VPF records, three
  separate ledgers, stored annual interest, withdrawals, running balances,
  empty/missing history, unknown UAN, chronological order, exact Decimal CSV
  values, stored taxable-interest distinction, and read-only behavior.
- `src/reports/establishment_remittance_summary.py` reports contribution
  transactions for members currently registered to a requested establishment,
  grouping by inclusive wage-month period. Employee EPF and VPF, employer EPF,
  and EPS remain separate. It reports distinct member and source-record
  counts, with per-transaction audit rows and period totals.
- Stored BR-08 assessments are an optional, separate data source. When
  supplied, the report includes each assessment's remittance/event references,
  dates, settled amount, principal, delay inputs, damages, and Section 7Q
  interest. These amounts are never added to PF contribution totals. Without
  that repository, the report marks assessment history `NOT_SUPPLIED`; it
  does not imply that there were no remittances or assessments.
- The project-defined UTF-8 CSV contains `MONTHLY_TOTAL`,
  `CONTRIBUTION_TRANSACTION`, `REMITTANCE_ASSESSMENT`, and `PERIOD_TOTAL`
  rows. Exact Decimal strings are emitted without rounding. The wage-month
  period and CSV header/row format are implementation choices, not an
  instructor-confirmed output contract.
- CSV columns are `record_type`, `establishment_id`, `establishment_name`,
  `period_start`, `period_end`, `wage_month`, `uan`, `member_name`,
  `transaction_id`, `source_record_id`, `transaction_type`, `posting_month`,
  `posting_date`, `remittance_date`, `remittance_dates`, `amount`,
  `employee_epf_total`, `vpf_total`, `employer_epf_total`, `eps_total`,
  `member_count`, `contribution_record_count`,
  `contribution_transaction_count`, `assessment_id`, `remittance_event_id`,
  `statutory_due_date`, `amount_due`, `amount_settled`,
  `outstanding_principal`, `delay_days`, `section_7q_delay_days`,
  `damages_rate`, `section_7q_rate`, `day_count_basis`, `damages_amount`,
  `section_7q_interest_amount`, `assessment_count`,
  `assessment_history_status`, and `history_status`.
- Existing source links supply remittance dates. The stable transaction-ID
  encoding may identify an ECR source ID when a source link is absent, but
  missing source metadata is still flagged and its remittance date is blank.
  Contribution record counts are blank when an included transaction cannot
  be associated with a unique source ID. Missing or inconsistent snapshots
  and incomplete four-transaction source groups are flagged; report totals
  remain based only on unique stored contribution transactions.
- Historical establishment assignment uses the member's currently registered
  `establishment_id`; establishment transfer history is not stored, so this
  report cannot attribute prior periods using historical affiliation.
- `tests/test_establishment_remittance_summary.py` covers multiple members
  and source records, separate contribution types, period totals, BR-08
  separation, empty periods, unknown establishments, incomplete source and
  snapshot state, Decimal precision, CSV trace details, and read-only
  behavior.
- The BR-09/BR-12 implementation and tests are present. Monthly Basic + DA
  records are retained by source contribution record ID; identical
  source-row retries are idempotent, conflicting reuse of a source ID is
  rejected, and distinct rows for the same member/month remain detectable.
  An optional correction link is audit metadata only; differing wage amounts
  are not   automatically selected or summed.
- The repository and services use synchronous calls and replace an in-memory
  state object without locking. The provisional command-file workflow is
  wired into `main.py` and processes rows sequentially with a single writer.
  Concurrent repository updates or simultaneous
  withdrawal/contribution/interest requests are not supported.
- `src/models/withdrawal_claim.py` — stable claim identity, member, type,
  claim date, requested amount, and relevant claim inputs.
- `src/models/withdrawal_assessment.py` — eligibility result, calculation
  basis, permitted ceiling, available balance, approved amount, and audit
  references.
- `src/services/withdrawal_eligibility_service.py` — eligibility checks and
  category ceilings; no ledger writes.
- `src/services/withdrawal_service.py` — available-balance checks, BR-12
  debit allocation, claim idempotency, snapshot rebuilding, and atomic
  commit.
- `src/services/withdrawal_workflow.py` — sequentially processes claims
  against a copied ledger repository, allowing earlier staged paid claims to
  affect later lifetime-limit checks. It replaces live state only after every
  request succeeds; an all-idempotent retry leaves the original state object
  unchanged. This is batch orchestration, not a new EPF rule, and it retains
  the sequential, single-writer assumption.
- `tests/test_withdrawal_eligibility_service.py` and
  `tests/test_withdrawal_service.py` — category rules and boundaries,
  incomplete history, lifetime counts, excess-request rejection, employee-
  first allocation, EPS exclusion, failed-claim state preservation,
  idempotent and conflicting retries, atomic state replacement, withdrawal-
  month snapshot effects, BR-06 recalculation conflicts, and BR-07
  interaction.
- `tests/test_withdrawal_workflow.py` — multi-member batch processing,
  employee-first allocation including VPF, EPS exclusion, lifetime-limit
  rejection, idempotent/conflicting retries, rollback, and preservation of
  unrelated state.

The marriage/education attributable-interest ceiling formula and the
February 29 anniversary interpretation remain open for instructor
confirmation. Passing tests verify implemented behavior; they do not resolve
these outstanding assignment interpretations.

## Provisional command processing

- `src/services/command_processor.py` and `src/main.py` provide a
  project-defined sequential CSV command interface until the instructor's
  official command syntax and sample files arrive. The implementation is
  explicitly provisional and reuses the existing registration, contribution,
  interest, remittance, withdrawal, and report services rather than
  duplicating their calculations.
- The command processor validates the full command file's supported columns,
  required arguments, value formats, and safe input/output paths before
  dispatch. Commands then execute in row order against one shared
  `ApplicationState`. Existing workflow-level staging and idempotency
  contracts remain authoritative. The command file as a whole is not an
  atomic transaction: a later execution error does not roll back earlier
  successful commands.
- `data/` and `outputs/` are the permitted input and report roots; report
  subdirectories must exist. CLI status is 0 for success and 2 for input or
  command failure. Errors are reported to the console; no error CSV is
  generated.
- Repositories are in-memory and discarded at process exit. No persistence
  across independent CLI invocations is claimed. Processing remains
  sequential and single-writer.
- The `annual_interest` command may accept explicitly supplied
  `initial_balances` in provisional `UAN:LEDGER=decimal` form. These values
  are an explicit input path for missing starting history, not defaults; the
  command must not infer them. Annual-interest state is staged and unchanged
  retries preserve the live repository object.
- The provisional operation names are `register`, `process_ecr`,
  `annual_interest`, `taxable_interest`, `remittance_charge`, `withdrawal`,
  `passbook`, and `establishment_summary`. Official command names, field
  names, input/output paths, and whole-file transaction expectations remain
  open for instructor confirmation. The official command contract may require
  adaptation when received.

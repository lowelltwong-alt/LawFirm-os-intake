# Living budget: independent review findings and the passive learning loop

Status: candidate, synthetic-only. Not canon, not calibrated, not legal advice.
Builds on `docs/living-budget-mvp.md`. Reviewed code: `living_budget.py` and
`living_budget_extraction.py` as of commit `1ba3023`.

## 1. Review findings in the engine (all ten fixed in commit `e9a2177`)

The table records what the review measured on the engine as of `1ba3023`. All ten
were fixed in `e9a2177`, and `tests/test_living_budget_review_regressions.py` holds
one passing regression test per finding. The dollar figures in the table are from
the old engine and are kept as the record of each defect; they no longer reproduce.

One limit remains open: two evidence findings with different ids that describe the
same underlying fact still multiply as independent likelihood ratios. De-duplication
is by finding id only.

| Id | Finding | Measured on the synthetic timeline |
|---|---|---|
| M1 | Common random numbers break when a fixed driver becomes ranged or a driver is added | 1e-6 change to an unrelated driver moves expected cost 1.2% |
| M2 | Actuals replace the whole stage forecast, so a part-billed stage lowers the budget | $5,000 billed on depositions drops expected cost $38,828 |
| M3 | Spent money is missing from paths that exclude the stage; passed paths keep probability | early resolution totals $59,900 after $150,000 of discovery; day-210 expected cost understated $32,393 |
| M4 | Same evidence finding counted twice; likelihood ratios multiplied as independent, unbounded | liability 0.42 to 0.63 on a duplicate |
| M5 | Collective tiers are cliffs | 49 to 50 opt-ins adds $60,265 (16%) |
| M6 | Claims can be added, never removed | a dismissed collective claim cannot lower the budget |
| M7 | Only counts vary; task hours have no error term | 1,001 of 4,000 draws are exactly $34,170; P10 is a constant |
| M8 | Title VII damages computed below the 15-employee coverage threshold | back and front pay awarded at headcount 10 |
| X1 | Outcome model blocked on Title VII facts for a pure FLSA matter | collective with all wage inputs still `blocked_missing_facts` |
| X2 | Malformed model output raises `TypeError` in the engine | 3 of 6 real reader outputs crashed before validation |

## 2. Reader output is checked by code before it is priced

`living_budget_grounding.validate_extraction_grounding` runs in front of
`build_matter_from_extraction`. It rejects a value when the evidence ref does not
resolve, the quote is not verbatim, a `stated` number does not appear in the source
text, or the value is not a finite number or a full range. Rejected facts become
`not_stated`, so the engine falls back to a labeled prior and asks a question. The
extraction contract has two further statuses: `derived` (must carry a `derivation`
showing its arithmetic, and is flagged for confirmation) and `conflicting` (documents
disagree, becomes a question). `build_grounded_matter` is the one call that checks
and then prices; the learning demo and the editor command both use it, so the engine
never sees an unchecked extraction on those paths.

Without gold, the validator catches the fabricated headcount of 600 in
`le-intake-extraction.pred-overconfident.json` because 600 is not in the cited
paragraph. The gold file's two computed values (monthly pay from an annual salary,
and a mitigation fraction) are now labeled `derived` and come back as confirmation
questions.

## 3. Passive learning loop

```mermaid
flowchart TD
    A[Matter number assigned] --> B[Automated draft<br/>version 0]
    B --> C[Attorney edits in the web editor<br/>or in the Excel export]
    C --> D[Server diffs the save against the last version<br/>new hash-chained version]
    D --> E[Likely cause inferred from the numbers]
    E --> F{Large, unusual, or overrides<br/>a document-supported value?}
    F -- no --> C
    F -- yes, and under the cap --> G[One optional question]
    G --> C
    C --> H[Matter closes<br/>LEDES 1998B billing file]
    H --> I[Close-out attribution<br/>path, scope, volume, rate, efficiency, expenses]
    I --> J[Calibration overlay<br/>hours factors, path odds, driver ranges<br/>leave-one-out backtest]
    J --> K{Enough matters and<br/>backtest improved?}
    K -- no --> L[Candidate kept, not applied]
    K -- yes --> M[Pricing owner approves the new version]
    M --> B
```

- **Versions.** `BudgetVersionStore` appends every save to `budget_versions.jsonl`.
  Version 0 is the automated draft. Each record carries the parent hash, so history
  cannot be rewritten unnoticed. A matter can have any number of revisions.
- **Capture.** The editor sends the grid; the server computes the diff. Attorneys log
  nothing. `attribute_edits` labels each change: `driver_count_changed`,
  `implied_count_changed`, `task_hours_changed`, `staffing_mix_changed`,
  `task_removed`, `expense_changed`, `uniform_scaling`, `rate_changed`.
- **Questions.** `select_why_prompts` asks at most one optional question per save and
  three per matter, only for an edit of at least 10% of the budget and $5,000, an
  override of a document-supported value, or an edit far outside that line's history.
- **Actuals.** `parse_ledes1998b` reads the e-billing file by UTBMS task code and
  timekeeper role. It is a file reader, not a connector.
- **Attribution.** `attribute_close_variance` re-prices the draft one change at a time
  (path, claims, counts) and then compares with billing (rate, efficiency, expenses).
  The effects sum to actual minus draft exactly. It also scores the draft on the
  stages actually reached, and records whether the attorney's edits moved each task
  code toward or away from the bill.
- **Calibration.** `calibrate` fits shrunk hours factors per task code, path odds per
  case type, and driver ranges, and backtests them leave-one-out. The result is a
  candidate overlay. `apply_overlay` returns a new template and refuses an overlay
  that has not passed its gate.

### Why calibration is gated rather than automatic

`AGENTS.md` forbids silently learning from corrections or mutating profiles. Capture,
attribution, fitting, and backtesting run with no human. Making a fitted overlay the
default for new drafts is the one step that needs a pricing owner, and it is one
approval per overlay version, not per matter or per edit.

## 4. Demo and editor

```bash
python -m lawfirm_os_intake living-budget-learning-demo --out-dir .lawfirm-os-intake/living-budget-learning
python -m lawfirm_os_intake living-budget-editor --run-dir .lawfirm-os-intake/living-budget-editor
```

The demo scenario hides a known error in the synthetic template (depositions take
1.3 times the template hours, written discovery 0.8, dispositive motions 1.15). After
120 simulated closed matters the overlay recovers 1.30, 0.79, and 1.10, and backtest
error falls from 6.4% to 4.4%.

The demo also shows the limit of calibration: most single-number misses come from
which path the matter takes, not from hours. Score a budget on the stages reached,
and budget by phase.

## 5. Billing integration needed for real use (not built)

1. A scheduled export of time and expense lines per matter with UTBMS task code,
   timekeeper class, hours, and billed amount. LEDES 1998B is the lowest-effort feed
   because the billing system already produces it for e-billing clients. The parser
   here must be checked against a real export before use.
2. A matter key shared by intake and billing.
3. Worked versus billed amounts (write-downs) as separate fields, since LEDES carries
   billed amounts only.
4. A matter-closed signal and the resolution stage.
5. An approved real-data program. Until then everything stays synthetic.

## 6. Decision trace

- Separate modules, no edits to `living_budget.py`, so the engine thread's work does
  not conflict. Findings are delivered as tests, not as competing patches.
- Standard-library HTTP server and one static page instead of extending the React
  app, so the editor runs with no build step. Moving the grid into
  `apps/legal-intake-budget` later changes the client only; the save contract stays.
- Multiplicative hours factors with shrinkage instead of a learned model: with tens of
  matters per code a shrunk mean is the most that the data supports, and each factor
  is explainable. Gradient boosting has explicit entry criteria in the review doc.
- Rejected: learning from attorney edits alone (edits can be wrong; the close record
  measures whether they helped); asking a reason on every edit; auto-applying
  overlays.

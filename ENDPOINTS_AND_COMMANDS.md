# Endpoints and Commands

There are no network endpoints in the starter.

## CLI

### Intake preflight

```bash
python -m lawfirm_os_intake preflight \
  --input examples/synthetic/inbound/carrier-assignment-medmal.json \
  --practice-profile context/synthetic-profiles/insurance-defense.yaml \
  --out-dir .lawfirm-os-intake/runs
```

### Build budget after human confirmation

```bash
python -m lawfirm_os_intake build-budget \
  --preflight-packet PATH/TO/intake_preflight_packet.json \
  --confirmation PATH/TO/human_confirmation.json \
  --practice-profile context/synthetic-profiles/insurance-defense.yaml \
  --labor-employment-budget-fact-report PATH/TO/labor_employment_budget_fact_audit_report.json \
  --out-dir .lawfirm-os-intake/budget
```

`--labor-employment-budget-fact-report` is optional. When supplied, critical
L&E fact gaps fail the budget precondition gate before conflict seed or budget
proposal output. Non-critical L&E review gaps pass through as supported budget
unknowns for human review.

### Complete synthetic demo

```bash
bash scripts/smoke_demo.sh
```

### Build read-only UI review manifest

```bash
python -m lawfirm_os_intake build-ui-review-manifest \
  --run-root .lawfirm-os-intake/smoke \
  --out .lawfirm-os-intake/smoke/ui_review_manifest.json
```

This writes a local manifest for `apps/legal-intake-budget/` from existing run
and QA artifacts, including budget coherence, fixture-depth, calibration,
labor/employment QA matrix, L&E fixture family pack, pytest, and smoke evidence.
Missing calibration, L&E matrix, L&E pack, or other required QA evidence remains
visible as blocked or pending review. The command does not run a server, call
connectors, mutate fixtures, write Lake/SQLite records, submit budgets, or open
matters.

### Build synthetic QA bundle

```bash
python -m lawfirm_os_intake build-synthetic-qa-bundle \
  --run-root .lawfirm-os-intake/smoke \
  --out-dir .lawfirm-os-intake/smoke/quality \
  --fixture-depth-manifest examples/synthetic/fixture-expansion/remaining-roadmap-holdouts.json \
  --repo-root . \
  --ui-manifest-out .lawfirm-os-intake/smoke/ui_review_manifest.json
```

This writes `synthetic_qa_bundle_report.json` plus Markdown notes under the run
quality directory, copies or generates the fixture-depth report when requested,
and refreshes the read-only UI manifest. Required artifacts include budget
coherence, synthetic fixture depth, budget calibration readiness, the
labor/employment QA matrix, and the L&E fixture family pack. A blocked bundle is
valid QA evidence when calibration readiness, L&E matrix, or L&E pack evidence is
missing or blocked; it is not authorization to mutate fixtures, apply
calibration, write Lake/SQLite records, submit budgets, open matters, or create
external writes.

### Build budget calibration starter pack

```bash
python -m lawfirm_os_intake build-budget-calibration-starter-pack \
  --corpus-root examples/synthetic \
  --repo-root . \
  --out-dir .lawfirm-os-intake/smoke/quality/calibration-starter \
  --reviewed-at 2026-07-02T00:00:00Z
```

This runs a small deterministic synthetic replay chain from the calibration
corpus through replay execution, replay review packet, synthetic QA review
outcome, fixture-binding candidates, fixture-binding handoff, and calibration
readiness. It writes `budget_calibration_starter_pack_report.json` and
`budget_calibration_readiness_report.json`. The synthetic QA review outcome is a
fixture for exercising the chain, not production human approval, and the command
does not apply calibration, mutate fixtures, write Lake/SQLite records, submit
budgets, open matters, or perform external writes.

### Build labor/employment QA matrix

```bash
python -m lawfirm_os_intake build-labor-employment-qa-matrix \
  --repo-root . \
  --out-dir .lawfirm-os-intake/smoke/quality/le-qa-matrix
```

This runs the synthetic L&E budget fact audit against the starter
critical-fact-gap manifest and the ready-critical-facts manifest, then writes
`labor_employment_qa_matrix_report.json` and Markdown notes. The matrix proves
two budget gates deterministically: critical fact gaps block amount-budget
output before proposal generation, and source-bound critical facts still remain
range/hours-only until human review. It is candidate-only QA evidence for the
synthetic bundle and read-only UI. It does not promote role taxonomies, write
Lake/SQLite records, submit budgets, open matters, or authorize learning.

### Audit labor/employment fixture family pack

```bash
python -m lawfirm_os_intake audit-labor-employment-fixture-family-pack \
  --pack examples/synthetic/labor-employment/labor-employment-budget-fixture-family-pack.json \
  --fact-needs config/labor-employment-budget-fact-needs.yaml \
  --out-dir .lawfirm-os-intake/smoke/quality/le-fixture-family-pack
```

This writes `labor_employment_fixture_family_pack_report.json` and Markdown
notes. The audit validates the spec-only synthetic L&E fixture family pack:
eight families, four variants per family, configured fact-needs coverage,
budget-driver dimension coverage, blocked critical-fact cases, range-only cases,
adversarial holdout exclusion, and no-write/no-calibration boundaries. It does
not generate runtime fixtures, ingest public records, mutate fixture files,
write Lake/SQLite records, submit budgets, open matters, or authorize learning.

### Audit budget benchmark replay

```bash
python -m lawfirm_os_intake audit-benchmark-replay \
  --budget-proposal PATH/TO/legal_budget_proposal.json \
  --benchmark-snapshot examples/synthetic/benchmarks/synthetic-rate-benchmark-snapshot.json \
  --out-dir .lawfirm-os-intake/benchmark-replay \
  --as-of-date 2026-07-06
```

This writes `benchmark_replay_report.json` and
`benchmark_replay_report.md`. The audit validates a pinned candidate benchmark
snapshot and a serialized budget proposal, proves priced budget lines trace to
authorized synthetic/profile rate sources, and treats benchmark cells as
reviewed context only. Missing, rejected, malformed, stale low-grade, or
carrier-panel-like cells cannot authorize rates; hours-only budgets stay
hours-only. It does not retrieve public rate data, ingest real negotiated
rates, submit budgets, open matters, write Lake/SQLite records, perform
external writes, or authorize calibration.

### Audit Rust tool ladder

```bash
python -m lawfirm_os_intake audit-rust-tool-ladder \
  --ladder config/rust-tool-ladder.json \
  --repo-root . \
  --out-dir .lawfirm-os-intake/rust-tool-ladder
```

This writes `rust_tool_ladder_audit_report.json` and
`rust_tool_ladder_audit_report.md`. The audit checks the local candidate Rust
tool ladder against the Rust transition policy, records each Rust leaf tool's
stage, stage ceiling, review date, wrapper/CLI/test refs, and fail-closed gate
evidence, and blocks any Rust tool that tries to exceed its ceiling, enter
forbidden semantic/budget scope, or move into audit/co-sign/authoritative stages
without parity and adjudication evidence. It does not compile or run Rust,
replace the Python oracle, create adapters, write Lake/SQLite records, submit
budgets, open matters, perform external writes, or promote canon.

### Validation runtime policy

```bash
python scripts/run_full_pytest.py
python scripts/run_validation_suite.py
```

`config/validation-runtime-policy.yaml` declares the minimum local ceilings for
heavy validation commands. Full and focused pytest runs use the wrapper above
and require a 3600 second ceiling. Direct pytest invocation is blocked so a run
cannot silently inherit a shorter ceiling. Smoke runs also require a 3600 second
ceiling. Schema export, repo validation, and ruff checks require at least 180
seconds. The full validation-suite runner applies those policy ceilings to repo
validation, schema export, lint, full pytest, smoke, and final repo validation.

### Replay a living budget (synthetic)

```bash
python -m lawfirm_os_intake living-budget-replay \
  --out-dir .lawfirm-os-intake/living-budget
```

Replays a synthetic L&E matter timeline, re-prices the budget and the outcome model
after each document event, and marks each re-forecast `proposed_for_human_review`
or `logged_not_material`. Writes `living_budget_reforecast_report.json` and `.md`.
It does not adopt budgets, submit to carriers, write Lake/SQLite records, or call
models. See `docs/living-budget-mvp.md`.

### Capture attorney budget edits from workbooks (synthetic)

```bash
python -m lawfirm_os_intake capture-budget-edit --matter-ref M \
  --auto-draft auto.xlsx --attorney-edited edited.xlsx \
  [--actuals actuals.xlsx --matter-closed] --out-dir .lawfirm-os-intake/budget-versions
```

Diffs the attorney-edited UTBMS budget form against the auto-draft, infers candidate
reasons, and (with actuals) scores which version was closer and which codes missed
tolerance. Writes `budget_version_record.json` and `.md`. No attorney reason form, no
template mutation, no Lake/SQLite write, no silent learning.

### Score a living-budget extraction (synthetic)

```bash
python -m lawfirm_os_intake living-budget-extraction-eval \
  --gold PATH/TO/gold.json --prediction PATH/TO/prediction.json \
  --out-dir .lawfirm-os-intake/living-budget-eval
```

Scores a typed budget-field extraction (case archetype, modifiers, facts with evidence
refs) against reviewed synthetic gold and prices both through the living-budget
engine. Ungrounded values are rejected; missing outcome facts block the outcome model.
Writes `living_budget_extraction_eval_report.json` and `.md`. No model calls or writes.

### Run the living-budget learning loop (synthetic)

```bash
python -m lawfirm_os_intake living-budget-learning-demo \
  --out-dir .lawfirm-os-intake/living-budget-learning
```

The extraction is checked against its source documents (`--documents`) before it is
priced. Automated draft, attorney edits captured as hash-chained versions, a synthetic LEDES
1998B billing file at close, miss attribution (path, scope, volume, rate, efficiency,
expenses), and a candidate calibration overlay with a leave-one-out backtest. Writes
`living_budget_learning_report.json` and `.md`, `budget_versions.jsonl`, and
`budget_why_answers.jsonl` in the run directory. No model calls, no connector, and no
template or catalog file is changed. See `docs/living-budget-review-and-learning-loop.md`.

### Open the living-budget editor (synthetic, loopback only)

```bash
python -m lawfirm_os_intake living-budget-editor \
  --run-dir .lawfirm-os-intake/living-budget-editor --port 8765
```

Serves one page on `127.0.0.1`. Every save becomes a new budget version in the run
directory; the server infers what changed. `GET /export.xlsx` downloads the current
version as Excel. Nothing is adopted or submitted.

### Audit labor/employment budget fact gaps

```bash
python -m lawfirm_os_intake audit-labor-employment-budget-facts \
  --repo-root . \
  --manifest examples/synthetic/courtlistener-derived/labor-employment-dataset-manifest.json \
  --out-dir .lawfirm-os-intake/le-budget-facts
```

This writes `labor_employment_budget_fact_audit_report.json` and
`labor_employment_budget_fact_audit_report.md`. The command checks candidate
source-bound coverage for labor/employment budget facts: employee/employer
identity, payer/client posture, supervisors or individual defendants,
joint-employer or affiliate structure, claims, class/collective posture,
timeline, damages, ESI/custodians, depositions, experts/vendors, policy
documents, and carrier/rate guideline context. Critical missing or
human-review-only facts keep the budget readiness state at
`blocked_missing_critical_facts`. It does not output a budget amount, approve or
submit a budget, clear conflicts, open a matter, write Lake/SQLite records,
perform external writes, or learn from corrections.

### Audit ignored public-data cache

```bash
python -m lawfirm_os_intake audit-public-data-cache \
  --repo-root . \
  --cache-root .lawfirm-os-intake/public-data-cache \
  --out-dir .lawfirm-os-intake/public-data-cache-audit
```

This writes `public_data_cache_audit_report.json` and
`public_data_cache_audit_report.md`. The command validates
`public_data_cache_manifest.json`, checks that each source is cataloged in
`examples/public/catalog.yaml`, verifies each cached file's SHA-256 digest and
byte count, and blocks samples that resolve into tracked repo payload paths. A
passing report is only ready for human public-data cache review. It does not
ingest public records into runtime, create fixtures, authorize adapters, write
Lake/SQLite records, perform external writes, or permit public data as intake
input.

### Record append-only human budget review changes

```bash
python -m lawfirm_os_intake record-budget-review \
  --budget PATH/TO/legal_budget_proposal.json \
  --review examples/synthetic/budget-review/medmal-human-budget-review-change.json \
  --out-dir .lawfirm-os-intake/budget-review
```

This writes `budget_review_change_record.json`,
`budget_revision_history.jsonl`, `budget_revision_report.json`,
`budget_revision_report.md`, and
`budget_revision_exception_lake_candidates.jsonl`. The command records human
budget changes as candidate append-only evidence, calculates phase/code deltas,
and emits a dry-run `budget_human_change_recorded` Lake candidate. It does not
mutate the original budget, write a superseding budget, authorize submission,
write billing, write SQLite, or admit Lake records.

### Compare budget to synthetic actual costs

```bash
python -m lawfirm_os_intake compare-budget-actuals \
  --budget PATH/TO/legal_budget_proposal.json \
  --actuals examples/synthetic/actuals/medmal-phase-code-actuals.json \
  --budget-revision-report .lawfirm-os-intake/budget-review/budget_revision_report.json \
  --out-dir .lawfirm-os-intake/budget-actuals
```

This writes `budget_actual_comparison_report.json`,
`budget_actual_comparison_report.md`, and
`budget_actual_variance_candidates.jsonl`. The command compares original or
human-revised candidate budgets to governed synthetic actuals by phase and UTBMS
code, flags zero-budget/positive-actual rows as over-threshold, and emits dry-run
variance candidates. It performs no billing connector read or write and does not
silently learn from variance.

### Build budget actual variance owner adoption packets

```bash
python -m lawfirm_os_intake build-budget-actual-variance-owner-adoption \
  --budget-actual-comparison-report .lawfirm-os-intake/budget-actuals/budget_actual_comparison_report.json \
  --budget-actual-variance-ledger-report .lawfirm-os-intake/budget-actuals/budget_actual_variance_ledger_report.json \
  --out-dir .lawfirm-os-intake/budget-actual-variance-owner-adoption
```

This writes `budget_actual_variance_owner_adoption_report.json`,
`budget_actual_variance_owner_adoption_report.md`,
`budget_actual_variance_owner_adoption_packets.jsonl`, and owner-specific
JSON/Markdown packets under `budget_actual_variance_owner_packets/`. The packets
route candidate actual-variance labels to Semantic Substrate, governed
billing-actuals workflow work to Orchestrator, and append-only admission,
idempotency, hash, and SQLite-owner work to Exception Lake. Intake does not
read or write billing systems, create issues or PRs, write sibling repos, promote
canon, admit Lake/SQLite records, mutate budgets, profiles, templates, or
guidelines, or apply learning.

### Capture synthetic carrier rejection responses

```bash
python -m lawfirm_os_intake capture-carrier-rejections \
  --budget PATH/TO/legal_budget_proposal.json \
  --source-bundle examples/synthetic/carrier-rejections/duplicate-missing-unlinked-appeal.json \
  --out-dir .lawfirm-os-intake/carrier-rejections
```

This writes `carrier_rejection_reconciliation_report.json`,
`carrier_rejection_remediation_cases.json`, and
`carrier_rejection_exception_lake_candidates.jsonl`. The command reconciles
synthetic expected responses against captured notices, classifies local candidate
labels deterministically, collapses duplicate notices by idempotency key, and
keeps all Lake records dry-run only.

### Review synthetic carrier rejection remediation cases

```bash
python -m lawfirm_os_intake review-carrier-rejections \
  --reconciliation-report .lawfirm-os-intake/carrier-rejections/carrier_rejection_reconciliation_report.json \
  --out-dir .lawfirm-os-intake/carrier-rejection-review
```

This writes `carrier_rejection_review_packet.json`,
`carrier_rejection_review_notes.md`, and
`carrier_rejection_review_decision_template.json`. The packet gives each
remediation case a recommended human review action, explains why, surfaces
red-team checks, and preserves the no-Lake-write, no-external-submission, and
no-silent-learning boundaries.

### Propose carrier rejection learning candidates

```bash
python -m lawfirm_os_intake propose-carrier-rejection-learning \
  --review-packet .lawfirm-os-intake/carrier-rejection-review/carrier_rejection_review_packet.json \
  --out-dir .lawfirm-os-intake/carrier-rejection-learning
```

This writes `carrier_rejection_learning_report.json` and
`carrier_rejection_learning_report.md`. The report groups reviewed rejection
pressure into candidate learning proposals for guideline, budget-driver,
template, narrative, preapproval, parser, reconciliation, SLA, validation, and
appeal-outcome loops. Every proposal remains blocked until human-reviewed outcome
evidence exists, and the command performs no profile, template, connector, Lake,
or external mutation.

### Review aggregate learning gate candidates

```bash
python -m lawfirm_os_intake review-learning-gate \
  --carrier-learning-report .lawfirm-os-intake/carrier-rejection-learning/carrier_rejection_learning_report.json \
  --budget-revision-report .lawfirm-os-intake/budget-review/budget_revision_report.json \
  --budget-actual-comparison-report .lawfirm-os-intake/budget-actuals/budget_actual_comparison_report.json \
  --lesson-disclosure-gate-request PATH/source-record-bound-qrd-gate-request.json \
  --chinese-wall-gate-request PATH/source-record-bound-chw-gate-request.json \
  --out-dir .lawfirm-os-intake/reviewed-learning-gate
```

The two proof-request options are repeatable and may contain one JSON object or
an object list. Carrier learning remains failed unless every proposal is
covered by both request classes, and every individual proof still passes its
own deterministic rebuild. Proof files and approval-shaped identifiers do not
grant lesson-firing, conflicts, publication, or promotion authority.

This writes `reviewed_learning_gate_report.json`,
`reviewed_learning_gate_report.md`, and
`reviewed_learning_gate_candidates.jsonl`. The report aggregates carrier
rejection learning proposals, human budget-revision deltas, and budget actual
variance drivers into one candidate learning gate. Every candidate remains
blocked until human-reviewed outcome evidence, append-only evidence recording,
synthetic fixture updates, shadow evals, and owning-repo review exist. The
command performs no profile, template, connector, budget, guideline, Lake,
SQLite, or external mutation.

### Audit learning promotion readiness

```bash
python -m lawfirm_os_intake audit-learning-promotion-readiness \
  --reviewed-learning-gate-report .lawfirm-os-intake/reviewed-learning-gate/reviewed_learning_gate_report.json \
  --out-dir .lawfirm-os-intake/learning-promotion-readiness
```

This writes `learning_shadow_eval_plan.json`,
`learning_shadow_eval_plan.md`, `learning_promotion_readiness_report.json`, and
`learning_promotion_readiness_report.md`. The audit builds one shadow-eval case
per reviewed-learning candidate and blocks promotion until proposed change
artifacts, synthetic fixture updates, shadow eval results, regression checks, and
owning-repo review exist. It does not apply proposed changes, mutate baselines,
authorize promotion, write Lake/SQLite records, or perform external writes.

### Draft learning proposed-change artifacts

```bash
python -m lawfirm_os_intake draft-learning-proposed-changes \
  --shadow-eval-plan .lawfirm-os-intake/learning-promotion-readiness/learning_shadow_eval_plan.json \
  --promotion-readiness-report .lawfirm-os-intake/learning-promotion-readiness/learning_promotion_readiness_report.json \
  --out-dir .lawfirm-os-intake/learning-proposed-changes
```

This writes `learning_proposed_change_set.json`,
`learning_proposed_change_set.md`, and `learning_proposed_changes.jsonl`. Each
draft change names the target learning loop, owning repo, proposed behavior,
recommendation, recommendation rationale, red-team objections, required fixture
updates, eval suites, regression guardrails, and next gates. These are reviewer
notes and shadow-eval inputs only; the command applies no changes, authorizes no
promotion, writes no Lake/SQLite records, and performs no external writes.

### Record learning shadow-eval fixture evidence

```bash
python -m lawfirm_os_intake record-learning-shadow-eval-fixture-results \
  --proposed-change-set .lawfirm-os-intake/learning-proposed-changes/learning_proposed_change_set.json \
  --review .lawfirm-os-intake/learning-shadow-eval-fixture-review/review.json \
  --out-dir .lawfirm-os-intake/learning-shadow-eval-fixture-evidence
```

This writes `learning_shadow_eval_fixture_evidence_report.json`,
`learning_shadow_eval_fixture_evidence_report.md`, a normalized
`learning_shadow_eval_fixture_review_record.json`, per-fixture JSON files under
`learning_shadow_eval_fixture_results/`, and
`learning_shadow_eval_fixture_results.jsonl`. The command binds reviewer
decisions to the live proposed-change IDs, fails closed on ID/candidate
mismatches, records partial evidence when some proposed changes are missing, and
keeps all no-mutation/no-promotion/no-Lake-write boundaries intact.

### Run learning shadow eval

```bash
python -m lawfirm_os_intake run-learning-shadow-eval \
  --proposed-change-set .lawfirm-os-intake/learning-proposed-changes/learning_proposed_change_set.json \
  --fixture-result-report .lawfirm-os-intake/learning-shadow-eval-fixture-evidence/learning_shadow_eval_fixture_evidence_report.json \
  --out-dir .lawfirm-os-intake/learning-shadow-eval
```

This writes `learning_shadow_eval_result_report.json`,
`learning_shadow_eval_result_report.md`, and
`learning_shadow_eval_results.jsonl`. The harness checks that every proposed
change has synthetic fixture result evidence, required eval suites, regression
guardrails, red-team notes, and no-mutation/no-promotion boundaries. Fixture
evidence may come from individual `--fixture-result` files or reviewed
`--fixture-result-report` artifacts. Missing fixture evidence blocks; failed eval
or guardrail evidence fails; passing results still require human shadow-eval
review and owning-repo promotion review. The command applies no proposed changes,
mutates no baselines, writes no Lake/SQLite records, and performs no external
writes.

### Build budget fixture-binding handoff

```bash
python -m lawfirm_os_intake build-budget-fixture-binding-handoff \
  --fixture-binding-candidate-report .lawfirm-os-intake/budget-fixture-bindings/budget_fixture_binding_candidate_report.json \
  --out-dir .lawfirm-os-intake/budget-fixture-binding-handoff
```

This writes `budget_fixture_binding_handoff_report.json`,
`budget_fixture_binding_handoff_report.md`, and
`budget_fixture_binding_handoff_items.jsonl`. The handoff tells the human
reviewer which approved synthetic replay outputs are ready for a separate
fixture-update PR and which candidates remain blocked, with why-notes,
recommended owner actions, and red-team objections. It does not update fixture
files, create a PR, apply learning, mutate profiles/templates/guidelines, write
Lake/SQLite records, or perform external writes.

### Audit budget calibration readiness

```bash
python -m lawfirm_os_intake audit-budget-calibration-readiness \
  --corpus-report .lawfirm-os-intake/budget-corpus/budget_calibration_corpus_report.json \
  --replay-plan .lawfirm-os-intake/budget-replay-plan/budget_corpus_replay_plan.json \
  --replay-execution-report .lawfirm-os-intake/budget-replay-execution/budget_corpus_replay_execution_report.json \
  --replay-review-packet .lawfirm-os-intake/budget-replay-review/budget_corpus_replay_review_packet.json \
  --replay-review-outcome-report .lawfirm-os-intake/budget-replay-review-outcome/budget_corpus_replay_review_outcome_report.json \
  --fixture-binding-candidate-report .lawfirm-os-intake/budget-fixture-bindings/budget_fixture_binding_candidate_report.json \
  --fixture-binding-handoff-report .lawfirm-os-intake/budget-fixture-binding-handoff/budget_fixture_binding_handoff_report.json \
  --out-dir .lawfirm-os-intake/budget-calibration-readiness
```

This writes `budget_calibration_readiness_report.json` and
`budget_calibration_readiness_report.md`. The audit checks that the corpus,
replay plan, replay execution, human replay review packet, append-only review
outcome, fixture-binding candidate report, and fixture-binding handoff all line
up by ID and preserve no-mutation/no-write boundaries. A passing report means
ready for manual fixture-update review only. It does not update fixtures, create
a PR, apply learning, mutate profiles/templates/guidelines, write Lake/SQLite
records, or perform external writes.

### Record budget fixture update review

```bash
python -m lawfirm_os_intake record-budget-fixture-update-review \
  --calibration-readiness-report .lawfirm-os-intake/budget-calibration-readiness/budget_calibration_readiness_report.json \
  --review .lawfirm-os-intake/budget-fixture-update-review/fixture_update_review_decision.json \
  --out-dir .lawfirm-os-intake/budget-fixture-update-review
```

This writes `budget_fixture_update_review_record.json`,
`budget_fixture_update_review_history.jsonl`,
`budget_fixture_update_review_report.json`, and
`budget_fixture_update_review_report.md`. The review input must be a
human-authored decision JSON bound to the supplied readiness report; see
`examples/synthetic/fixture-update-review/medmal-fixture-update-review-accept.json`
for a synthetic shape example. Accepted decisions mean only that a separate
human-reviewed fixture-update PR is required if humans choose to update fixtures.
The command does not update fixtures, create a PR, apply calibration or learning,
mutate budgets/profiles/templates/guidelines, write Lake/SQLite records, or
perform external writes.

### Build budget fixture update PR package

```bash
python -m lawfirm_os_intake build-budget-fixture-update-pr-package \
  --fixture-update-review-report .lawfirm-os-intake/budget-fixture-update-review/budget_fixture_update_review_report.json \
  --out-dir .lawfirm-os-intake/budget-fixture-update-pr-package
```

This writes `budget_fixture_update_pr_package_report.json`,
`budget_fixture_update_pr_package_report.md`, and
`budget_fixture_update_pr_package_items.jsonl` when accepted review decisions
require manual package items. The package is a reviewer-ready instruction set
for a separate fixture-update PR; it does not edit fixtures, create a GitHub PR,
apply calibration or learning, mutate budgets/profiles/templates/guidelines,
write Lake/SQLite records, or perform external writes.

### Audit public source methodology

```bash
python -m lawfirm_os_intake audit-public-source-methodology \
  --repo-root . \
  --out-dir .lawfirm-os-intake/public-source-methodology
```

This writes `public_source_methodology_report.json` and
`public_source_methodology_report.md`. The audit checks that the planning-only
public source catalog covers the Phase 2 structural sources, every source has
methodology role, safe/prohibited uses, review gates, synthetic-conversion
rules, retention/privacy posture, and `adapter_status=not_authorized`, and that
the existing metadata-only public-data boundary still passes. A passing report
means ready for human public-source methodology review only; it does not ingest
public records, authorize adapters, write Lake/SQLite records, or permit runtime
public-data use.

### Plan public synthetic fixture conversion

```bash
python -m lawfirm_os_intake plan-public-synthetic-fixture-conversion \
  --methodology-report .lawfirm-os-intake/public-source-methodology/public_source_methodology_report.json \
  --out-dir .lawfirm-os-intake/public-synthetic-fixture-conversion
```

This writes `public_synthetic_fixture_conversion_plan.json`,
`public_synthetic_fixture_conversion_plan.md`, and
`public_synthetic_fixture_conversion_specs.jsonl`. The plan maps each reviewed
public methodology source to a target synthetic fixture family, allowed
structure-only inputs, forbidden real identity/payload inputs,
identity-replacement rules, synthetic gold checks, and red-team checks. It
blocks if the methodology report is not ready and never creates fixtures,
ingests public records, authorizes adapters, mutates fixture files, writes
Lake/SQLite records, or permits runtime public-data use.

### Review public synthetic fixture conversion

```bash
python -m lawfirm_os_intake review-public-synthetic-fixture-conversion \
  --conversion-plan .lawfirm-os-intake/public-synthetic-fixture-conversion/public_synthetic_fixture_conversion_plan.json \
  --out-dir .lawfirm-os-intake/public-synthetic-fixture-conversion-review
```

This writes `public_synthetic_fixture_conversion_review_packet.json`,
`public_synthetic_fixture_conversion_review_packet.md`, and
`public_synthetic_fixture_conversion_review_decision_template.json`. The packet
adds source-by-source recommendations, why-notes, required human decisions,
red-team notes, and append-only decision templates. It blocks if the conversion
plan is not ready and never approves fixture generation, creates fixture PRs,
ingests public records, authorizes adapters, mutates fixture files, writes
Lake/SQLite records, or applies learning.

### Record public synthetic fixture conversion review

```bash
python -m lawfirm_os_intake record-public-synthetic-fixture-conversion-review \
  --review-packet .lawfirm-os-intake/public-synthetic-fixture-conversion-review/public_synthetic_fixture_conversion_review_packet.json \
  --review .lawfirm-os-intake/public-synthetic-fixture-conversion-review/public_conversion_review_decision.json \
  --out-dir .lawfirm-os-intake/public-synthetic-fixture-conversion-review-outcome
```

This writes `public_synthetic_fixture_conversion_review_record.json`,
`public_synthetic_fixture_conversion_review_history.jsonl`,
`public_synthetic_fixture_conversion_review_outcome_report.json`, and
`public_synthetic_fixture_conversion_review_outcome_report.md`. The review input
must be a human-authored decision JSON bound to the supplied review packet,
source, conversion spec, and decision template. Approved decisions mean only
that a separate fixture-generation PR is required if humans choose to proceed.
The command does not create fixtures, create a PR, ingest public records,
authorize adapters, mutate fixture files, write Lake/SQLite records, or apply
learning.

### Build public synthetic fixture PR package

```bash
python -m lawfirm_os_intake build-public-synthetic-fixture-pr-package \
  --review-outcome-report .lawfirm-os-intake/public-synthetic-fixture-conversion-review-outcome/public_synthetic_fixture_conversion_review_outcome_report.json \
  --conversion-plan .lawfirm-os-intake/public-synthetic-fixture-conversion/public_synthetic_fixture_conversion_plan.json \
  --out-dir .lawfirm-os-intake/public-synthetic-fixture-pr-package
```

This writes `public_synthetic_fixture_pr_package_report.json`,
`public_synthetic_fixture_pr_package_report.md`, and
`public_synthetic_fixture_pr_package_items.jsonl` when an approved conversion
review outcome requires manual package items. The package is a reviewer-ready
instruction set for a separate fixture-generation PR. It preserves the
conversion spec's allowed structure inputs, forbidden inputs, identity
replacement rules, synthetic gold checks, red-team checks, and manual steps. It
does not edit fixtures, create a GitHub PR, ingest public records, authorize
adapters, write Lake/SQLite records, or apply learning.

### Build public methodology owner handoff

```bash
python -m lawfirm_os_intake build-public-methodology-owner-handoff \
  --methodology-report .lawfirm-os-intake/public-source-methodology/public_source_methodology_report.json \
  --conversion-plan .lawfirm-os-intake/public-synthetic-fixture-conversion/public_synthetic_fixture_conversion_plan.json \
  --conversion-review-packet .lawfirm-os-intake/public-synthetic-fixture-conversion-review/public_synthetic_fixture_conversion_review_packet.json \
  --out-dir .lawfirm-os-intake/public-methodology-owner-handoff
```

This writes `public_methodology_owner_handoff_report.json`,
`public_methodology_owner_handoff_report.md`,
`public_methodology_owner_handoff_packets.jsonl`, and one JSON/Markdown packet
per owner under `public_methodology_owner_packets/`. It routes the
public-methodology chain to Intake, Legal Knowledge Runtime, Semantic Substrate,
Orchestrator, and Exception Lake for manual review. It does not create issues,
open PRs, write sibling repos, promote canon, create fixtures, ingest public
records, authorize adapters, write Lake/SQLite records, or apply learning.

### Build learning owner handoffs

```bash
python -m lawfirm_os_intake build-learning-owner-handoffs \
  --shadow-eval-result-report .lawfirm-os-intake/learning-shadow-eval/learning_shadow_eval_result_report.json \
  --out-dir .lawfirm-os-intake/learning-owner-handoffs
```

This writes `learning_owner_handoff_report.json`,
`learning_owner_handoff_report.md`, `learning_owner_handoff_packages.jsonl`, and
one JSON/Markdown package per owning repo under `owner_handoffs/`. The handoff
separates passed, failed, and blocked candidates for each target owner. Passed
candidates are only ready for owner review, failed candidates must be declined or
repaired, and blocked candidates stay blocked pending evidence. The command
performs no promotion, implementation, Lake/SQLite write, sibling-repo write, or
external write.

### Audit budget lifecycle

```bash
python -m lawfirm_os_intake audit-budget-lifecycle \
  --budget-change-ledger-report .lawfirm-os-intake/budget-review/budget_change_ledger_report.json \
  --budget-actual-variance-ledger-report .lawfirm-os-intake/actuals/budget_actual_variance_ledger_report.json \
  --carrier-rejection-decision-ledger-report .lawfirm-os-intake/carrier-rejections/carrier_rejection_decision_ledger_report.json \
  --budget-event-lake-bundle-report .lawfirm-os-intake/budget-event-lake-bundle/budget_event_lake_admission_bundle_report.json \
  --out-dir .lawfirm-os-intake/budget-lifecycle-audit
```

This writes `budget_lifecycle_audit_report.json` and
`budget_lifecycle_audit_report.md`. The audit checks that the human budget
change, actual-variance, carrier-rejection, and Lake-bundle evidence streams
refer to the same budget and preflight chain, summarizes financial deltas,
lists pending human decisions and next actions, and preserves no connector,
Lake/SQLite, submission, mutation, sibling-repo write, or silent-learning
authority.

### Build budget human review packet

```bash
python -m lawfirm_os_intake build-budget-human-review-packet \
  --budget-lifecycle-audit-report .lawfirm-os-intake/budget-lifecycle-audit/budget_lifecycle_audit_report.json \
  --budget-revision-report .lawfirm-os-intake/budget-review/budget_revision_report.json \
  --budget-actual-comparison-report .lawfirm-os-intake/actuals/budget_actual_comparison_report.json \
  --carrier-rejection-review-packet .lawfirm-os-intake/carrier-rejection-review/carrier_rejection_review_packet.json \
  --carrier-rejection-learning-report .lawfirm-os-intake/carrier-rejection-learning/carrier_rejection_learning_report.json \
  --out-dir .lawfirm-os-intake/budget-human-review
```

This writes `budget_human_review_packet.json`,
`budget_human_review_packet.md`, and
`budget_human_review_decision_templates.json`. The packet consolidates budget
revision, actual variance, carrier rejection, appeal-result, Lake-handoff, and
learning-loop review pressure into recommendations with why-notes, red-team
notes, and append-only decision templates. It does not submit budgets or
appeals, write billing, admit Lake/SQLite records, mutate budgets, profiles,
templates, or guidelines, write sibling repos, promote canon, or apply learning.

### Record budget human review outcome

```bash
python -m lawfirm_os_intake record-budget-human-review-outcome \
  --budget-human-review-packet .lawfirm-os-intake/budget-human-review/budget_human_review_packet.json \
  --outcome .lawfirm-os-intake/budget-human-review-outcome/budget_human_review_outcome.json \
  --out-dir .lawfirm-os-intake/budget-human-review-outcome
```

This writes `budget_human_review_outcome_record.json`,
`budget_human_review_outcome_history.jsonl`,
`budget_human_review_outcome_report.json`, and Markdown notes. The outcome
record binds human decisions to packet templates, counts appeal/write-off/
correction/owner-routing/no-learning decisions, records required followups, and
emits candidate Lake event labels for owner review. It does not submit budgets
or appeals, write billing, admit Lake/SQLite records, mutate budgets, profiles,
templates, or guidelines, write sibling repos, promote canon, or apply learning.

### Build budget human review outcome owner adoption packets

```bash
python -m lawfirm_os_intake build-budget-human-review-outcome-owner-adoption \
  --budget-human-review-outcome-report .lawfirm-os-intake/budget-human-review-outcome/budget_human_review_outcome_report.json \
  --budget-human-review-outcome-record .lawfirm-os-intake/budget-human-review-outcome/budget_human_review_outcome_record.json \
  --out-dir .lawfirm-os-intake/budget-human-review-outcome-owner-adoption
```

This writes `budget_human_review_outcome_owner_adoption_report.json`,
`budget_human_review_outcome_owner_adoption_report.md`,
`budget_human_review_outcome_owner_adoption_packets.jsonl`, and owner-specific
JSON/Markdown packets under `budget_human_review_outcome_owner_packets/`. The
packets route human outcome labels to Semantic Substrate review, runtime
followups to Orchestrator review, and append-only admission/idempotency/hash
work to Exception Lake review. Intake does not create issues or PRs, write
sibling repos, promote canon, admit Lake/SQLite records, submit budgets or
appeals, mutate budgets, profiles, templates, or guidelines, or apply learning.

### Build budget lifecycle owner adoption packets

```bash
python -m lawfirm_os_intake build-budget-lifecycle-owner-adoption \
  --budget-lifecycle-audit-report .lawfirm-os-intake/budget-lifecycle-audit/budget_lifecycle_audit_report.json \
  --out-dir .lawfirm-os-intake/budget-lifecycle-owner-adoption
```

This writes `budget_lifecycle_owner_adoption_report.json`,
`budget_lifecycle_owner_adoption_report.md`,
`budget_lifecycle_owner_adoption_packets.jsonl`, and owner-specific
JSON/Markdown packets under `budget_lifecycle_owner_packets/`. The packets route
the lifecycle evidence to Semantic Substrate, Orchestrator, and Exception Lake
with owner actions, acceptance checks, candidate contract refs, and red-team
notes. Intake does not create issues, open PRs, write sibling repos, promote
canon, implement connectors, admit Lake records, write SQLite, submit budgets or
appeals, mutate budgets, or apply learning.

### Build Orchestrator owner-review request

```bash
python -m lawfirm_os_intake build-orchestrator-owner-review-request \
  --preflight-packet PATH/TO/intake_preflight_packet.json \
  --confirmation PATH/TO/human_confirmation.json \
  --budget PATH/TO/legal_budget_proposal.json \
  --budget-precondition-report PATH/TO/budget_precondition_report.json \
  --budget-actual-comparison-report PATH/TO/budget_actual_comparison_report.json \
  --carrier-rejection-decision-ledger-report PATH/TO/carrier_rejection_decision_ledger_report.json \
  --carrier-rejection-source-bundle examples/synthetic/carrier-rejections/duplicate-missing-unlinked-appeal.json \
  --lake-handoff-mode validate_only \
  --out-dir .lawfirm-os-intake/orchestrator-owner-review-request
```

This writes `orchestrator_owner_review_request.json` and
`orchestrator_owner_review_request.md` in the Orchestrator
`intake_owner_review_request.v0_1` input shape. The request preserves
source/segment refs, bare SHA-256 source hashes, human pause statuses, budget
preconditions, budget-to-actual rows, carrier rejection notices, appeal results,
and local Lake handoff mode for Orchestrator owner review. It does not call
Orchestrator, write sibling repos, submit budgets or appeals, admit
Lake/SQLite records, create route IDs, create event classes, or authorize
production connector use.

### Prove current cross-repo handoff

```bash
python -m lawfirm_os_intake prove-cross-repo-contract \
  --request PATH/TO/orchestrator_owner_review_request.json \
  --orchestrator-root PATH/TO/LawFirm-os-orchestrator \
  --exception-lake-root PATH/TO/LawFirm-os-exceptions-lake-runtime \
  --out-dir LOCAL/PROOF/OUTPUT
```

This requires clean owner worktrees and writes only below `--out-dir`. It runs
the merged Orchestrator owner-packet and Lake-review commands followed by the
Exception Lake candidate-packet validator. A successful report is still blocked
for owner review and proves no Lake/SQLite admission, connector call, external
submission, matter opening, or conflict clearance.

### Audit intake vertical readiness

```bash
python -m lawfirm_os_intake audit-intake-vertical-readiness \
  --owner-handoff-report .lawfirm-os-intake/learning-owner-handoffs/learning_owner_handoff_report.json \
  --budget-event-lake-bundle-report .lawfirm-os-intake/budget-event-lake-bundle/budget_event_lake_admission_bundle_report.json \
  --budget-calibration-readiness-report .lawfirm-os-intake/budget-calibration-readiness/budget_calibration_readiness_report.json \
  --budget-fixture-update-review-report .lawfirm-os-intake/budget-fixture-update-review/budget_fixture_update_review_report.json \
  --budget-fixture-update-pr-package-report .lawfirm-os-intake/budget-fixture-update-pr-package/budget_fixture_update_pr_package_report.json \
  --repo-root . \
  --out-dir .lawfirm-os-intake/intake-vertical-readiness-audit
```

This writes `intake_vertical_readiness_audit_report.json` and
`intake_vertical_readiness_audit_report.md`. The audit checks the local
intake-to-budget, carrier rejection, budget revision, actual-cost comparison,
actual-variance owner-adoption, budget lifecycle audit, budget lifecycle
owner-adoption, labor/employment budget fact-gap audit, reviewed learning,
shadow-eval, owner-handoff, promotion-package, and command surfaces, then
validates the generated learning artifact chain back through the
reviewed-learning gate, the generated budget-event Lake bundle, and the
calibration-readiness chain plus fixture-update review record and PR package. A
passing audit means the branch is ready for human PR review while external
adoption remains required. It does not mark the PR ready,
promote canon, write sibling repos, implement connectors, admit Lake records,
write SQLite, apply proposed changes, or perform silent learning.

### Build PR review checklist

```bash
python -m lawfirm_os_intake build-pr-review-checklist \
  --readiness-audit-report .lawfirm-os-intake/intake-vertical-readiness-audit/intake_vertical_readiness_audit_report.json \
  --out-dir .lawfirm-os-intake/pr-review-checklist
```

This writes `pr_review_checklist.json` and `pr_review_checklist.md`. The
checklist gives the human reviewer explicit recommended checks, why-notes,
red-team notes, blocking readiness items, required human decisions, validation
commands, and no-write boundary flags before any PR state change. It does not
mark a PR ready, call GitHub write APIs, promote canon, write sibling repos,
admit Lake records, write SQLite, apply proposed changes, or authorize
production use.

### Record PR readiness decision

```bash
python -m lawfirm_os_intake record-pr-readiness-decision \
  --pr-review-checklist .lawfirm-os-intake/pr-review-checklist/pr_review_checklist.json \
  --intake-local-closeout-report .lawfirm-os-intake/intake-local-closeout/intake_local_closeout_report.json \
  --decision .lawfirm-os-intake/pr-readiness-decision/pr_readiness_decision.json \
  --out-dir .lawfirm-os-intake/pr-readiness-decision
```

This writes `pr_readiness_decision_record.json`,
`pr_readiness_decision_history.jsonl`, `pr_readiness_decision_report.json`, and
`pr_readiness_decision_report.md`. The decision input must be human-authored and
bound to the supplied PR checklist and local closeout report. A
`mark_ready_for_review` decision records that a manual GitHub state change is
required if the human chooses to proceed. The command does not mark the PR
ready, call GitHub write APIs, create issues, open PRs, write sibling repos,
promote canon, admit Lake records, write SQLite, apply proposed changes, or
perform silent learning.

### Build cross-repo owner adoption packets

First audit the static candidate inventory:

```bash
python -m lawfirm_os_intake audit-cross-repo-promotion-package \
  --promotion-package promotion/cross_repo_promotion_package.json \
  --repo-root . \
  --out-dir .lawfirm-os-intake/cross-repo-promotion-package-audit
```

This writes `cross_repo_promotion_package_audit_report.json` and Markdown notes.
It fails closed when a candidate artifact is missing, a contract URI targets the
wrong owner namespace, a proposal ID is duplicated, or high-risk persistent
matter-link, carrier-rejection, or rate-benchmark owner routing is absent. The
command is local and read-only with respect to sibling repos, GitHub, Lake, and
SQLite.

```bash
python -m lawfirm_os_intake build-cross-repo-owner-adoption \
  --promotion-package promotion/cross_repo_promotion_package.json \
  --readiness-audit-report .lawfirm-os-intake/intake-vertical-readiness-audit/intake_vertical_readiness_audit_report.json \
  --pr-review-checklist .lawfirm-os-intake/pr-review-checklist/pr_review_checklist.json \
  --out-dir .lawfirm-os-intake/cross-repo-owner-adoption
```

This writes `cross_repo_promotion_package_audit_report.json`,
`cross_repo_owner_adoption_report.json`,
`cross_repo_owner_adoption_report.md`,
`cross_repo_owner_adoption_packets.jsonl`, and owner-specific packets under
`owner_adoption_packets/`. The packets group the static promotion proposals by
target owner and bind them to the live readiness audit and PR checklist. They
name owner actions, acceptance checks, and red-team notes for Semantic
Substrate, Orchestrator, Exception Lake, Skills Registry, and Legal Knowledge
Runtime. The command does not create issues, open PRs, write sibling repos,
promote canon, admit Lake records, write SQLite, apply learning, or authorize
production use.

### Build cross-repo owner issue drafts

```bash
python -m lawfirm_os_intake build-cross-repo-owner-issue-drafts \
  --owner-adoption-report .lawfirm-os-intake/cross-repo-owner-adoption/cross_repo_owner_adoption_report.json \
  --out-dir .lawfirm-os-intake/cross-repo-owner-issue-drafts
```

This writes `cross_repo_owner_issue_draft_report.json`,
`cross_repo_owner_issue_draft_report.md`,
`cross_repo_owner_issue_drafts.jsonl`, and per-owner Markdown/JSON drafts under
`owner_issue_drafts/`. The drafts contain suggested issue titles, labels, source
evidence refs, owner actions, acceptance checks, red-team notes, and boundaries
for manual creation in the owning repos. The command does not create issues,
open PRs, write sibling repos, promote canon, admit Lake records, write SQLite,
apply learning, or authorize production use.

### Audit owner issue draft quality

```bash
python -m lawfirm_os_intake audit-owner-issue-draft-quality \
  --issue-draft-report .lawfirm-os-intake/cross-repo-owner-issue-drafts/cross_repo_owner_issue_draft_report.json \
  --out-dir .lawfirm-os-intake/owner-issue-draft-quality
```

This writes `owner_issue_draft_quality_report.json` and
`owner_issue_draft_quality_report.md`. The report checks every generated owner
issue draft for required sections, source evidence labels, matching markdown
output, red-team notes, acceptance checks, next gates, and explicit no-write /
no-promotion / no-learning boundary text. Blocked source drafts stay blocked.
The command does not create issues, open PRs, write sibling repos, promote canon,
admit Lake records, write SQLite, apply learning, or authorize production use.

### Audit intake local closeout

```bash
python -m lawfirm_os_intake audit-intake-local-closeout \
  --readiness-audit-report .lawfirm-os-intake/intake-vertical-readiness-audit/intake_vertical_readiness_audit_report.json \
  --pr-review-checklist .lawfirm-os-intake/pr-review-checklist/pr_review_checklist.json \
  --owner-adoption-report .lawfirm-os-intake/cross-repo-owner-adoption/cross_repo_owner_adoption_report.json \
  --owner-issue-draft-report .lawfirm-os-intake/cross-repo-owner-issue-drafts/cross_repo_owner_issue_draft_report.json \
  --observed-pr-number 7 \
  --observed-pr-state draft \
  --out-dir .lawfirm-os-intake/intake-local-closeout
```

This writes `intake_local_closeout_report.json` and
`intake_local_closeout_report.md`. The audit aggregates the final local evidence
chain and reports whether intake-local candidate work is ready for manual
external actions. `--observed-pr-state` accepts `draft`, `ready_for_review`,
`merged`, or `not_supplied` as observed evidence only. It preserves the remaining
human PR decision unless the PR is observed as already merged, manual owner issue
creation, owner triage, owner implementation PR, and cross-repo validation gates.
It does not mark a PR ready, create issues, open PRs, write sibling repos,
promote canon, admit Lake records, write SQLite, apply learning, or authorize
production use.

### Plan remaining roadmap

```bash
python -m lawfirm_os_intake plan-remaining-roadmap \
  --readiness-audit-report .lawfirm-os-intake/intake-vertical-readiness-audit/intake_vertical_readiness_audit_report.json \
  --intake-local-closeout-report .lawfirm-os-intake/intake-local-closeout/intake_local_closeout_report.json \
  --pr-readiness-decision-report .lawfirm-os-intake/pr-readiness-decision/pr_readiness_decision_report.json \
  --out-dir .lawfirm-os-intake/remaining-roadmap
```

This writes `remaining_roadmap_report.json`,
`remaining_roadmap_items.jsonl`, and `remaining_roadmap_report.md`. The report
turns the final readiness, closeout, and optional PR decision evidence into a
typed list of remaining work, including effort, risk, owner, gate, next actions,
acceptance evidence, red-team notes, and next recommended items. It preserves
manual human review, owner repo review, governance approval, production pilot
approval, and cross-repo validation gates. When a supplied closeout or PR
decision report records `observed_pr_state=merged`, the human PR state item is
kept as completed evidence and the next recommendations move to owner follow-up
work. It does not mark a PR ready, create issues, open PRs, write sibling repos,
promote canon, admit Lake records, write SQLite, apply learning, or authorize
production use.

### Plan PR merge order

```bash
python -m lawfirm_os_intake plan-pr-merge-order \
  --pr-snapshot examples/synthetic/pr-merge-order/open-draft-prs-20260630.json \
  --out-dir .lawfirm-os-intake/pr-merge-order-readiness
```

This writes `pr_merge_order_readiness_packet.json` and
`pr_merge_order_readiness_packet.md`. The packet consumes an explicit local PR
snapshot as observed evidence, recommends a manual draft-PR merge queue, and
identifies shared changed-file surfaces that need rebase attention after each
accepted merge. The default strategy is `gap_first_then_depth_audit`: land
direct fixture gap closers first, then adjacent role-expansion coverage, then
the depth audit after it is rebased onto the expanded holdout set. It does not
mark a PR ready, merge a PR, call GitHub write APIs, create issues, open PRs,
write sibling repos, promote canon, admit Lake records, write SQLite, apply
learning, or authorize production use.

### Audit synthetic fixture expansion

```bash
python -m lawfirm_os_intake audit-synthetic-fixture-expansion \
  --remaining-roadmap-report .lawfirm-os-intake/remaining-roadmap/remaining_roadmap_report.json \
  --manifest examples/synthetic/fixture-expansion/remaining-roadmap-holdouts.json \
  --repo-root . \
  --out-dir .lawfirm-os-intake/synthetic-fixture-expansion
```

This writes `synthetic_fixture_expansion_report.json` and
`synthetic_fixture_expansion_report.md`. The report proves the local holdout
manifest covers ambiguous roles, missing actuals, carrier rejection variants,
and budget driver edge cases, and that referenced fixture/test files exist under
the repo root. It records expected signals and red-team notes while keeping the
holdouts candidate-only and not calibration-approved. It does not mutate
fixtures during audit, create issues, open PRs, write sibling repos, promote
canon, admit Lake records, write SQLite, apply learning, or authorize production
use.

### Build Skills Registry specialist review

```bash
python -m lawfirm_os_intake build-skills-registry-specialist-review \
  --repo-root . \
  --manifest skill-agent-manifest.json \
  --prompt-registry prompts/registry.yaml \
  --out-dir .lawfirm-os-intake/skills-registry-specialist-review
```

This writes `skills_registry_specialist_review_report.json`,
`skills_registry_specialist_review_report.md`,
`skills_registry_specialist_candidates.jsonl`, and per-worker JSON/Markdown
packets under `skills_registry_specialist_packets/`. The report packages the
seven predeclared intake specialists for Skills Registry owner review, verifies
prompt hashes against `prompts/registry.yaml`, checks schema and declared
harness refs, keeps tools empty and denied by default, and surfaces metadata
gaps as blockers. It does not promote skills, create skill trust records, add
dynamic agents, enable model providers, approve real data, create issues, open
PRs, write sibling repos, promote canon, admit Lake records, write SQLite, apply
learning, or authorize production use.

### Draft carrier rejection Orchestrator interface

```bash
python -m lawfirm_os_intake draft-carrier-rejection-orchestrator-interface \
  --out-dir .lawfirm-os-intake/carrier-rejection-orchestrator-interface
```

This writes `carrier_rejection_orchestrator_interface.json` and
`carrier_rejection_orchestrator_interface.md`. The draft specifies future
Orchestrator-owned connector channels, response-state ledger duties, human pause
points, appeal-submission gate requirements, and guarded Exception Lake handoff.
It does not implement connectors, assign routes, submit appeals, write Lake
records, or authorize intake to perform production capture.

### Draft carrier rejection Exception Lake admission proposal

```bash
python -m lawfirm_os_intake draft-carrier-rejection-lake-admission \
  --out-dir .lawfirm-os-intake/carrier-rejection-lake-admission
```

This writes `carrier_rejection_lake_admission_proposal.json` and
`carrier_rejection_lake_admission_proposal.md`. The proposal defines candidate
append-only Lake record families for carrier rejection notices, reconciliation,
human review outcomes, appeal submissions, appeal results, financial outcomes,
and learning candidates. It requires idempotency fields, support hashes,
record hashes, Orchestrator evidence packets, and correction-by-supersession.
It does not create SQLite tables, write Lake records, assign canonical event
classes, or authorize intake to persist runtime evidence.

### Audit carrier rejection roadmap completion

```bash
python -m lawfirm_os_intake audit-carrier-rejection-roadmap \
  --repo-root . \
  --out-dir .lawfirm-os-intake/carrier-rejection-roadmap-audit
```

This writes `carrier_rejection_roadmap_audit_report.json` and
`carrier_rejection_roadmap_audit_report.md`. The audit checks that carrier
rejection roadmap slices 1-8 have local proof artifacts and command refs, then
keeps Orchestrator, Exception Lake, and Semantic Substrate adoption as required
external work. It performs no connector implementation, SQLite write, Lake
admission, sibling repo write, external write, or canonical mutation.

## Exit posture

- `0`: local workflow step completed and artifacts emitted.
- `2`: blocked by input, data, confirmation, contract, or filesystem validation.

A zero exit code does not mean legal approval or external authorization.

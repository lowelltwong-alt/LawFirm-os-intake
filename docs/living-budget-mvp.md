# Living Legal Budget MVP

Status: candidate design and synthetic proof of concept. Not canon, not calibrated,
not legal advice.

## 1. What "living" adds

The intake-to-budget workflow already produces a driver-scaled, scenario-based
budget proposal at matter opening (see `legal-budget-design.md` and
`driver-based-budget-model-design.md`). A living budget keeps that forecast current
as the matter develops. Every new document (complaint, letter, production,
transcript, billing actuals) is read, turned into proposed driver changes with
source refs, re-priced with the same deterministic engine, and tested for
materiality. Only material changes interrupt a human, and nothing is adopted
without one.

## 2. MVP workflow

```mermaid
flowchart TD
    A[Intake documents<br/>charge, demand, complaint] --> B[Reading agents<br/>source reader, party-role, matter router,<br/>deadline and gap extractor]
    B --> C{Human confirmation<br/>matter family, posture, parties}
    C --> D[Driver extraction<br/>counts, intensities, claims,<br/>each with provenance and source refs]
    D --> E[Deterministic engine<br/>hours = base + per-unit x count,<br/>x capped intensity x collective tier]
    E --> F[Scenario set and Monte Carlo<br/>expected cost, P10, P50, P80 reserve, P90]
    F --> G[Outcome model<br/>log-odds liability, capped damages,<br/>expected judgment exposure]
    G --> H[Baseline budget packet<br/>proposed for human review]
    H --> I[(Append-only forecast ledger)]

    J[New document arrives<br/>pleading, letter, production,<br/>transcript, LEDES actuals] --> K[Reading agents propose<br/>driver deltas, new claims,<br/>evidence findings, actuals]
    K --> L[Evidence critic<br/>source span and LR check]
    L --> M[Re-price with same engine<br/>common random numbers]
    M --> N{Materiality test vs<br/>last reviewed forecast<br/>T1 cost, T2 tail, T3 path,<br/>T4 outcome, T5 structural, T6 cap}
    N -- not material --> O[Log only]
    N -- material --> P[Re-forecast packet<br/>deltas, triggers, tornado,<br/>proposed research tasks]
    P --> Q{Responsible attorney review}
    Q -- approve --> R[Superseding budget version<br/>carrier revision notice drafted for approval]
    Q -- reject or edit --> S[Human change record<br/>learning candidate]
    O --> I
    R --> I
    S --> I
    P -. spawns .-> T[Research subagents<br/>claim law, procedure, damages,<br/>carrier guideline]
    T -. findings return as proposals .-> K
```

Authority boundaries are unchanged: agents propose, the engine computes, a named
human decides, the Exception Lake runtime owns persistence, and Semantic Substrate
owns any taxonomy that graduates.

## 3. The math

All parameters live in versioned synthetic JSON
(`examples/synthetic/labor-employment/living-budget/`), never in code.

### 3.1 Task cost (deterministic)

```
hours(task, role) = (base_hours[role] + per_unit_hours[role] * count_driver)
                    * min(PRODUCT(intensity multipliers), cumulative_cap)
                    * collective_tier_multiplier        (collective tasks only)
fees(task)        = SUM over roles of hours(task, role) * rate[role]
expenses(task)    = base_expense * tier + per_unit_expense * count + per_opt_in_expense * opt_ins
```

Count drivers scale linearly. Intensity is bounded (cap 2.5). Collective size is
sublinear: tiers t0 to t4 anchor the multiplier and it is interpolated linearly between
anchors, so a 60-person collective is not six times a 10-person one and one more
opt-in never adds a step of cost. This mirrors
the existing `labor-employment-nonlinear-budget-templates.json` contract.

### 3.2 Scenarios

A budget is a set of nested resolution paths: early resolution, settle after
discovery, resolved on summary judgment, through trial. Each includes a superset of
the stages of the one before, so `total(S1) <= total(S2) <= total(S3) <= total(S4)`
holds by construction and is tested.

### 3.3 Uncertainty

Each count driver is a triangular range `(min, likely, max)` with provenance
(`observed_support`, `human_confirmed`, `profile_default`). The replay draws 4,000
samples: each draw picks a resolution path with the scenario probabilities and draws
every driver, then prices the path with the deterministic engine. That yields:

- expected cost: the mean over draws (probability-weighted across paths);
- P10, P50, P90: the range a partner should expect;
- P80 reserve: a defensible reserve figure for carriers and finance;
- headline budget: the likely-value total for the most probable path (what a UTBMS
  budget form shows).

Templated hours carry their own estimation error (synthetic 0.8 to 1.35 per stage), so
paths with no count-driven tasks still have a range.

Common random numbers: each driver, each stage's effort error, and the resolution path
has its own named seeded stream, and every draw takes exactly one number from each.
Adding a driver or turning a fixed value into a range cannot shift any other input's
numbers, so a change between two forecasts reflects changed inputs, not sampling noise.

A one-at-a-time sensitivity (tornado) swings each driver from min to max with the
others at likely. It tells the reviewer which unknown to pin down next.

### 3.4 Estimate at completion

`EAC = actuals(closed stages) + max(forecast, spend to date)(open stages)`.

- A stage is replaced by its actuals only when the event marks it `stages_closed`.
- Spend to date on an open stage is a floor, never a replacement.
- Money already spent is included in every remaining path, including paths that skip
  that stage.
- A path the matter has passed (work started outside it, or all its stages closed)
  drops to zero probability and the rest are renormalized.

### 3.5 Outcome model

Liability probability updates in log-odds form (Bayes' rule):

```
logit(p_posterior) = logit(p_prior) + SUM log(likelihood_ratio_i)
```

A finding with LR 0.55 (pre-dating discipline) lowers it; LR 2.4 (decision-maker
knew of the protected activity) raises it. Each LR is proposed by an agent, checked
by the evidence critic, and confirmed by a human before it moves the number.

Damages if liability is found:

- back pay: monthly compensation x months to trial x (1 - mitigation offset);
- front pay: monthly compensation x front-pay months;
- Title VII compensatory and punitive: a fraction of the statutory cap for the
  employer's headcount (42 U.S.C. 1981a(b)(3): $50k / $100k / $200k / $300k);
- FLSA: 1.5 x regular rate x unpaid OT hours/week x weeks in lookback x 2
  (liquidated), for the named plaintiff plus opt-ins at a discount;
- plaintiff fee award: a ratio of defense through-trial fees (fee shifting).

`expected judgment exposure = P(through_trial) x p_liability x E[damages | liable]`.
Settlement value is intentionally not modeled.

### 3.6 Materiality (when to interrupt a human)

Compared with the last forecast a human reviewed, not the last forecast, so small
changes cannot creep past the thresholds:

| Trigger | Fires when |
|---|---|
| T1 expected cost | change >= 10% or >= $25,000 |
| T2 tail risk | P90 moves >= 15% |
| T3 resolution path | any path probability moves >= 0.10 |
| T4 outcome | liability moves >= 0.10 or expected exposure moves >= 20% |
| T5 structural | a claim is added or the collective tier changes |
| T6 carrier cap | P80 reserve crosses the carrier budget cap |

## 4. Proof of concept

```bash
python -m lawfirm_os_intake living-budget-replay --out-dir .lawfirm-os-intake/living-budget
```

Synthetic matter: a single-plaintiff Title VII retaliation claim that adds an
individual FLSA overtime claim, then a threatened FLSA collective of about 60
opt-ins, then helpful and harmful evidence, then billing actuals.

| Day | Document | Expected cost | P10 to P90 | P(liability) | Triggers |
|---|---|---|---|---|---|
| 0 | EEOC charge and demand | $139,862 | $35,122 to $251,108 | 0.35 | baseline |
| 40 | Federal complaint adds FLSA | $149,708 | $35,122 to $264,012 | 0.35 | T4, T5 |
| 62 | Letter adds a possible deposition | $151,507 | $35,122 to $266,482 | 0.35 | none (logged) |
| 95 | Conditional certification notice | $450,522 | $369,285 to $617,204 | 0.35 | T1 to T6 |
| 150 | HR file shows prior discipline | $450,522 | $369,285 to $617,204 | 0.23 | T4 |
| 210 | Actuals and harmful deposition | $497,540 | $393,801 to $651,750 | 0.42 | T1, T4 |

All values are synthetic outputs of the engine, not estimates of any real matter.

## 7. From documents to fields: what an LLM can and cannot fill

Measured on the existing north-star demo (2026-12-10): of 13 budget drivers, 0 came
from the documents, 2 were human-confirmed party counts, 9 were profile defaults, and
2 were unknown. `resolve_case_drivers` has no document-to-driver step yet, so the
$148,406 demo budget is a template priced with defaults.

Budget inputs fall into three kinds, and only the first can come from a document:

| Kind | Examples | If the reader cannot find it |
|---|---|---|
| Document fact | case type, claims, employer headcount, pay, named custodians, opt-in count | stated with an evidence ref: used. Missing: a question; if the outcome math needs it, the outcome model is blocked rather than guessed |
| Forecast | depositions, experts, trial days, discovery rounds | never in an intake document; comes from the case archetype's prior range, labeled `archetype_prior` |
| Assumption | months to trial, front-pay period, mitigation | catalog default, labeled, plus a low-priority question |

The reader's job is classification plus fact-finding: pick one case archetype from the
catalog, tick the modifiers it sees (supervisor sued individually, arbitration
agreement, agency cause finding, plaintiff-friendly venue), and pull the stated
facts with paragraph refs. Archetypes carry the priors, so a missing forecast is not a
gap. The archetype catalog is a config file
(`le-case-archetype-catalog.seed.json`); the seed has 3 archetypes and 6 modifiers
and is meant to be replaced by a fuller nationwide catalog with the same shape.

Fail-closed rules in `living_budget_extraction.py`:

- no grounded case type: no amount (`blocked_no_case_type`);
- a value with no evidence ref is rejected and treated as missing;
- a missing fact the outcome model needs blocks the outcome, not the cost budget;
- an FLSA claim without wage inputs blocks the outcome;
- questions are ranked: blocks budget, blocks outcome, narrows budget, forecast
  (by tornado swing), assumption.

On the synthetic retaliation intake, about 84% of the P10 to P90 width comes from
which resolution path the case takes and about 2% from unobserved driver counts. The
case-type classifier and the path probabilities matter far more than squeezing
deposition counts out of documents.

## 8. How to test the reader

```bash
python -m lawfirm_os_intake living-budget-extraction-eval \
  --gold examples/synthetic/labor-employment/living-budget/extraction/le-intake-extraction.gold.json \
  --prediction examples/synthetic/labor-employment/living-budget/extraction/le-intake-extraction.pred-careful.json \
  --prediction examples/synthetic/labor-employment/living-budget/extraction/le-intake-extraction.pred-overconfident.json \
  --out-dir .lawfirm-os-intake/living-budget-eval
```

Per extractor it reports archetype accuracy, modifier precision and recall, accuracy
on stated facts, hallucination rate (a value where gold says not stated), abstention
recall, wrong outcome-critical facts, and the expected-cost error of the resulting
budget against the gold budget. Candidate gates: archetype must match, zero
hallucinated fields, zero wrong outcome facts, expected cost within 10%.

The two prediction files are synthetic stand-ins written to exercise the harness, not
model output. The next step is to run a real Claude extraction over
`le-intake-documents.json` under the structured-model adapter, save its JSON, and
score it here, then grow the gold set (target: 30 to 50 synthetic L&E intakes across
archetypes, including contradictory, partial, and adversarial packets).

## 9. User-facing surface (design only)

Two front doors over one engine:

1. **Web review screen** (extends `apps/legal-intake-budget`): upload or select intake
   documents; the reader proposes case type, modifiers, parties, and facts, each
   linked to the highlighted paragraph; the reviewer confirms or corrects each field;
   unanswered questions sit at the top in priority order; the budget shows the
   headline UTBMS budget, P10 to P90, P80 reserve, the tornado, and which values are
   observed vs assumed. Later, the same screen shows the living-budget timeline and
   re-forecast packets awaiting approval.
2. **Copilot path**: documents stay in SharePoint or the DMS. A Copilot Studio agent
   carrying the reader skill reads them in place, calls the budget engine through one
   MCP tool, and returns the same review packet with questions. Corrections flow back
   as append-only human change records.

Both doors call the same deterministic engine, so a budget is identical whichever way
it was produced. Neither door adopts or submits a budget.

## 10. Target operating flow: no person before the first draft

Product intent (2026-12-10): once a case clears intake and a matter number is
assigned, a workflow produces the initial budget with nobody in the loop. The attorney
then checks and adjusts it. The system learns from those adjustments and from what the
matter ends up costing.

- **Trigger.** Matter number assigned. Version 1: someone imports the intake file into
  Copilot to start the run. Version 2: the matter-opening event starts it automatically.
- **Draft.** Reader picks case archetype and modifiers, pulls grounded facts, engine
  prices, payer guideline produces the compliant projection, workbook is rendered.
- **Review.** The attorney edits the Excel workbook like any other budget and saves it.
  That saved file is the review record.

Owner decision (2026-12-14): **automatic on test data only.** A matter-number event may
start the first draft with no human check, but only when every input (event, document
bundle, extraction, template, catalog) is marked `data_origin: synthetic` and carries no
real-data flag. `living_budget_trigger.py` enforces this and refuses otherwise.

```bash
python -m lawfirm_os_intake living-budget-auto-draft --out-dir .lawfirm-os-intake/auto-draft
```

What the decision does not change:

- `AGENTS.md` is unchanged. Real matters keep human confirmation of matter family,
  posture, and party roles before any budget is built.
- On test data those three items are carried as `human_confirmation_still_required` on
  the draft, so confirmation moves to the attorney review step instead of disappearing.
- The output is an `auto_draft` proposal. Nothing is adopted or submitted.
- An extraction that cannot be priced produces no budget, only questions for a human.
- The trigger does not call a model. The reader's extraction is an input file; the
  fixture uses a hand-written stand-in until a model run on synthetic documents is
  separately authorized.

Extending the automatic path to real matters needs a new owner decision and an
`AGENTS.md` change; it is not implied by this one.

## 11. Automatic capture of attorney edits (no reporting by attorneys)

`budget_version_capture.py` keeps three versions of the same UTBMS form and derives the
rest:

| Version | Source | Captured how |
|---|---|---|
| `auto_draft` | the workflow | saved when rendered |
| `attorney_edited` | the attorney's saved workbook | read back and diffed against the draft |
| `actuals` | billing, by UTBMS code | the form's "Amount Billed to Date" column now; a LEDES feed later |

```bash
python -m lawfirm_os_intake capture-budget-edit --matter-ref M \
  --auto-draft auto.xlsx --attorney-edited edited.xlsx [--actuals actuals.xlsx --matter-closed] \
  --out-dir .lawfirm-os-intake/budget-versions
```

The diff is per UTBMS line: before, after, change, and which lines were left alone
(an untouched line is also a signal: the draft was accepted). Reasons are **inferred
candidates**, never attorney statements:

- line added where the draft had none, or line zeroed out (scope);
- every line moved by the same percent (across-the-board adjustment);
- a whole phase rescaled;
- a driver-linked line changed, which implies a driver correction (depositions line up
  50% implies the deposition count was about 50% low for this kind of case);
- rounded to a judgment figure;
- otherwise unexplained.

An optional one-click reason can be offered later, but nothing depends on it.

## 12. The three learning loops

1. **Edit loop (days).** Draft vs attorney-edited. Aggregated per case archetype and
   UTBMS line: how often the line is edited, the median adjustment, and whether the
   direction is consistent. At least 5 matters with 80% agreement on direction before a
   template-change candidate is raised. One attorney's one edit moves nothing.
2. **Outcome loop (months).** Both versions vs actuals when the matter closes: which
   lines missed tolerance (default 10%), in which direction, and whether the attorney's
   edit made the budget more or less accurate than the draft. This is how the system
   learns when to trust the draft over the edit. While a matter is open only overruns
   count, since spend can still grow.
3. **Change loop (as it happens).** The living-budget re-forecast records which new
   documents moved the budget and by how much; over time that calibrates the
   materiality thresholds and the modifier effects.

All three produce candidates for the existing `review-learning-gate`. Nothing
auto-applies: a pricing owner approves a change, it is replayed against past matters
in shadow, and only then does a template, prior, or guideline rule set change. Accuracy
is tracked per archetype as a P10 to P90 coverage rate and a median error, so "it was
very accurate" and "it missed" are measured the same way.

## 13. Payer guidelines at scale

Budgets must honor hundreds of carrier and outside-counsel guidelines. The rule:
compile each guideline once into typed, source-cited rules; apply them
deterministically; never have a model apply guidelines at budget time. Full requirement
and build slices: `docs/ai-handoff/CODEX_CARRIER_GUIDELINE_SCALE_REQUIREMENT.md`.

## 14. Independent review fixes (2026-12-14)

An independent review filed ten findings against the engine; all are fixed and pinned
by `tests/test_living_budget_review_regressions.py`.

| Finding | Fix |
|---|---|
| M1 random stream shifted when an input changed shape | one named stream per input, inverse-CDF draws |
| M2 actuals on an open stage lowered the forecast | spend to date is a floor; only `stages_closed` replaces |
| M3 sunk cost missing from paths; passed paths kept probability | sunk cost in every path; passed paths zeroed and renormalized |
| M4 the same finding moved liability twice | findings de-duplicate by id or source span |
| M5 collective tiers were cliffs | linear interpolation between tier anchors |
| M6 no way to remove a claim | `claims_removed`, with a structural trigger |
| M7 early-resolution cost had no range | per-stage hours estimation error |
| M8 Title VII damages for a too-small employer | no Title VII damages below the smallest cap row's headcount |
| X1 pure FLSA matter blocked on Title VII facts | required outcome facts depend on the claims pleaded |
| X2 non-numeric model output crashed | rejected as missing and turned into a question |

Also: reader values computed from a quoted figure are `derived` (with a `derivation`),
not `stated`; and conditional-certification tasks depend on a `certification_procedure`
driver (`two_step` default, `single_stage` for forums that reject two-step
certification). The forum list is a research input needing human confirmation, not
something this repo asserts. Known remaining limit: correlated findings are still
multiplied as if independent once they have different ids.

## 5. Next slices

1. Bind the replay to `build_budget_proposal` so the baseline comes from the
   existing UTBMS engine and the living layer only adds re-forecasting.
2. Replace hand-written `extracted_changes` with the reading agents' typed output
   (the extraction contract in section 7) and score it with the section 8 harness.
3. Load the nonlinear L&E template contract instead of the inline collective tiers.
4. Emit re-forecast records as dry-run Exception Lake candidates.
5. Calibrate priors (scenario probabilities, driver ranges) from public FJC IDB
   employment dispositions; calibrate hours only from firm LEDES actuals under an
   approved real-data program.

## 6. Decision trace

- Why a separate module: the existing budget engine is bound to a full intake
  packet and confirmation; the re-forecast loop needed to be shown end to end first.
  The math is the same shape (base + count scaling, capped intensity, nested
  scenarios), so binding is a refactor, not a redesign.
- Why Monte Carlo over closed-form PERT: drivers are shared across stages, so stage
  costs are correlated; sampling the drivers once per draw keeps that correlation
  without a covariance model.
- Why compare against the last reviewed forecast: prevents threshold creep.
- Rejected: auto-adopting re-forecasts under a threshold (violates human gates);
  predicting a settlement value (overclaims and edges into legal advice).

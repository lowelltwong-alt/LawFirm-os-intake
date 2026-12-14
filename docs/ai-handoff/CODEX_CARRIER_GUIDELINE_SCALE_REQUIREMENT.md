# Requirement: budgets must honor hundreds of carrier and outside-counsel guidelines

Status: requirement from the product owner (2026-12-11), recorded for any coding agent
(Codex, Claude, Cursor) working on the budget engine. Candidate design, synthetic-only.
Read with `docs/carrier-rate-and-guideline-layer-design.md`, which this extends.

## The requirement

A real legal budget has to account for the billing guidelines of whoever pays: each
carrier, and each corporate client with outside-counsel guidelines. There are
hundreds of them. Each says what can be billed, at what rate, by whom, for how many
hours, and what needs approval first. The nuances differ by carrier and change over
time. The automated first-draft budget must already comply, because a budget that
ignores the payer's rules gets cut or rejected.

## The design rule

**An LLM reads each guideline once. It never applies guidelines at budget time.**

1. **Compile.** When a guideline document arrives or changes, an extraction agent
   turns it into a typed rule set, each rule carrying the page and paragraph it came
   from. A human approves the compiled rule set once per guideline version.
2. **Store.** Rule sets are versioned data keyed by payer, line of business,
   jurisdiction where it matters, and effective dates. Real guidelines are
   confidential and never tracked in this repo; only synthetic ones live here.
3. **Apply.** The deterministic engine looks up the payer's rule set and applies it.
   Same inputs, same budget, every time, with each adjustment traceable to a rule and
   its source paragraph.
4. **Leftovers.** Guideline text that does not fit a rule type stays as a
   `review_note` attached to the budget for the attorney. It is never silently dropped
   and never guessed into math.

Why: hundreds of guidelines times thousands of matters is too many chances for a model
to misremember a cap. Compiling once moves the model's error rate to a single reviewed
step and makes every budget auditable.

## Rule types the compiled form must cover

The existing `config/synthetic-carrier-guideline.yaml` already has the first five.

| Rule type | Example | Effect in the engine |
|---|---|---|
| Rate caps by role, and named-timekeeper rates | partner capped at $425 | compliant projection reprices |
| Expense caps and non-reimbursables | no charge for copying, Westlaw | line capped or zeroed |
| Staffing and leverage | document review by paralegals; one attorney per deposition | hours moved between roles or removed |
| Hour caps per task or event | 24 senior-associate hours of deposition prep | excess hours removed, flagged |
| Pre-approval thresholds | more than 3 experts, research over 60 hours | `human_carrier_preapproval` flag |
| Non-billable activities (to add) | intra-office conferences, clerical work, budget preparation itself, travel time at 50% | hours excluded or discounted |
| Budget process rules (to add) | initial budget due in 30 days, quarterly updates, revise at 10% variance | deadlines and the living-budget revision trigger |
| Billing format rules (to add) | tenth-of-an-hour increments, no block billing, required UTBMS codes | invoice-side checks, not budget math |
| Phase or total caps and flat fees (to add) | fixed fee through answer | cap flag or alternative fee line |
| Timekeeper approval (to add) | new timekeepers approved before billing | staffing check |

## Precedence when rules collide

matter-specific instruction > client outside-counsel guideline > carrier guideline >
firm default. The engine records which layer supplied each applied rule. A conflict the
precedence cannot settle becomes a review item, not a silent choice.

## Two outputs, always

Keep the repo's existing split: the **proposed** budget (what the work should take) and
the **compliant projection** (what this payer will accept). Guidelines never rewrite
the proposal. The gap between the two is information the firm needs: it is the
write-off the firm is signing up for.

## How to test

- Per guideline: gold rule set for a synthetic guideline document; score the compiler
  on rules found, rules missed, rules invented, and wrong values. Invented rules and
  wrong caps are the failures that matter.
- Per engine: for each rule type, a fixture where the rule binds and one where it does
  not; counterfactual across two synthetic carriers on the same matter must differ only
  where their rules differ.
- At scale: generate a few hundred synthetic guideline variants and check lookup,
  precedence, and effective-date selection; no matter may be priced with an expired or
  wrong-payer rule set.
- Missing guideline: fail closed to the firm default and say so on the budget.

## Build slices (each PR-sized, candidate-only, synthetic)

1. Extend the guideline schema with the "to add" rule types and precedence layers.
2. Guideline registry: lookup by payer and effective date, fail closed.
3. Guideline compiler contract and eval harness (typed rules with source spans; no
   model call until a human enables one).
4. Wire budget-process rules into the living-budget revision trigger
   (`materiality_policy` thresholds come from the payer's rule set).
5. Feed carrier rejections back as rule-set corrections (see
   `docs/carrier-rejection-learning-loop-roadmap.md`).

Boundaries are unchanged: no real guidelines, rates, or carrier data in this repo; no
submission authority; humans approve every rule set and every budget.

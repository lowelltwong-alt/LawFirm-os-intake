# TRACE: Controlling Guideline Selection

Date: 2026-12-14
Status: candidate slice, synthetic-only. Requested by the product owner.

## Situation

Guideline application selected a pack by carrier only (`guidelines.select_pack`
echoes `program` and `as_of` without using them). A payer with several programs or
revisions could therefore be priced against a plausible but non-controlling rule set,
producing a confident wrong number. The owner asked for a test that scores rule
selection separately from arithmetic, and for selection to become an early gate.

## Decision

Add a deterministic resolver (`controlling_guideline.py`) over a synthetic pack
registry (`config/synthetic-guideline-pack-registry.yaml`), a three-matter eval with a
two-axis scorer (`controlling_guideline_eval.py`, CLI `eval-controlling-guideline`),
example and exhaustive tests, seven exported candidate schemas, and
`docs/controlling-guideline-selection.md`.

## Non-decision

`workflow.py`, `guidelines.select_pack`, `rates.py`, existing schemas, fixtures, gold
specs, and contract pins are unchanged. The resolver is not yet wired into the budget
pipeline. No guideline compiler, no model call, no real guideline.

## Authority impact

Local candidate work in `LawFirm-os-intake`. Pack identity, applicability, effective
period, and supersession are concepts the Semantic Substrate should own; the models
here are candidates pending that review and create no canon.

## Evidence

- `tests/test_controlling_guideline.py`: three-matter eval, fail-closed gates,
  layering, tamper resistance, and one regression test per independent-review finding.
- `tests/test_controlling_guideline_invariants.py`: about 35,000 enumerated cases plus
  3,000 seeded three-pack cases against an independent oracle; six deliberately
  broken resolvers must be caught.
- An independent adversarial review (second agent, unanchored) found four fail-open
  paths in the first draft: non-canonical ISO dates compared as strings, unconfirmed
  jurisdiction silently dropping an addendum, an orphan supplement promoted to base,
  and unapproved higher-layer packs skipped silently. All four are fixed with tests.

## Alternatives rejected

- Let a model pick the paragraph at budget time: contradicts the compile-once rule and
  is the failure this slice exists to prevent.
- "Newest revision wins" on overlap: guesses a relationship nobody declared.
- Returning zero hours on a hold: a zero is a number and would flow into a budget.
- Lean or another proof assistant: the rule space is finite and is enumerated in full.

## Risks and rollback

- Blocking on in-scope unapproved packs may hold many matters when a draft is
  uploaded; flagged as an owner decision in the design doc.
- Known review items not addressed here: free-text explanations are not policed for
  embedded numbers; extra review codes on a hold are not penalised; exhaustive
  coverage is single-layer.
- Rollback is deletion of the new files and the CLI/export entries; nothing existing
  depends on them.

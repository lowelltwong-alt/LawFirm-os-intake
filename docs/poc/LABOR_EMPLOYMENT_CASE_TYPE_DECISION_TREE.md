# Labor and Employment Case Type Decision Tree (candidate)

Status: candidate, research notes as of 2026-12-10. Not canonical matter
taxonomy, not legal advice. Machine-readable source:
`config/labor-employment-case-type-catalog.v0.yaml`.

## Why five axes instead of one label

L&E intakes look like "thousands of case types," but they are combinations of
five small, independent choices:

| Axis | Cardinality | Size today |
| --- | --- | --- |
| claim_types | one or more, one primary | 41 |
| procedural_vehicle | exactly one | 12 |
| forum_posture | exactly one | 8 |
| jurisdiction_overlays | one or more (federal_baseline always) | 65 |
| modifiers | zero or more | 17 |

An LLM classifies more reliably when it answers each axis separately and cites
the source span for each answer, and reviewers can correct one axis without
redoing the rest. Budget premiums then compose per axis on top of the existing
`epli_employment_defense` line in `config/budget-driver-taxonomy.v1.json`.

## The tree

1. **A. Scope.** Is the dispute about an employment, applicant, contractor
   classification, union, or benefits relationship? No: route out. Unclear:
   human review.
2. **B. Representation.** Employer, individual manager, insurer, or employee?
   Always needs human confirmation.
3. **C. Forum and vehicle.** From the latest filed document, pick the forum and
   the vehicle (demand, agency charge, single, multi, class, collective,
   hybrid, PAGA, systemic, individual, mass, or labor arbitration).
    - PAGA requires California work location.
    - 2 to 9 named plaintiffs without class language is `multi_plaintiff`;
      10 or more goes to human review.
    - Record an arbitration agreement even when the case is in court.
4. **D. Claim types.** Map each count to a claim type by its signals, then
   disambiguate:
    - Retaliation splits by what the employee complained about:
      discrimination, pay, fraud or safety to an agency, or group working
      conditions (NLRA).
    - Termination with no protected trait: contract if a written agreement
      exists, otherwise public-policy tort.
    - Leave denial plus disability: both FMLA and ADA types.
    - Pay gap by sex: equal pay; by other traits: disparate treatment.
    - AI screening: AI hiring tools plus disparate impact.
    - Union-represented contract claim: LMRA 301 (preemption check).
   Primary claim: the claim that defines the group in class, collective, PAGA
   or systemic cases; otherwise the claim with the broadest discovery, ties to
   the first count pled.
5. **E. Jurisdiction overlays.** Always add `federal_baseline`, then every
   overlay whose `applies_when` matches the work location or a pleaded statute
   (not just the venue). NYC overlays need NYC work location. Multi-state
   classes get one overlay set per state.
6. **F. Modifiers.** Extract each modifier level with a source span.
   `fee_shift_exposure` is true when any chosen claim or overlay shifts fees.
   Anything unsupported is `not_elicited` with an assumption note, never a
   silent default.
7. **G. Fail closed.** Without human confirmation of matter family,
   representation posture and principal party roles, produce hours-only or a
   broad range, never an amount budget.

## Known gaps

- The existing `claim_type` driver has 4 levels; 20 catalog types map to
  `null` and need new levels or a separate driver.
- Proposed modifiers carry direction only. Multipliers need sourced or reviewed
  calibration before use.
- Overlay legal summaries must be refreshed at least annually (California and
  New York change every January).

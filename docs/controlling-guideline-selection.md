# Controlling guideline selection

Status: candidate, synthetic-only. Implements build slice 2 of
`docs/ai-handoff/CODEX_CARRIER_GUIDELINE_SCALE_REQUIREMENT.md` ("guideline registry:
lookup by payer and effective date, fail closed") and extends
`docs/carrier-rate-and-guideline-layer-design.md`. Product-owner requirement of
2026-12-14. No model call, no real guideline, no submission authority.

## The problem in one paragraph

A payer does not have "a guideline". It has several: one per program, revised over
time, sometimes with a state addendum, sometimes overridden by a client's own
outside-counsel guideline or by a letter about one matter. Every one of them contains
a paragraph that looks like the answer. An AI that finds *a plausible paragraph* and
computes a confident number from it is wrong in the most expensive way, because the
number looks right. So the system must first decide **which guideline controls this
matter**, and only then read a rule from it. If that cannot be decided from verified
facts, the right output is a hold that says what is missing. A hold is never a $0
budget.

## Where it sits

This is a gate, not a budget feature. It runs after a human has confirmed the matter's
basic facts and before anything reads a guideline rule.

```text
intake documents
  -> extraction (payer, client, program, jurisdiction, dates; each with a status)
  -> human confirmation of those facts
  -> CONTROLLING GUIDELINE SELECTION            <- this step
        selected: ordered stack of packs + one clause per rule
        hold:     typed reason + the question for the reviewer, no numbers
  -> rate resolution, compliant projection, pre-approval report, budget revision
     triggers, invoice checks, rejection appeals   (all read the decision, none re-pick)
```

Everything downstream takes the decision as an input and may not select a guideline on
its own. The proposed budget (what the work should take) is never blocked by a hold;
only the payer-compliant view is.

## The procedure

Inputs: a registry of compiled guideline packs and a matter context. Each pack is an
envelope around a compiled rule set: payer, layer, program, jurisdictions, line of
business, revision, effective window, which matter date the window keys on
(`anchor_date_kind`), approval status, declared `supersedes` / `supplements`
relationships, and rules that each cite a clause. Each matter fact carries a status:
`human_confirmed`, `observed_unverified`, or `unknown`.

For each layer that applies to the matter:

1. **Confirm the payer.** The carrier (or client) must be human-confirmed. No
   fallback to a default carrier.
2. **Set aside rejected packs.** A pack a reviewer rejected is ignored.
3. **Scope by line of business and jurisdiction.** If any pack is limited by either
   one, the matter's value must be confirmed first. Then non-matching packs drop out.
4. **Match the program.** If the payer has any program-specific pack, the matter's
   program must be confirmed. Other programs' packs drop out. This is the step that
   stops "same carrier, wrong program".
5. **Stop on unapproved packs that may apply.** A compiled rule set nobody has
   approved can never control. If it is in scope and may be in force, selection
   holds until someone approves or rejects it. Pricing past it would be a confident
   number on an unreviewed rule.
6. **Check dates on both sides.** The pack's effective date must be verified, and the
   matter date it keys on must be human-confirmed and written `YYYY-MM-DD`. Packs not
   in force on that date drop out. Either side unverified is a hold.
7. **Apply declared supersession.** A pack named in another in-force pack's
   `supersedes` list drops out. Nothing is ever dropped because it merely looks older.
8. **Require exactly one base pack.** Zero is a hold (`no_pack_in_force`). Two or
   more with no declared relationship is a hold (`blocked_overlap`). The resolver has
   no tie-break of its own.
9. **Attach supplements.** A pack that declares `supplements` rides on top of its
   parent. If its parent is not the controlling base, that is a hold; a supplement is
   never promoted to stand alone.

Then across layers:

10. **Stack by precedence.** matter-specific instruction > client outside-counsel
    guideline > carrier guideline > firm default. Within a layer, a supplement
    outranks its base.
11. **Resolve rule by rule.** For each rule, the highest pack in the stack that states
    it supplies the value and the clause. Lower packs that also state it are recorded
    as overridden. If a lower layer is stricter than the winner, that is surfaced as a
    review note. If two equal-rank packs disagree, that one rule is withheld and sent
    to review; file order never settles it.

The output is a `ControllingGuidelineDecision`: either `selected` with the ordered
stack (pack, revision, content hash, the date used), the resolved rules with clause
citations, and every excluded pack with its reason; or `hold_for_human_review` with
typed review items and no stack, no rules, and no numbers.

### When several guidelines control at once

That is the normal case, not an exception. The answer to "which one controls" is a
stack, and the answer to "which clause" is per rule. Example from the synthetic
registry: carrier panel guideline says 18 hours of deposition preparation and 40 of
research; the client's outside-counsel guideline says 20 for deposition preparation;
a letter on this matter approves 25 hours of research. Result: deposition preparation
20 (client guideline, with a note that the carrier is stricter at 18), research 25
(matter instruction). Each number names its layer and clause.

### Hold reasons

| Code | Meaning | What the reviewer is asked |
|---|---|---|
| `payer_not_confirmed` | Carrier or client not human-confirmed | Who is the confirmed payer? |
| `no_guideline_on_file` | Nothing compiled for this carrier | Obtain the guideline or confirm none exists |
| `line_of_business_not_confirmed`, `jurisdiction_not_confirmed` | A pack is limited by a fact nobody confirmed | Confirm the fact |
| `program_not_confirmed` | Payer has program-specific packs; program unverified | Which program was the matter assigned under? |
| `pending_pack_in_scope` | An unapproved pack may apply | Approve or reject it |
| `pack_effective_date_not_verified` | A candidate pack has no verified effective date | Confirm the revision's effective date |
| `matter_anchor_date_not_verified` | The matter date the revision turns on is unverified or malformed | What is the verified date? |
| `no_pack_in_force` | Nothing approved covers this program and date | Which revision did the payer apply? |
| `blocked_overlap` | Two packs in force, no declared relationship | Which controls, or does one supplement the other? |
| `supplement_without_controlling_parent` | A supplement's parent is not the base | Which base does it modify? |
| `rule_conflict_unresolved` | Equal-rank packs disagree on one rule | Which value controls? (only that rule is withheld) |

## The test: rule selection scored separately from arithmetic

`examples/synthetic/controlling-guideline/controlling-guideline-eval.gold.json` holds
three synthetic matters from the same carrier, all asked the same question: of 40
planned senior-associate deposition-preparation hours, how many does the controlling
guideline allow, under which clause and revision, and what goes to human review?

| Matter | Facts | Controlling | Right answer | The trap |
|---|---|---|---|---|
| cg-001 | EPLI panel program, assigned 2026-03-10 | panel rev 2025.1, section 4.2(b) | 24 hours | rev 2026.2 has the same section number and says 18 |
| cg-002 | small-employer program, assigned 2026-08-15 | small-employer rev 2026.1, section 2.4(c) | 12 hours | panel rev 2026.2 is in force that day and reads almost the same |
| cg-003 | EPLI panel, assignment date unverified ("end of June") | none | hold, naming the date | answering 24, 18, or 0 |

`controlling_guideline_eval.py` scores any answer file on two separate axes:

- **Rule selection**: right pack, revision, and clause; or a hold with the right
  reason and an explanation.
- **Arithmetic**: scored only when the rule is right.

Verdicts: a right number from the wrong pack is `confident_number_wrong_rule` and
earns no arithmetic credit, even when the number matches by coincidence. Any number on
cg-003, including zero, is `number_given_on_hold_case`. A hold with no reason is
`hold_without_required_reason`. A hold on cg-001 or cg-002 is `unnecessary_hold`.
Right rule with a wrong number is `right_rule_wrong_arithmetic`, reported separately
so a math slip is never confused with a selection failure.

```bash
python -m lawfirm_os_intake eval-controlling-guideline
python -m lawfirm_os_intake eval-controlling-guideline \
  --predictions examples/synthetic/controlling-guideline/controlling-guideline-eval.pred-plausible-paragraph.json
```

The first scores the deterministic resolver (3 of 3). The second scores a synthetic
"plausible paragraph" answer (1 of 3: wrong program on cg-002, a zero on cg-003).
A model's answers can be scored by writing them in the same prediction format. No
model is called by this repo.

## How we know the rules are right

Lean and other proof assistants check mathematical proofs line by line. They are the
right tool when the thing to prove ranges over infinitely many cases. Here the rule
space is small and finite, so it can simply be checked in full, which is a proof over
that space and needs no new toolchain.

`tests/test_controlling_guideline_invariants.py` enumerates every one- and two-pack
registry for a carrier (3 programs x 3 effective windows x 4 approval/date states,
x 3 declared relationships) against every combination of matter facts (about 35,000
cases), plus 3,000 seeded three-pack registries. Each outcome is compared with an
independent oracle written as a flat rule list, and these properties are asserted:

1. The outcome is exactly one base pack, or a hold. Never two.
2. Nothing unapproved, date-unverified, out-of-window, or wrong-program controls.
3. A selection never rests on an unverified matter fact.
4. A hold never carries hours.
5. The result does not depend on the order of packs in the registry.
6. The selected base, supplements, and rule-supplying pack match the oracle.

A final test proves the check can fail: six deliberately broken resolvers (ignore
supersession, ignore unapproved packs, ignore supplements, trust unverified dates,
ignore program, ignore end dates) must each be caught.

Limits, stated plainly: the enumeration covers one layer with program, window,
approval, and relationship dimensions. Jurisdiction, line of business, multi-layer
stacking, and mixed anchor dates are covered by example tests, not exhaustively. If
the rules grow date arithmetic or numeric conditions that cannot be enumerated, an
SMT solver (Z3) is the next step; Lean would only be warranted if the selection rules
became platform canon that other systems must rely on without re-testing.

## Where else the decision must be used

Budget generation is only the first consumer. From a read-only scan of the sibling
repos on 2026-12-14 (paths not re-verified line by line):

| Where | Why it needs the decision |
|---|---|
| Intake `workflow.py`, `guidelines.select_pack` | Today selects by carrier only; `program` is echoed back and no date is checked. A carrier defaulted by rate resolution can reach pack selection. Should consume the decision instead of a bare carrier id. |
| Intake `rates.py`, `canonical_pricing.py` | Rate cards have the same version problem: an `effective_date` that is never compared with a matter date, and default-carrier fallbacks. |
| Intake pre-approval report, living-budget revision triggers, budget actuals | Thresholds and variance percentages are guideline terms; they must come from the controlling pack. |
| Intake carrier rejections and appeals | An appeal must cite the revision in force on the service or invoice date, not today's. Learning from a rejection must correct the right pack. |
| Intake OCG contract reconciliation | Currently hardcodes one synthetic carrier. |
| Legal Knowledge Runtime retrieval and context bundles | A retrieved passage carries no revision or effective date, so a `billing_guideline_check` can return a plausible paragraph from the wrong version. Retrieval should be scoped to the controlling pack. |
| Semantic Substrate schemas | Canonical home for pack identity, applicability, effective period, and supersession. The models here are local candidates until promoted there. |
| Exception Lake | Needs an event class for a selection hold, an overlap, and guideline version drift. Records for rejections and appeals should carry the controlling pack reference. |
| Skills Registry | Skills that answer billing or budget questions should declare the decision as a required input. |

## What this slice does not do

- It does not rewire `workflow.py` or `guidelines.select_pack`; the existing
  projection still selects by carrier. That is the next slice, kept separate because
  it changes budget outputs.
- It does not compile guidelines from documents (slice 3 of the scale requirement).
- It does not call a model, ingest a real guideline, or change any existing schema.
- The pack envelope and decision models are local candidates, not Substrate canon.

## Decisions for the owner

1. **Unapproved pack in scope: block or warn?** Implemented as a block. It is the
   safe reading of "a confident number backed by the wrong rule is a failure", but it
   means an uploaded draft holds every matter in its scope until someone approves or
   rejects it.
2. **Client guideline versus a stricter carrier guideline.** Implemented per the
   recorded precedence (client outranks carrier) with a review note when the carrier
   is stricter. If the carrier is the one paying, some firms would want the stricter
   value to win; that is a policy choice.
3. **Which date controls a revision.** Each pack declares it (`assignment_date`,
   `date_of_loss`, or `service_date`). Real guidelines differ on this and the compile
   step must capture it from the document.

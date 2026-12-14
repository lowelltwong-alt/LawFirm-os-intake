"""Exhaustive check of the controlling-guideline selection rules.

Instead of trusting a handful of examples, this enumerates every combination of
two guideline packs for one carrier (program, effective window, approval state,
date-verification state, declared relationship) against every combination of
matter facts (program confirmed or not, date early, late, or unverified), plus a
seeded sample of three-pack registries. Every outcome is compared with an
independent oracle written as a flat list of rules, and the safety properties are
asserted directly:

1. The outcome is always exactly one controlling base pack, or a hold. Never two.
2. Nothing unapproved, date-unverified, out-of-window, or wrong-program ever controls.
3. A selection never rests on an unverified matter fact.
4. A hold never carries hours.
5. The outcome does not depend on the order packs appear in the registry.
6. The selected base, its supplements, and the pack that supplies the rule all
   match the oracle, so a resolver that picks a different pack is caught.

The last test proves the check has teeth: deliberately broken resolvers (ignore
supersession, ignore unapproved packs, ignore supplements, trust unverified
dates) must each be caught.
"""

import itertools
import random

import pytest

from lawfirm_os_intake.controlling_guideline import (
    GuidelinePackRegistry,
    MatterGuidelineContext,
    answer_allowed_hours,
    resolve_controlling_guidelines,
)

CARRIER = "synthetic-carrier-x"
PROGRAMS = (None, "p1", "p2")
WINDOWS = (("2026-01-01", "2026-06-30"), ("2026-07-01", None), ("2026-01-01", None))
STATES = (
    ("human_approved", "verified"),
    ("pending_review", "verified"),
    ("human_approved", "unverified"),
    ("pending_review", "unverified"),
)
VARIANTS = tuple(itertools.product(PROGRAMS, WINDOWS, STATES))
RELATIONS = ("none", "supersedes_first", "supplements_first")
PROGRAM_FACTS = (("p1", "human_confirmed"), ("p1", "observed_unverified"), (None, "unknown"))
DATE_FACTS = (
    ("2026-03-01", "human_confirmed"),
    ("2026-09-01", "human_confirmed"),
    ("2026-03-01", "observed_unverified"),
)
RULE_KEY = "task_role_hour_cap:L330:senior_associate"


def _pack(index: int, variant, relation: str = "none") -> dict:
    program, (start, end), (approval, date_status) = variant
    pack = {
        "pack_id": f"pack-{index}",
        "layer": "carrier_guideline",
        "payer_id": CARRIER,
        "program": program,
        "revision": f"r{index}",
        "effective_from": start,
        "effective_to": end,
        "effective_date_status": date_status,
        "approval_status": approval,
        "source_document_ref": f"synthetic://invariant/pack-{index}",
        "rules": [
            {
                "rule_id": f"rule-{index}",
                "rule_key": RULE_KEY,
                "rule_type": "task_role_hour_cap",
                "value": 10 + index,
                "unit": "hours",
                "clause": {"section": str(index), "quote": "synthetic"},
            }
        ],
    }
    if relation == "supersedes_first":
        pack["supersedes"] = ["pack-0"]
    elif relation == "supplements_first":
        pack["supplements"] = "pack-0"
    return pack


def _registry(packs: list[dict]) -> GuidelinePackRegistry:
    return GuidelinePackRegistry.model_validate(
        {"registry_id": "invariant", "version": "0", "packs": packs}
    )


def _context(program_fact, date_fact) -> MatterGuidelineContext:
    return MatterGuidelineContext.model_validate(
        {
            "matter_id": "synthetic-matter-invariant",
            "carrier": {"value": CARRIER, "status": "human_confirmed"},
            "program": {"value": program_fact[0], "status": program_fact[1]},
            "dates": {"assignment_date": {"value": date_fact[0], "status": date_fact[1]}},
        }
    )


def _comparable(decision) -> dict:
    payload = decision.model_dump()
    payload.pop("registry_content_hash")
    payload["excluded_packs"] = sorted(payload["excluded_packs"], key=lambda p: p["pack_id"])
    return payload


def _in_window(pack: dict, anchor: str) -> bool:
    return pack["effective_from"] <= anchor and (
        pack["effective_to"] is None or anchor <= pack["effective_to"]
    )


def _oracle(packs: list[dict], program_fact, date_fact):
    """Independent statement of the rules: returns "hold" or (base, supplements, winner)."""

    program, program_ok = program_fact[0], program_fact[1] == "human_confirmed"
    anchor, date_ok = date_fact[0], date_fact[1] == "human_confirmed"
    if any(pack["program"] for pack in packs) and not program_ok:
        return "hold"
    scoped = [pack for pack in packs if pack["program"] in (None, program)]
    approved = [pack for pack in scoped if pack["approval_status"] == "human_approved"]
    for pack in scoped:
        if pack["approval_status"] == "human_approved":
            continue
        if pack["effective_date_status"] != "verified" or not date_ok or _in_window(pack, anchor):
            return "hold"  # an unapproved pack that may be in force blocks
    if any(pack["effective_date_status"] != "verified" for pack in approved):
        return "hold"
    if approved and not date_ok:
        return "hold"
    in_force = [pack for pack in approved if _in_window(pack, anchor)]
    superseded = {ref for pack in in_force for ref in pack.get("supersedes", [])}
    remaining = [pack for pack in in_force if pack["pack_id"] not in superseded]
    bases = [pack for pack in remaining if not pack.get("supplements")]
    supplements = [pack for pack in remaining if pack.get("supplements")]
    if len(bases) != 1:
        return "hold"
    if any(pack["supplements"] != bases[0]["pack_id"] for pack in supplements):
        return "hold"
    if len(supplements) > 1:
        winner = None  # equal-precedence supplements with different values: rule withheld
    else:
        winner = (supplements or bases)[0]["pack_id"]
    return (bases[0]["pack_id"], sorted(pack["pack_id"] for pack in supplements), winner)


def _assert_invariants(
    packs: list[dict], program_fact, date_fact, resolve=resolve_controlling_guidelines
) -> str:
    context = _context(program_fact, date_fact)
    # Constructing the decision already enforces "one base per layer or a hold" (1):
    # the model validator rejects anything else.
    decision = resolve(_registry(packs), context)
    reordered = resolve(_registry(list(reversed(packs))), context)
    assert _comparable(decision) == _comparable(reordered)  # (5)

    answer = answer_allowed_hours(
        decision, task_id="L330", role="senior_associate", planned_hours=40
    )
    by_id = {pack["pack_id"]: pack for pack in packs}
    program_confirmed = program_fact[1] == "human_confirmed"
    date_confirmed = date_fact[1] == "human_confirmed"
    expected = _oracle(packs, program_fact, date_fact)

    if decision.status == "hold_for_human_review":
        assert expected == "hold"  # (6) no needless holds
        assert decision.controlling_stack == [] and decision.resolved_rules == []
        assert answer.status == "hold_for_human_review"
        assert answer.allowed_hours is None and answer.cap_hours is None  # (4)
        return "hold"

    assert expected != "hold"  # (6) never selects where the rules say hold
    assert date_confirmed  # (3) every pack here keys on the assignment date
    bases = [ref for ref in decision.controlling_stack if ref.role_in_layer == "base"]
    assert len(bases) == 1  # (1)
    for ref in decision.controlling_stack:
        pack = by_id[ref.pack_id]
        assert pack["approval_status"] == "human_approved"  # (2)
        assert pack["effective_date_status"] == "verified"  # (2)
        assert _in_window(pack, date_fact[0])  # (2)
        if pack["program"] is not None:
            assert program_confirmed and pack["program"] == program_fact[0]  # (2), (3)
    expected_base, expected_supplements, expected_winner = expected
    assert bases[0].pack_id == expected_base  # (6)
    assert (
        sorted(r.pack_id for r in decision.controlling_stack if r.role_in_layer == "supplement")
        == expected_supplements
    )
    if expected_winner is None:
        assert answer.status == "hold_for_human_review" and answer.allowed_hours is None
    else:
        assert answer.status == "answered" and answer.pack_id == expected_winner  # (6)
        assert answer.cap_hours == by_id[expected_winner]["rules"][0]["value"]
        assert answer.allowed_hours == min(40, answer.cap_hours)
    return "selected"


FACTS = list(itertools.product(PROGRAM_FACTS, DATE_FACTS))


def _all_small_registries():
    for variant in VARIANTS:
        yield [_pack(0, variant)]
    for first, second, relation in itertools.product(VARIANTS, VARIANTS, RELATIONS):
        yield [_pack(0, first), _pack(1, second, relation)]


def test_every_single_and_two_pack_registry_is_safe_for_every_fact_combination():
    outcomes = {"hold": 0, "selected": 0}
    for packs in _all_small_registries():
        for program_fact, date_fact in FACTS:
            outcomes[_assert_invariants(packs, program_fact, date_fact)] += 1

    expected_total = (len(VARIANTS) + len(VARIANTS) ** 2 * len(RELATIONS)) * len(FACTS)
    assert sum(outcomes.values()) == expected_total
    # The space must exercise both outcomes heavily, or the check proves nothing.
    assert outcomes["selected"] > 500 and outcomes["hold"] > 5000


def test_seeded_sample_of_three_pack_registries_is_safe():
    rng = random.Random(20261214)
    # Weight toward approved, verified packs so the sample reaches real selections
    # (supersession chains, supplements, conflicts) and is not all easy holds.
    weighted = [v for v in VARIANTS for _ in range(8 if v[2] == STATES[0] else 1)]
    selected = 0
    for _ in range(3000):
        packs = [
            _pack(0, rng.choice(weighted)),
            _pack(1, rng.choice(weighted), rng.choice(RELATIONS)),
            _pack(2, rng.choice(weighted), rng.choice(RELATIONS)),
        ]
        program_fact, date_fact = rng.choice(FACTS)
        selected += _assert_invariants(packs, program_fact, date_fact) == "selected"
    assert selected > 150


def _broken(transform):
    """A resolver that quietly rewrites the registry before resolving."""

    def resolve(registry, context):
        packs = [transform(dict(pack)) for pack in registry.model_dump()["packs"]]
        return resolve_controlling_guidelines(
            _registry([pack for pack in packs if pack is not None]), context
        )

    return resolve


BROKEN_RESOLVERS = {
    "ignores_supersession": _broken(lambda p: {**p, "supersedes": []}),
    "ignores_unapproved_packs": _broken(
        lambda p: p if p["approval_status"] == "human_approved" else None
    ),
    "treats_supplements_as_standalone": _broken(lambda p: {**p, "supplements": None}),
    "trusts_unverified_effective_dates": _broken(
        lambda p: {**p, "effective_date_status": "verified"}
    ),
    "ignores_program": _broken(lambda p: {**p, "program": None}),
    "ignores_end_dates": _broken(lambda p: {**p, "effective_to": None}),
}


@pytest.mark.parametrize("name", sorted(BROKEN_RESOLVERS))
def test_the_exhaustive_check_catches_a_deliberately_broken_resolver(name):
    resolve = BROKEN_RESOLVERS[name]

    def survives() -> bool:
        for packs in _all_small_registries():
            for program_fact, date_fact in FACTS:
                try:
                    _assert_invariants(packs, program_fact, date_fact, resolve=resolve)
                except (AssertionError, ValueError):
                    return False
        return True

    assert not survives(), f"broken resolver {name!r} passed every invariant"

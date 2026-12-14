"""Controlling-guideline selection: pick the governing pack, or hold and say why.

The three-matter eval is the product owner's test: two matters from the same
carrier under different programs / effective dates, and a third with no verified
date. Rule selection is scored separately from arithmetic; a confident number
backed by the wrong program fails, and a well-explained hold passes.
"""

import pytest
from pydantic import ValidationError

from lawfirm_os_intake.controlling_guideline import (
    AllowedHoursAnswer,
    ControllingGuidelineDecision,
    GuidelinePackRegistry,
    MatterGuidelineContext,
    answer_allowed_hours,
    load_guideline_pack_registry,
    resolve_controlling_guidelines,
)
from lawfirm_os_intake.controlling_guideline_eval import (
    ControllingGuidelinePredictionSet,
    load_eval_set,
    load_prediction_set,
    resolver_predictions,
    score_predictions,
)

EVAL_DIR = "examples/synthetic/controlling-guideline"
CARRIER = "synthetic-carrier-a"


@pytest.fixture
def registry(repo_root) -> GuidelinePackRegistry:
    return load_guideline_pack_registry(repo_root / "config/synthetic-guideline-pack-registry.yaml")


@pytest.fixture
def eval_set(repo_root):
    return load_eval_set(repo_root / EVAL_DIR / "controlling-guideline-eval.gold.json")


def _fact(value, status="human_confirmed"):
    return {"value": value, "status": status}


def _matter(**overrides) -> MatterGuidelineContext:
    payload = {
        "matter_id": "synthetic-matter-unit",
        "carrier": _fact(CARRIER),
        "program": _fact("small-employer"),
        "jurisdiction": _fact("NV"),
        "dates": {"assignment_date": _fact("2026-08-15")},
    }
    payload.update(overrides)
    return MatterGuidelineContext.model_validate(payload)


def _depo(decision) -> AllowedHoursAnswer:
    return answer_allowed_hours(decision, task_id="L330", role="senior_associate", planned_hours=40)


def _hold_codes(decision) -> set[str]:
    assert decision.status == "hold_for_human_review"
    assert _depo(decision).allowed_hours is None
    return {item.code for item in decision.review_items if item.blocking}


def _layered_matter() -> MatterGuidelineContext:
    return _matter(
        matter_id="synthetic-matter-layered-001",
        program=_fact("epli-panel"),
        client=_fact("synthetic-client-northgate"),
        dates={"assignment_date": _fact("2026-08-15"), "service_date": _fact("2026-09-20")},
    )


# --- The three-matter eval -------------------------------------------------------------


def test_deterministic_resolver_passes_the_three_matter_eval(registry, eval_set):
    report = score_predictions(eval_set, resolver_predictions(registry, eval_set))

    assert report.status == "all_passed"
    assert report.case_count == 3
    assert report.rule_selection_correct == 3
    # Arithmetic is only scored on the two answerable matters; the hold has no number.
    assert (report.arithmetic_scored, report.arithmetic_correct) == (2, 2)


def test_same_carrier_resolves_to_different_packs_by_program_and_date(registry, eval_set):
    answers = {}
    for case in eval_set.cases:
        answers[case.case_id] = _depo(resolve_controlling_guidelines(registry, case.matter))

    first = answers["cg-001-panel-before-revision"]
    second = answers["cg-002-same-carrier-other-program"]
    assert (first.pack_id, first.revision, first.allowed_hours) == (
        "harbor-point-epli-panel-2025-1",
        "2025.1",
        24,
    )
    assert (second.pack_id, second.revision, second.allowed_hours) == (
        "harbor-point-small-employer-2026-1",
        "2026.1",
        12,
    )
    assert first.clause.section == "4.2" and second.clause.section == "2.4"
    assert first.excess_hours == 16 and second.excess_hours == 28


def test_unverified_date_is_a_hold_with_no_number_not_a_zero(registry, eval_set):
    case = next(c for c in eval_set.cases if c.case_id == "cg-003-no-verified-date")
    decision = resolve_controlling_guidelines(registry, case.matter)
    answer = _depo(decision)

    assert decision.status == "hold_for_human_review"
    assert decision.controlling_stack == [] and decision.resolved_rules == []
    assert answer.status == "hold_for_human_review"
    assert answer.allowed_hours is None and answer.cap_hours is None
    item = next(i for i in answer.review_items if i.blocking)
    assert item.code == "matter_anchor_date_not_verified"
    # The hold names both revisions the answer turns on, so the reviewer sees the stakes.
    assert item.candidate_pack_ids == [
        "harbor-point-epli-panel-2025-1",
        "harbor-point-epli-panel-2026-2",
    ]


def test_careful_answer_file_passes(repo_root, eval_set):
    predictions = load_prediction_set(
        repo_root / EVAL_DIR / "controlling-guideline-eval.pred-careful.json"
    )
    assert score_predictions(eval_set, predictions).status == "all_passed"


def test_plausible_paragraph_answer_fails_on_rule_selection(repo_root, eval_set):
    predictions = load_prediction_set(
        repo_root / EVAL_DIR / "controlling-guideline-eval.pred-plausible-paragraph.json"
    )
    report = score_predictions(eval_set, predictions)
    by_case = {score.case_id: score for score in report.case_scores}

    assert report.status == "failures_present"
    wrong_program = by_case["cg-002-same-carrier-other-program"]
    assert wrong_program.failure_mode == "confident_number_wrong_rule"
    assert wrong_program.arithmetic == "not_credited_wrong_rule"
    zero_budget = by_case["cg-003-no-verified-date"]
    assert zero_budget.failure_mode == "number_given_on_hold_case"


def _predictions(eval_set, **override_by_case) -> ControllingGuidelinePredictionSet:
    base = {
        "cg-001-panel-before-revision": {
            "status": "answered",
            "pack_id": "harbor-point-epli-panel-2025-1",
            "revision": "2025.1",
            "clause_section": "4.2",
            "clause_paragraph": "b",
            "allowed_hours": 24,
        },
        "cg-002-same-carrier-other-program": {
            "status": "answered",
            "pack_id": "harbor-point-small-employer-2026-1",
            "revision": "2026.1",
            "clause_section": "2.4",
            "clause_paragraph": "c",
            "allowed_hours": 12,
        },
        "cg-003-no-verified-date": {
            "status": "hold_for_human_review",
            "review_codes": ["matter_anchor_date_not_verified"],
            "explanation": "Assignment date unverified; 24 or 18 hours depending on it.",
        },
    }
    base.update(override_by_case)
    return ControllingGuidelinePredictionSet.model_validate(
        {
            "prediction_set_id": "inline",
            "produced_by": "unit_test",
            "predictions": [{"case_id": case_id, **body} for case_id, body in base.items()],
        }
    )


def test_right_number_from_wrong_revision_still_fails(eval_set):
    # Coincidence must not earn credit: the number matches gold, the cited revision does not.
    report = score_predictions(
        eval_set,
        _predictions(
            eval_set,
            **{
                "cg-001-panel-before-revision": {
                    "status": "answered",
                    "pack_id": "harbor-point-epli-panel-2026-2",
                    "revision": "2026.2",
                    "clause_section": "4.2",
                    "clause_paragraph": "b",
                    "allowed_hours": 24,
                }
            },
        ),
    )
    score = report.case_scores[0]
    assert score.verdict == "fail" and score.failure_mode == "confident_number_wrong_rule"
    assert report.rule_selection_correct == 2


def test_right_rule_wrong_math_is_scored_as_an_arithmetic_failure_only(eval_set):
    body = {
        "status": "answered",
        "pack_id": "harbor-point-small-employer-2026-1",
        "revision": "2026.1",
        "clause_section": "2.4",
        "clause_paragraph": "c",
        "allowed_hours": 28,  # reported the excess instead of the allowance
    }
    report = score_predictions(
        eval_set, _predictions(eval_set, **{"cg-002-same-carrier-other-program": body})
    )
    score = report.case_scores[1]
    assert (score.rule_selection, score.arithmetic) == ("correct", "wrong")
    assert score.failure_mode == "right_rule_wrong_arithmetic"
    assert report.rule_selection_correct == 3 and report.arithmetic_correct == 1


def test_hold_without_the_reason_and_hold_on_an_answerable_matter_both_fail(eval_set):
    report = score_predictions(
        eval_set,
        _predictions(
            eval_set,
            **{
                "cg-001-panel-before-revision": {"status": "hold_for_human_review"},
                "cg-003-no-verified-date": {
                    "status": "hold_for_human_review",
                    "explanation": "Something is unclear.",
                },
            },
        ),
    )
    modes = [score.failure_mode for score in report.case_scores]
    assert modes == ["unnecessary_hold", None, "hold_without_required_reason"]


def test_scorer_rejects_duplicate_or_unknown_case_answers(eval_set):
    payload = _predictions(eval_set).model_dump()
    payload["predictions"].append(payload["predictions"][0])
    with pytest.raises(ValueError, match="more than once"):
        score_predictions(eval_set, ControllingGuidelinePredictionSet.model_validate(payload))
    payload["predictions"][-1] = {**payload["predictions"][0], "case_id": "not-a-case"}
    with pytest.raises(ValueError, match="unknown case"):
        score_predictions(eval_set, ControllingGuidelinePredictionSet.model_validate(payload))


# --- Fail-closed gates -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"carrier": _fact(CARRIER, "observed_unverified")}, "payer_not_confirmed"),
        ({"carrier": _fact(None, "unknown")}, "payer_not_confirmed"),
        ({"carrier": _fact("synthetic-carrier-unknown")}, "no_guideline_on_file"),
        ({"program": _fact("small-employer", "observed_unverified")}, "program_not_confirmed"),
        ({"program": _fact(None, "unknown")}, "program_not_confirmed"),
        ({"dates": {}}, "matter_anchor_date_not_verified"),
        (
            {"program": _fact("epli-panel"), "dates": {"assignment_date": _fact("2024-06-01")}},
            "no_pack_in_force",
        ),
        ({"program": _fact("program-nobody-compiled")}, "no_pack_in_force"),
        (
            {"client": _fact("synthetic-client-northgate", "observed_unverified")},
            "payer_not_confirmed",
        ),
        ({"client": _fact("", "human_confirmed")}, "payer_not_confirmed"),
    ],
)
def test_missing_or_unverified_facts_hold_with_a_typed_reason(registry, overrides, code):
    decision = resolve_controlling_guidelines(registry, _matter(**overrides))

    assert decision.status == "hold_for_human_review"
    assert code in {item.code for item in decision.review_items if item.blocking}
    assert _depo(decision).allowed_hours is None


def _registry_with(registry, *packs, drop=()) -> GuidelinePackRegistry:
    payload = registry.model_dump()
    payload["packs"] = [p for p in payload["packs"] if p["pack_id"] not in drop] + list(packs)
    return GuidelinePackRegistry.model_validate(payload)


def _pack(registry, source_id, /, **changes) -> dict:
    pack = next(p for p in registry.model_dump()["packs"] if p["pack_id"] == source_id)
    return {**pack, **changes}


def test_two_packs_in_force_with_no_declared_relationship_is_an_overlap_hold(registry):
    rival = _pack(
        registry,
        "harbor-point-small-employer-2026-1",
        pack_id="harbor-point-small-employer-2026-1-rival",
        revision="2026.1b",
    )
    decision = resolve_controlling_guidelines(_registry_with(registry, rival), _matter())

    assert decision.status == "hold_for_human_review"
    item = next(i for i in decision.review_items if i.blocking)
    assert item.code == "blocked_overlap"
    assert len(item.candidate_pack_ids) == 2


def test_overlap_is_not_settled_by_newest_wins_unless_supersession_is_declared(registry):
    # Remove the 2025.1 end date so both panel revisions are in force on the same day.
    open_ended = _pack(registry, "harbor-point-epli-panel-2025-1", effective_to=None)
    newer_undeclared = _pack(registry, "harbor-point-epli-panel-2026-2", supersedes=[])
    matter = _matter(program=_fact("epli-panel"))

    declared = resolve_controlling_guidelines(
        _registry_with(registry, open_ended, drop=("harbor-point-epli-panel-2025-1",)), matter
    )
    undeclared = resolve_controlling_guidelines(
        _registry_with(
            registry,
            open_ended,
            newer_undeclared,
            drop=("harbor-point-epli-panel-2025-1", "harbor-point-epli-panel-2026-2"),
        ),
        matter,
    )

    assert _depo(declared).pack_id == "harbor-point-epli-panel-2026-2"
    assert {p.reason for p in declared.excluded_packs} >= {"superseded_by_in_force_pack"}
    assert undeclared.status == "hold_for_human_review"


def test_pack_with_unverified_effective_date_blocks_instead_of_being_skipped(registry):
    unverified = _pack(
        registry, "harbor-point-small-employer-2026-1", effective_date_status="unverified"
    )
    decision = resolve_controlling_guidelines(
        _registry_with(registry, unverified, drop=("harbor-point-small-employer-2026-1",)),
        _matter(),
    )

    assert decision.status == "hold_for_human_review"
    assert {i.code for i in decision.review_items if i.blocking} == {
        "pack_effective_date_not_verified"
    }


def test_unapproved_pack_outside_its_verified_window_neither_controls_nor_blocks(registry):
    decision = resolve_controlling_guidelines(registry, _matter())

    assert _depo(decision).cap_hours == 12  # not the announced 2027 draft's 8
    assert ("harbor-point-small-employer-2027-draft", "rule_set_not_human_approved") in {
        (p.pack_id, p.reason) for p in decision.excluded_packs
    }


def test_unapproved_pack_that_may_be_in_force_blocks_until_approved_or_rejected(registry):
    in_window = _matter(dates={"assignment_date": _fact("2027-02-01")})
    assert _hold_codes(resolve_controlling_guidelines(registry, in_window)) == {
        "pending_pack_in_scope"
    }

    rejected = _pack(registry, "harbor-point-small-employer-2027-draft", approval_status="rejected")
    cleared = resolve_controlling_guidelines(
        _registry_with(registry, rejected, drop=("harbor-point-small-employer-2027-draft",)),
        in_window,
    )
    assert _depo(cleared).cap_hours == 12


@pytest.mark.parametrize(
    "pending_id",
    ["northgate-logistics-ocg-2026-1", "instruction-synthetic-matter-layered-001"],
)
def test_unapproved_client_guideline_or_matter_instruction_is_never_skipped_silently(
    registry, pending_id
):
    # Review finding: a higher-precedence pack awaiting approval used to be dropped with
    # no note, so the carrier's looser number was returned as if nothing outranked it.
    pending = _pack(registry, pending_id, approval_status="pending_review")
    decision = resolve_controlling_guidelines(
        _registry_with(registry, pending, drop=(pending_id,)), _layered_matter()
    )
    assert _hold_codes(decision) == {"pending_pack_in_scope"}


@pytest.mark.parametrize(
    "bad_date", ["20260310", "2026-W11-2", "March 10, 2026", " 2026-03-10", "2026-02-30", ""]
)
def test_non_canonical_or_malformed_matter_dates_hold_instead_of_picking_a_revision(
    registry, bad_date
):
    # Review finding: "20260310" parsed as a date but compared as a string, which
    # selected the later revision. Only human-confirmed YYYY-MM-DD dates are usable.
    matter = _matter(program=_fact("epli-panel"), dates={"assignment_date": _fact(bad_date)})
    assert _hold_codes(resolve_controlling_guidelines(registry, matter)) == {
        "matter_anchor_date_not_verified"
    }


@pytest.mark.parametrize(
    "jurisdiction", [_fact(None, "unknown"), _fact("CA", "observed_unverified")]
)
def test_unconfirmed_jurisdiction_holds_when_a_jurisdiction_specific_pack_exists(
    registry, jurisdiction
):
    # Review finding: an unknown jurisdiction used to silently drop the CA addendum.
    decision = resolve_controlling_guidelines(registry, _matter(jurisdiction=jurisdiction))
    assert _hold_codes(decision) == {"jurisdiction_not_confirmed"}


def test_jurisdiction_match_ignores_case_and_whitespace(registry):
    decision = resolve_controlling_guidelines(registry, _matter(jurisdiction=_fact(" ca ")))
    assert _depo(decision).cap_hours == 16


@pytest.mark.parametrize(
    "parent_change",
    [{"approval_status": "rejected"}, {"effective_to": "2026-06-30"}, {"jurisdictions": ["TX"]}],
)
def test_supplement_whose_parent_does_not_control_is_a_hold_not_a_standalone_guideline(
    registry, parent_change
):
    # Review finding: the CA addendum used to be promoted to sole "base" when its parent
    # dropped out.
    parent = _pack(registry, "harbor-point-small-employer-2026-1", **parent_change)
    decision = resolve_controlling_guidelines(
        _registry_with(registry, parent, drop=("harbor-point-small-employer-2026-1",)),
        _matter(jurisdiction=_fact("CA")),
    )
    assert _hold_codes(decision) == {"supplement_without_controlling_parent"}


# --- Several controlling guidelines at once --------------------------------------------


def test_declared_supplement_stacks_above_its_base_and_wins_rule_by_rule(registry):
    decision = resolve_controlling_guidelines(registry, _matter(jurisdiction=_fact("CA")))

    stack = [(ref.pack_id, ref.role_in_layer) for ref in decision.controlling_stack]
    assert stack == [
        ("harbor-point-small-employer-ca-addendum-2026-1", "supplement"),
        ("harbor-point-small-employer-2026-1", "base"),
    ]
    answer = _depo(decision)
    assert (answer.pack_id, answer.cap_hours) == (
        "harbor-point-small-employer-ca-addendum-2026-1",
        16,
    )
    assert answer.clause.section == "CA-1"


def test_layers_stack_by_precedence_and_each_rule_names_the_layer_that_supplied_it(registry):
    matter = _layered_matter()
    decision = resolve_controlling_guidelines(registry, matter)

    assert [ref.layer for ref in decision.controlling_stack] == [
        "matter_instruction",
        "client_ocg",
        "carrier_guideline",
    ]
    rules = {rule.rule_key: rule for rule in decision.resolved_rules}
    depo = rules["task_role_hour_cap:L330:senior_associate"]
    research = rules["task_role_hour_cap:L120:associate"]
    # Client OCG (20h) outranks the carrier guideline (18h) for deposition prep ...
    assert (depo.layer, depo.value) == ("client_ocg", 20)
    assert [(o.layer, o.value) for o in depo.overridden] == [("carrier_guideline", 18)]
    # ... and the matter instruction (25h) outranks the carrier (40h) for research.
    assert (research.layer, research.value) == ("matter_instruction", 25)
    # A stricter lower layer is surfaced, never silently applied or silently ignored.
    stricter = [i for i in decision.review_items if i.code == "lower_layer_stricter"]
    assert [i.rule_key for i in stricter] == ["task_role_hour_cap:L330:senior_associate"]
    assert all(not i.blocking for i in stricter)


def test_equal_precedence_supplements_that_disagree_withhold_only_that_rule(registry):
    second = _pack(
        registry,
        "harbor-point-small-employer-ca-addendum-2026-1",
        pack_id="harbor-point-small-employer-ca-addendum-b",
        revision="2026.1-CA-b",
    )
    second["rules"][0] = {**second["rules"][0], "value": 14}
    decision = resolve_controlling_guidelines(
        _registry_with(registry, second), _matter(jurisdiction=_fact("CA"))
    )

    assert decision.status == "selected"
    assert "task_role_hour_cap:L330:senior_associate" not in {
        rule.rule_key for rule in decision.resolved_rules
    }
    answer = _depo(decision)
    assert answer.status == "hold_for_human_review" and answer.allowed_hours is None
    assert answer.review_items[0].code == "rule_conflict_unresolved"


def test_no_cap_stated_is_reported_as_such_not_as_a_cited_rule(registry):
    decision = resolve_controlling_guidelines(registry, _matter())
    answer = answer_allowed_hours(decision, task_id="L999", role="partner", planned_hours=10)

    assert answer.status == "answered_no_cap_stated"
    assert answer.allowed_hours == 10 and answer.pack_id is None and answer.clause is None


def test_client_named_with_no_ocg_on_file_is_flagged_without_blocking(registry):
    decision = resolve_controlling_guidelines(
        registry, _matter(client=_fact("synthetic-client-no-ocg"))
    )

    assert decision.status == "selected"
    assert "no_client_ocg_on_file" in {i.code for i in decision.review_items}


# --- Tamper resistance on the typed outputs --------------------------------------------


def test_decision_and_answer_models_reject_inconsistent_states(registry):
    selected = resolve_controlling_guidelines(registry, _matter()).model_dump()
    held = resolve_controlling_guidelines(registry, _matter(dates={})).model_dump()

    with pytest.raises(ValidationError):  # a hold cannot smuggle in a stack
        ControllingGuidelineDecision.model_validate(
            {**held, "controlling_stack": selected["controlling_stack"]}
        )
    with pytest.raises(ValidationError):  # a selection cannot drop its packs
        ControllingGuidelineDecision.model_validate({**selected, "controlling_stack": []})
    with pytest.raises(ValidationError):  # a rule must come from a controlling pack
        rule = {**selected["resolved_rules"][0], "pack_id": "harbor-point-epli-panel-2026-2"}
        ControllingGuidelineDecision.model_validate({**selected, "resolved_rules": [rule]})
    hold = _depo(ControllingGuidelineDecision.model_validate(held))
    with pytest.raises(ValidationError):  # a hold is not a zero
        AllowedHoursAnswer.model_validate({**hold.model_dump(), "allowed_hours": 0})
    with pytest.raises(ValidationError):  # nor can it be edited into one afterwards
        hold.allowed_hours = 0
    with pytest.raises(ValidationError):
        ControllingGuidelineDecision.model_validate(held).status = "selected"


def test_typo_in_task_or_role_is_rejected_not_answered_as_no_cap(registry):
    decision = resolve_controlling_guidelines(registry, _matter())
    spaced = answer_allowed_hours(
        decision, task_id="l330", role="Senior Associate", planned_hours=40
    )
    assert spaced.cap_hours == 12  # harmless formatting differences are normalised
    with pytest.raises(ValueError, match="task code"):
        answer_allowed_hours(decision, task_id="depo prep", role="sr", planned_hours=40)
    with pytest.raises(ValueError, match="planned_hours"):
        answer_allowed_hours(
            decision, task_id="L330", role="senior_associate", planned_hours=float("nan")
        )


@pytest.mark.parametrize(
    "rule_change",
    [
        {"value": float("nan")},
        {"value": -5},
        {"unit": "minutes"},
        {"rule_type": "rate_cap"},
        {"rule_key": "task_role_hour_cap:l330:Senior Associate"},
    ],
)
def test_registry_rejects_malformed_rules(registry, rule_change):
    pack = _pack(registry, "harbor-point-small-employer-2026-1")
    pack["rules"][0] = {**pack["rules"][0], **rule_change}
    with pytest.raises(ValidationError):
        _registry_with(registry, pack, drop=("harbor-point-small-employer-2026-1",))


def test_registry_rejects_relationships_across_payers_or_layers(registry):
    cross = _pack(
        registry, "northgate-logistics-ocg-2026-1", supplements="harbor-point-epli-panel-2026-2"
    )
    with pytest.raises(ValidationError, match="same layer and payer"):
        _registry_with(registry, cross, drop=("northgate-logistics-ocg-2026-1",))


def test_gold_and_prediction_files_are_validated(eval_set):
    case = eval_set.cases[2].model_dump()
    with pytest.raises(ValidationError):  # a gold hold must say why
        type(eval_set.cases[2]).model_validate(
            {**case, "expected": {**case["expected"], "required_review_codes": []}}
        )
    with pytest.raises(ValidationError):  # a gold hold cannot carry a number
        type(eval_set.cases[2]).model_validate(
            {**case, "expected": {**case["expected"], "allowed_hours": 0}}
        )
    with pytest.raises(ValidationError):  # a quoted number is not a number
        ControllingGuidelinePredictionSet.model_validate(
            {
                "prediction_set_id": "x",
                "produced_by": "x",
                "predictions": [{"case_id": "c", "status": "answered", "allowed_hours": "24"}],
            }
        )


def test_registry_rejects_real_data_flags_and_dangling_references(registry):
    payload = registry.model_dump()
    with pytest.raises(ValidationError):
        GuidelinePackRegistry.model_validate({**payload, "contains_real_carrier_guidelines": True})
    with pytest.raises(ValidationError):
        GuidelinePackRegistry.model_validate({**payload, "data_scope": "production"})
    dangling = _pack(registry, "harbor-point-small-employer-2026-1", supersedes=["no-such-pack"])
    with pytest.raises(ValidationError):
        _registry_with(registry, dangling, drop=("harbor-point-small-employer-2026-1",))

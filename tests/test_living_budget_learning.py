import copy
import json
import threading
import urllib.request

import pytest

from lawfirm_os_intake.cli import main
from lawfirm_os_intake.living_budget import DEFAULT_LIVING_BUDGET_TEMPLATE, LivingBudgetInputError
from lawfirm_os_intake.living_budget_editor import (
    export_xlsx,
    read_xlsx_grid,
    save_edit,
    serve_editor,
)
from lawfirm_os_intake.living_budget_extraction import (
    DEFAULT_ARCHETYPE_CATALOG,
    build_matter_from_extraction,
    price_extraction,
)
from lawfirm_os_intake.living_budget_grounding import (
    build_grounded_matter,
    validate_extraction_grounding,
)
from lawfirm_os_intake.living_budget_learning import (
    BudgetVersionStore,
    apply_overlay,
    attribute_close_variance,
    attribute_edits,
    build_draft_budget,
    calibrate,
    parse_ledes1998b,
    render_ledes1998b,
    reprice_for_driver_change,
    select_why_prompts,
    simulate_closed_matters,
)
from lawfirm_os_intake.living_budget_learning_demo import (
    DEFAULT_LEARNING_SCENARIO,
    LEARNING_REPORT_FILENAME,
    run_learning_demo,
)
from lawfirm_os_intake.util import load_json

EXTRACTION_DIR = "examples/synthetic/labor-employment/living-budget/extraction"
RETALIATION = "le_single_plaintiff_discrimination_retaliation"


@pytest.fixture
def template(repo_root):
    return load_json(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE)


@pytest.fixture
def catalog(repo_root):
    return load_json(repo_root / DEFAULT_ARCHETYPE_CATALOG)


@pytest.fixture
def gold(repo_root):
    return load_json(repo_root / EXTRACTION_DIR / "le-intake-extraction.gold.json")


@pytest.fixture
def bundle(repo_root):
    return load_json(repo_root / EXTRACTION_DIR / "le-intake-documents.json")


@pytest.fixture
def draft(template, catalog, gold):
    built = build_matter_from_extraction(template, catalog, gold)
    return build_draft_budget(
        template, built["state"], matter_id="SYN-T-1", archetype_id=RETALIATION
    )


@pytest.fixture
def store(tmp_path, draft):
    store = BudgetVersionStore(tmp_path / "run")
    store.append(
        draft, author_kind="auto_draft", author="workflow", saved_at="2026-01-01T00:00:00Z"
    )
    return store


# --- versions -----------------------------------------------------------------


def test_draft_prices_the_most_likely_path_and_totals_reconcile(template, draft):
    assert draft["scenario_id"] == "settle_after_discovery"
    fees = sum(
        h * template["rates_by_role"][r]
        for line in draft["lines"]
        for r, h in line["hours"].items()
    )
    assert draft["totals"]["fees"] == pytest.approx(fees)
    assert draft["totals"]["total"] == pytest.approx(
        fees + sum(line["expenses"] for line in draft["lines"])
    )


def test_every_save_is_a_new_chained_version_and_history_is_never_rewritten(template, store):
    first = store.versions()[0]
    for count in (7, 8, 9):
        save_edit(template, store, drivers={"num_depositions": count}, grid={}, author="a")
    versions = store.versions()
    assert [v["version"] for v in versions] == [0, 1, 2, 3]
    assert versions[0] == first
    assert all(v["parent_hash"] == versions[i]["content_hash"] for i, v in enumerate(versions[1:]))
    assert store.verify_chain()


def test_tampering_with_a_stored_version_breaks_the_chain(template, store):
    save_edit(template, store, drivers={"num_depositions": 9}, grid={}, author="a")
    lines = store.path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    record["budget"]["lines"][0]["hours"]["partner"] = 999
    lines[0] = json.dumps(record, sort_keys=True)
    store.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert not store.verify_chain()


def test_first_version_must_be_the_automated_draft_and_only_once(tmp_path, draft):
    store = BudgetVersionStore(tmp_path / "x")
    with pytest.raises(LivingBudgetInputError):
        store.append(draft, author_kind="human_edit", author="a")
    store.append(draft, author_kind="auto_draft", author="w")
    with pytest.raises(LivingBudgetInputError):
        store.append(draft, author_kind="auto_draft", author="w")


def test_store_rejects_non_synthetic_budgets(tmp_path, draft):
    draft["data_origin"] = "firm"
    with pytest.raises(LivingBudgetInputError):
        BudgetVersionStore(tmp_path / "x").append(draft, author_kind="auto_draft", author="w")


def test_saving_with_no_change_creates_no_version(template, store):
    result = save_edit(template, store, drivers=None, grid={}, author="a")
    assert result["saved"] is False
    assert len(store.versions()) == 1


def test_human_versions_are_never_marked_adopted_or_submitted(template, store):
    save_edit(template, store, drivers={"num_depositions": 9}, grid={}, author="a")
    statuses = {v["status"] for v in store.versions()}
    assert statuses == {"proposed_for_human_review", "edited_by_human_not_submitted"}


# --- passive capture ----------------------------------------------------------


def test_driver_edit_is_attributed_to_the_driver_not_to_its_lines(template, draft):
    edited = reprice_for_driver_change(template, draft, {"num_depositions": 9})
    causes = attribute_edits(template, draft, edited)
    assert [c["cause"] for c in causes] == ["driver_count_changed"]
    assert causes[0]["driver"] == "num_depositions"
    assert causes[0]["dollar_effect"] == pytest.approx(
        edited["totals"]["total"] - draft["totals"]["total"]
    )


def test_proportional_hours_edit_on_a_count_line_implies_a_count(template, draft):
    edited = copy.deepcopy(draft)
    line = next(line for line in edited["lines"] if line["line_id"] == "L310")
    line["hours"] = {role: hours * 1.5 for role, hours in line["hours"].items()}
    cause = attribute_edits(template, draft, edited)[0]
    assert cause["cause"] == "implied_count_changed"
    assert cause["driver"] == "written_discovery_rounds"
    assert cause["implied_count"] == pytest.approx(3.0)


def test_across_the_board_cut_is_one_uniform_scaling_not_many_edits(template, draft):
    edited = copy.deepcopy(draft)
    for line in edited["lines"]:
        line["hours"] = {role: hours * 0.9 for role, hours in line["hours"].items()}
        line["expenses"] = line["expenses"] * 0.9
    causes = attribute_edits(template, draft, edited)
    assert len(causes) == 1
    assert causes[0]["cause"] == "uniform_scaling"
    assert causes[0]["factor"] == pytest.approx(0.9, abs=0.01)


def test_removed_task_and_expense_only_edits_are_recognized(template, draft):
    edited = copy.deepcopy(draft)
    for line in edited["lines"]:
        if line["line_id"] == "L190":
            line["hours"] = dict.fromkeys(line["hours"], 0.0)
        if line["line_id"] == "L340":
            line["expenses"] = 22000.0
    causes = {c["line_id"]: c["cause"] for c in attribute_edits(template, draft, edited)}
    assert causes == {"L190": "task_removed", "L340": "expense_changed"}


def test_counterfactual_same_edit_same_attribution_whatever_the_practice_context(template, draft):
    """Attribution reads only the two budgets; unrelated context cannot change it."""
    edited = reprice_for_driver_change(template, draft, {"num_depositions": 9})
    other = copy.deepcopy(template)
    other["practice_context_note"] = "a different synthetic office"
    assert attribute_edits(template, draft, edited) == attribute_edits(other, draft, edited)


# --- why questions ------------------------------------------------------------


def test_large_edit_gets_one_question_and_small_edit_gets_none(template, draft):
    big = attribute_edits(
        template, draft, reprice_for_driver_change(template, draft, {"num_depositions": 9})
    )
    prompts = select_why_prompts(template, big, budget_total_before=draft["totals"]["total"])
    assert len(prompts) == 1 and "Skip" in prompts[0]["choices"]
    small = copy.deepcopy(draft)
    small["lines"][0]["hours"]["paralegal"] += 1
    assert (
        select_why_prompts(
            template,
            attribute_edits(template, draft, small),
            budget_total_before=draft["totals"]["total"],
        )
        == []
    )


def test_question_budget_per_matter_is_enforced(template, draft):
    big = attribute_edits(
        template, draft, reprice_for_driver_change(template, draft, {"num_depositions": 12})
    )
    assert (
        select_why_prompts(
            template, big, budget_total_before=draft["totals"]["total"], prompts_already_asked=3
        )
        == []
    )


def test_overriding_a_document_supported_value_is_asked_about_even_when_small(template, draft):
    assert draft["driver_provenance"]["esi_custodians"] == "observed_support"
    edited = reprice_for_driver_change(template, draft, {"esi_custodians": 5})
    prompts = select_why_prompts(
        template,
        attribute_edits(template, draft, edited),
        budget_total_before=draft["totals"]["total"],
    )
    assert prompts and prompts[0]["triggered_by"] == ["overrides_document_supported_value"]


def test_unusual_edit_for_a_line_is_flagged_against_its_own_history(template, draft):
    edited = copy.deepcopy(draft)
    line = next(line for line in edited["lines"] if line["line_id"] == "L210")
    line["hours"] = {role: hours * 1.6 for role, hours in line["hours"].items()}
    causes = attribute_edits(template, draft, edited)
    quiet = [0.02, -0.01, 0.0, 0.03, -0.02, 0.01, 0.0, 0.02]
    prompts = select_why_prompts(
        template,
        causes,
        budget_total_before=draft["totals"]["total"],
        prior_log_ratios={"L210": quiet},
    )
    assert prompts and "unusual_for_this_line" in prompts[0]["triggered_by"]
    assert select_why_prompts(template, causes, budget_total_before=draft["totals"]["total"]) == []


# --- billing actuals ----------------------------------------------------------


def _ledes():
    return render_ledes1998b(
        "SYN-T-1",
        [
            {"kind": "F", "code": "L330", "role": "partner", "hours": 10, "amount": 4500.0},
            {"kind": "F", "code": "L330", "role": "associate", "hours": 20, "amount": 5700.0},
            {"kind": "E", "code": "L330", "amount": 1800.0},
            {"kind": "F", "code": "L110", "role": "paralegal", "hours": 5, "amount": 725.0},
        ],
    )


def test_ledes_file_aggregates_by_task_code_and_role():
    actuals = parse_ledes1998b(_ledes())
    assert actuals["matter_id"] == "SYN-T-1"
    assert actuals["by_code"]["L330"]["hours"] == {"partner": 10.0, "associate": 20.0}
    assert actuals["by_code"]["L330"]["expenses"] == 1800.0
    assert actuals["total"] == pytest.approx(12725.0)


def test_ledes_reader_fails_closed_on_bad_files():
    with pytest.raises(LivingBudgetInputError):
        parse_ledes1998b("INVOICE_DATE|X[]\n")
    with pytest.raises(LivingBudgetInputError):
        parse_ledes1998b(
            _ledes().replace("SYN-T-1|", "OTHER|", 1).replace("|SYN-T-1[]", "|OTHER[]", 1)
        )
    lines = _ledes().splitlines()
    lines[2] = lines[2].replace("[]", "|extra[]")
    with pytest.raises(LivingBudgetInputError):
        parse_ledes1998b("\n".join(lines))


def test_ledes_lines_without_a_task_code_are_counted_not_dropped():
    text = _ledes().replace("|L110|", "||")
    actuals = parse_ledes1998b(text)
    assert actuals["unmapped"] == {"lines": 1, "amount": 725.0}
    assert actuals["total"] == pytest.approx(12725.0)


# --- close-out attribution ----------------------------------------------------


def test_close_effects_sum_exactly_to_the_miss(template, catalog):
    truth = {"hours_bias": {"L330": 1.3}, "rate_drift": 1.05, "count_shift": {"num_depositions": 1}}
    for record in simulate_closed_matters(
        template, catalog, matters_per_archetype=8, seed=3, truth=truth
    ):
        assert record["effects_sum_check"] == pytest.approx(0.0, abs=0.05)
        gap = record["actual_total"] - record["auto_draft"]["budget"]
        assert sum(record["effects"].values()) == pytest.approx(gap, abs=0.1)


def test_early_settlement_is_a_path_effect_not_a_pricing_miss(template, draft):
    from lawfirm_os_intake.living_budget_learning import price_lines

    lines = price_lines(
        template,
        claims=draft["claims"],
        counts=draft["drivers"],
        categorical=draft["categorical_drivers"],
        scenario_id="early_resolution",
    )
    billed = [
        {
            "kind": "F",
            "code": line["utbms_code"],
            "role": role,
            "hours": hours,
            "amount": hours * template["rates_by_role"][role],
        }
        for line in lines
        for role, hours in line["hours"].items()
    ]
    record = attribute_close_variance(
        template,
        draft=draft,
        final=draft,
        close={"resolution_scenario": "early_resolution", "actual_counts": {}},
        actuals=parse_ledes1998b(render_ledes1998b("SYN-T-1", billed)),
    )
    assert record["largest_effect"] == "resolution_path"
    assert not record["auto_draft"]["within_tolerance"]
    assert record["auto_draft_given_path"]["within_tolerance"]
    assert record["effects"]["efficiency_hours"] == pytest.approx(0.0, abs=0.01)
    assert record["attorney_edits_helped"] is None


def test_rate_and_efficiency_effects_are_separated(template, draft):
    billed = []
    for line in draft["lines"]:
        for role, hours in line["hours"].items():
            longer = hours * (1.2 if line["utbms_code"] == "L330" else 1.0)
            billed.append(
                {
                    "kind": "F",
                    "code": line["utbms_code"],
                    "role": role,
                    "hours": longer,
                    "amount": longer * template["rates_by_role"][role] * 1.1,
                }
            )
        if line["expenses"]:
            billed.append({"kind": "E", "code": line["utbms_code"], "amount": line["expenses"]})
    record = attribute_close_variance(
        template,
        draft=draft,
        final=draft,
        close={"resolution_scenario": draft["scenario_id"], "actual_counts": {}},
        actuals=parse_ledes1998b(render_ledes1998b("SYN-T-1", billed)),
    )
    depo_fees = sum(
        h * template["rates_by_role"][r]
        for line in draft["lines"]
        if line["utbms_code"] == "L330"
        for r, h in line["hours"].items()
    )
    assert record["effects"]["efficiency_hours"] == pytest.approx(0.2 * depo_fees, rel=0.01)
    assert record["effects"]["rate"] > 0
    assert record["effects"]["resolution_path"] == 0


# --- calibration --------------------------------------------------------------

TRUTH = {
    "hours_bias": {"L330": 1.3, "L310": 0.8},
    "attorney_insight": 0.6,
    "path_probabilities": {
        RETALIATION: {
            "early_resolution": 0.1,
            "settle_after_discovery": 0.6,
            "resolved_on_msj": 0.2,
            "through_trial": 0.1,
        }
    },
}


def test_calibration_recovers_the_hidden_bias_and_leaves_unbiased_codes_alone(template, catalog):
    book = simulate_closed_matters(
        template, catalog, matters_per_archetype=40, seed=11, truth=TRUTH
    )
    overlay = calibrate(template, book, catalog=catalog)
    factors = overlay["hours_factors"]
    assert factors["L330"]["factor"] == pytest.approx(1.3, abs=0.06)
    assert factors["L310"]["factor"] == pytest.approx(0.8, abs=0.05)
    assert factors["L110"]["factor"] == pytest.approx(1.0, abs=0.05)
    assert (
        overlay["backtest"]["mean_abs_pct_error_after"]
        < overlay["backtest"]["mean_abs_pct_error_before"]
    )
    assert overlay["promotion_gate"]["eligible"]
    learned = overlay["archetypes"][RETALIATION]["scenario_probabilities"]
    prior = catalog["archetypes"][RETALIATION]["scenario_probabilities"]
    assert sum(learned.values()) == pytest.approx(1.0)
    assert learned["early_resolution"] < prior["early_resolution"]


def test_few_matters_shrink_toward_no_change_and_cannot_be_promoted(template, catalog):
    book = simulate_closed_matters(template, catalog, matters_per_archetype=2, seed=11, truth=TRUTH)
    overlay = calibrate(template, book, catalog=catalog)
    assert not overlay["promotion_gate"]["eligible"]
    assert 1.0 <= overlay["hours_factors"]["L330"]["factor"] < 1.2
    with pytest.raises(LivingBudgetInputError):
        apply_overlay(template, overlay)


def test_no_real_bias_means_no_promotion(template, catalog):
    book = simulate_closed_matters(template, catalog, matters_per_archetype=40, seed=5, truth={})
    overlay = calibrate(template, book, catalog=catalog)
    assert not overlay["promotion_gate"]["eligible"]
    assert all(abs(f["factor"] - 1.0) < 0.05 for f in overlay["hours_factors"].values())


def test_overlay_is_a_new_artifact_and_never_mutates_the_template(template, catalog):
    book = simulate_closed_matters(
        template, catalog, matters_per_archetype=40, seed=11, truth=TRUTH
    )
    overlay = calibrate(template, book, catalog=catalog)
    before = copy.deepcopy(template)
    calibrated = apply_overlay(template, overlay)
    assert template == before
    assert overlay["status"] == "candidate_not_applied"
    assert calibrated["calibration_overlay_id"] == overlay["overlay_id"]
    depo = next(t for t in calibrated["tasks"] if t["task_id"] == "L330")
    original = next(t for t in template["tasks"] if t["task_id"] == "L330")
    assert depo["per_unit_hours"]["partner"] == pytest.approx(
        original["per_unit_hours"]["partner"] * overlay["hours_factors"]["L330"]["factor"], abs=1e-3
    )


def test_calibration_is_deterministic_and_rejects_non_synthetic_records(template, catalog):
    a = simulate_closed_matters(template, catalog, matters_per_archetype=10, seed=2, truth=TRUTH)
    b = simulate_closed_matters(template, catalog, matters_per_archetype=10, seed=2, truth=TRUTH)
    assert calibrate(template, a, catalog=catalog) == calibrate(template, b, catalog=catalog)
    a[0]["data_origin"] = "firm"
    with pytest.raises(LivingBudgetInputError):
        calibrate(template, a, catalog=catalog)


# --- grounding ----------------------------------------------------------------


def test_fabricated_values_and_refs_are_caught_without_gold(repo_root, bundle, template, catalog):
    overconfident = load_json(
        repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-overconfident.json"
    )
    result = validate_extraction_grounding(bundle, overconfident)
    defects = {(d["field"], d["defect"]) for d in result["defects"]}
    assert ("employer_headcount", "stated_value_not_in_source_text") in defects
    assert ("num_depositions", "evidence_ref_does_not_resolve") in defects
    assert ("modifier:arbitration_agreement", "evidence_ref_does_not_resolve") in defects
    assert result["sanitized"]["facts"]["employer_headcount"]["status"] == "not_stated"
    priced = price_extraction(template, catalog, result["sanitized"])
    assert priced["forecast"]["outcome_status"] == "blocked_missing_facts"


def test_grounded_build_prices_only_what_traces_to_the_documents(
    repo_root, bundle, template, catalog, gold
):
    clean = build_grounded_matter(template, catalog, gold, bundle)
    assert clean["grounding"]["valid"]
    assert set(clean["grounding"]["needs_confirmation"]) == {
        "mitigation_offset_fraction",
        "plaintiff_monthly_compensation",
    }
    assert clean["state"] == build_matter_from_extraction(template, catalog, gold)["state"]

    overconfident = load_json(
        repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-overconfident.json"
    )
    unchecked = build_matter_from_extraction(template, catalog, overconfident)
    checked = build_grounded_matter(template, catalog, overconfident, bundle)
    assert unchecked["resolution"]["field_sources"]["employer_headcount"] == "observed_support"
    assert checked["resolution"]["field_sources"]["employer_headcount"] == "missing"
    assert not checked["grounding"]["valid"]


@pytest.mark.parametrize(
    "value",
    [
        ["Dana Example", "Riley Placeholder"],
        "six managers",
        {"min": None, "likely": None, "max": 128.7},
        {"min": 150, "max": 220},
        float("nan"),
        True,
    ],
)
def test_malformed_model_values_are_downgraded_instead_of_crashing_the_engine(
    bundle, template, catalog, gold, value
):
    bad = copy.deepcopy(gold)
    bad["facts"]["esi_custodians"] = {
        "status": "stated",
        "value": value,
        "evidence_ref": "doc-demand#p3",
    }
    result = validate_extraction_grounding(bundle, bad)
    assert {"field": "esi_custodians", "defect": "value_not_a_number_or_full_range"} in result[
        "defects"
    ]
    assert price_extraction(template, catalog, result["sanitized"])["forecast"] is not None


def test_derived_values_must_show_their_work_and_are_flagged_for_confirmation(bundle, gold):
    derived = copy.deepcopy(gold)
    derived["facts"]["plaintiff_monthly_compensation"] = {
        "status": "derived",
        "value": 6500,
        "evidence_ref": "doc-demand#p1",
        "quote": "annual salary at Pinecrest Distribution was $78,000",
        "derivation": "78000 / 12",
    }
    derived["facts"]["mitigation_offset_fraction"] = {"status": "not_stated"}
    result = validate_extraction_grounding(bundle, derived, require_quote=False)
    assert result["valid"]
    assert result["needs_confirmation"] == ["plaintiff_monthly_compensation"]
    del derived["facts"]["plaintiff_monthly_compensation"]["derivation"]
    assert not validate_extraction_grounding(bundle, derived)["valid"]


def test_quote_must_be_verbatim_and_conflicts_become_questions(bundle, gold):
    edited = copy.deepcopy(gold)
    edited["facts"]["employer_headcount"]["quote"] = "roughly 340 staff"
    edited["facts"]["esi_custodians"] = {
        "status": "conflicting",
        "candidates": [{"value": 4}, {"value": 9}],
    }
    result = validate_extraction_grounding(bundle, edited)
    assert {"field": "employer_headcount", "defect": "quote_not_verbatim"} in result["defects"]
    assert "esi_custodians" in result["needs_confirmation"]
    assert result["sanitized"]["facts"]["esi_custodians"]["status"] == "not_stated"


# --- editor, export, demo -----------------------------------------------------


def test_excel_export_round_trips_and_edits_made_in_excel_are_captured(template, store):
    from io import BytesIO

    from openpyxl import load_workbook

    data = export_xlsx(store)
    book = load_workbook(BytesIO(data))
    sheet = book["Budget"]
    header = [c.value for c in sheet[4]]
    row = next(r for r in sheet.iter_rows(min_row=5) if r[0].value == "L330")
    row[header.index("partner hours")].value = 60
    out = BytesIO()
    book.save(out)
    parsed = read_xlsx_grid(out.getvalue())
    result = save_edit(
        template, store, drivers=parsed["drivers"], grid=parsed["grid"], author="excel"
    )
    assert result["saved"] and result["attributions"][0]["line_id"] == "L330"
    untouched = read_xlsx_grid(export_xlsx(store))
    assert (
        save_edit(
            template, store, drivers=untouched["drivers"], grid=untouched["grid"], author="excel"
        )["saved"]
        is False
    )


def test_editor_rejects_unknown_lines_roles_and_negative_hours(template, store):
    for grid in (
        {"L999": {"hours": {"partner": 1}}},
        {"L110": {"hours": {"wizard": 1}}},
        {"L110": {"hours": {"partner": -1}}},
    ):
        with pytest.raises(LivingBudgetInputError):
            save_edit(template, store, drivers=None, grid=grid, author="a")
    with pytest.raises(LivingBudgetInputError):
        save_edit(template, store, drivers={"made_up_driver": 3}, grid={}, author="a")
    assert len(store.versions()) == 1


def test_editor_serves_on_loopback_and_saves_through_http(template, store):
    server = serve_editor(template, store.run_dir, port=0)
    assert server.server_address[0] == "127.0.0.1"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert b"Living budget editor" in urllib.request.urlopen(base + "/").read()
        request = urllib.request.Request(
            base + "/api/save",
            data=json.dumps({"drivers": {"num_depositions": 9}, "grid": {}}).encode(),
            headers={"Content-Type": "application/json"},
        )
        body = json.loads(urllib.request.urlopen(request).read())
        assert body["saved"] and body["state"]["version"] == 1 and body["why_prompts"]
        bad = urllib.request.Request(
            base + "/api/save",
            data=b'{"grid": {"L999": {}}}',
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(bad)
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
    assert len(store.versions()) == 2


def test_learning_demo_end_to_end_is_deterministic_and_side_effect_free(repo_root, tmp_path):
    first, run_dir = run_learning_demo(out_dir=tmp_path / "a")
    second, _ = run_learning_demo(out_dir=tmp_path / "b")
    assert first == second
    assert first["matter"]["version_count"] == 4 and first["matter"]["chain_verified"]
    asked = [bool(save["why_prompts_asked"]) for save in first["matter"]["saves"]]
    assert asked == [True, False, False]
    assert first["matter"]["close"]["effects_sum_check"] == pytest.approx(0.0, abs=0.05)
    for row in first["book"]["recovered_vs_hidden_truth"].values():
        assert row["learned_factor"] == pytest.approx(row["hidden_truth"], abs=0.07)
    before = first["scorecard_before"]["auto_draft_within_tolerance_given_path"]
    after = first["scorecard_after_overlay_on_fresh_matters"][
        "auto_draft_within_tolerance_given_path"
    ]
    assert after > before
    assert not any(first["side_effects"].values())
    assert (run_dir / LEARNING_REPORT_FILENAME).exists()
    with pytest.raises(LivingBudgetInputError):
        run_learning_demo(out_dir=tmp_path / "a")


def test_learning_demo_rejects_non_synthetic_scenario(repo_root, tmp_path):
    scenario = load_json(repo_root / DEFAULT_LEARNING_SCENARIO)
    scenario["contains_real_client_data"] = True
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(scenario), encoding="utf-8")
    with pytest.raises(LivingBudgetInputError):
        run_learning_demo(out_dir=tmp_path / "out", scenario_path=path)


def test_cli_learning_demo(repo_root, tmp_path, capsys):
    assert main(["living-budget-learning-demo", "--out-dir", str(tmp_path / "out")]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["version_count"] == 4
    assert printed["side_effects"]["budget_adopted"] is False

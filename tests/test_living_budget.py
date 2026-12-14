import copy

import pytest

from lawfirm_os_intake.cli import main
from lawfirm_os_intake.living_budget import (
    DEFAULT_LIVING_BUDGET_TEMPLATE,
    DEFAULT_LIVING_BUDGET_TIMELINE,
    LIVING_BUDGET_NOTES_FILENAME,
    LIVING_BUDGET_REPORT_FILENAME,
    LivingBudgetInputError,
    apply_changes,
    forecast,
    materiality,
    run_living_budget_replay,
)
from lawfirm_os_intake.util import load_json, write_json


@pytest.fixture
def template(repo_root):
    return load_json(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE)


@pytest.fixture
def timeline(repo_root):
    return load_json(repo_root / DEFAULT_LIVING_BUDGET_TIMELINE)


def _state(timeline):
    state = copy.deepcopy(timeline["initial_state"])
    state.setdefault("evidence_findings", [])
    state.setdefault("actuals_by_stage", {})
    return state


def _replay(repo_root, tmp_path, template=None, timeline=None):
    template_path = repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE
    timeline_path = repo_root / DEFAULT_LIVING_BUDGET_TIMELINE
    if template is not None:
        template_path = write_json(tmp_path / "template.json", template)
    if timeline is not None:
        timeline_path = write_json(tmp_path / "timeline.json", timeline)
    return run_living_budget_replay(
        template_path=template_path, timeline_path=timeline_path, out_dir=tmp_path / "out"
    )


def test_replay_flags_material_events_and_filters_noise(repo_root, tmp_path):
    report, run_dir = _replay(repo_root, tmp_path)
    by_id = {r["event_id"]: r for r in report["records"]}

    assert report["status"] == "reforecasts_proposed_for_human_review"
    assert report["event_count"] == 6
    assert by_id["evt-000"]["triggers"][0]["trigger"] == "T0_baseline"
    # A letter adding one possible deposition is logged, not escalated.
    assert by_id["evt-002"]["material"] is False
    assert by_id["evt-002"]["review_status"] == "logged_not_material"
    # The collective notice is a structural change that trips cost, tail, path, and cap.
    fired = {t["trigger"] for t in by_id["evt-003"]["triggers"]}
    assert {
        "T1_expected_cost",
        "T2_tail_risk",
        "T3_resolution_path",
        "T5_structural",
        "T6_carrier_cap",
    } <= fired
    assert by_id["evt-003"]["forecast"]["collective_tier_at_likely"] == "t2"
    assert any("conditional certification" in t for t in by_id["evt-003"]["proposed_agent_tasks"])
    assert (run_dir / LIVING_BUDGET_REPORT_FILENAME).exists()
    assert (run_dir / LIVING_BUDGET_NOTES_FILENAME).exists()


def test_replay_never_adopts_or_writes_outside_run_dir(repo_root, tmp_path):
    report, _ = _replay(repo_root, tmp_path)
    assert all(value is False for value in report["side_effects"].values())
    assert {r["review_status"] for r in report["records"]} <= {
        "proposed_for_human_review",
        "logged_not_material",
    }


def test_replay_is_deterministic(repo_root, tmp_path):
    first, _ = _replay(repo_root, tmp_path / "a")
    second, _ = _replay(repo_root, tmp_path / "b")
    assert first["records"] == second["records"]


def test_scenario_totals_are_monotonic(template, timeline):
    result = forecast(template, timeline["matter"], _state(timeline))
    for bound in ("low", "likely", "high"):
        totals = [result["scenario_totals"][s["scenario_id"]][bound] for s in template["scenarios"]]
        assert totals == sorted(totals)
    for scenario in result["scenario_totals"].values():
        assert scenario["low"] <= scenario["likely"] <= scenario["high"]
    assert result["p10"] <= result["p50"] <= result["p80_reserve"] <= result["p90"]


def test_more_depositions_cost_more(template, timeline):
    state = _state(timeline)
    base = forecast(template, timeline["matter"], state)
    state["drivers"]["num_depositions"] = {
        "min": 9,
        "likely": 10,
        "max": 12,
        "provenance": "human_confirmed",
    }
    more = forecast(template, timeline["matter"], state)
    assert more["expected_cost"] > base["expected_cost"]
    assert (
        more["scenario_totals"]["early_resolution"] == base["scenario_totals"]["early_resolution"]
    )


def test_intensity_multiplier_is_capped(template, timeline):
    template = copy.deepcopy(template)
    template["intensity_multipliers"]["liability_dispute"]["hotly_contested"] = 10.0
    template["intensity_multipliers"]["venue_difficulty"]["plaintiff_friendly"] = 10.0
    state = _state(timeline)
    state["categorical_drivers"]["liability_dispute"]["value"] = "hotly_contested"
    state["categorical_drivers"]["venue_difficulty"]["value"] = "plaintiff_friendly"
    capped = forecast(template, timeline["matter"], state)
    template["cumulative_intensity_cap"] = 100.0
    uncapped = forecast(template, timeline["matter"], state)
    assert (
        capped["scenario_totals"]["through_trial"]["likely"]
        < uncapped["scenario_totals"]["through_trial"]["likely"]
    )


def test_liability_updates_in_log_odds(template, timeline):
    state = _state(timeline)
    event = {
        "event_id": "x",
        "extracted_changes": {
            "evidence_findings": [
                {"finding_id": "f", "likelihood_ratio": 1.0, "evidence_ref": "x#1"}
            ]
        },
    }
    neutral, _ = apply_changes(template, state, event)
    assert forecast(template, timeline["matter"], neutral)[
        "liability_probability"
    ] == pytest.approx(0.35)
    event["extracted_changes"]["evidence_findings"][0]["likelihood_ratio"] = 3.0
    helped, _ = apply_changes(template, state, event)
    # prior odds 0.35/0.65 * 3 = 1.615 -> p = 0.6176
    assert forecast(template, timeline["matter"], helped)["liability_probability"] == pytest.approx(
        0.6176, abs=1e-4
    )


def test_actuals_replace_forecast_for_closed_stages(template, timeline):
    state = _state(timeline)
    event = {
        "event_id": "x",
        "extracted_changes": {"actuals_by_stage": {"assess": 1.0}, "stages_closed": ["assess"]},
    }
    closed, log = apply_changes(template, state, event)
    result = forecast(template, timeline["matter"], closed)
    assert result["stage_costs_at_likely"]["assess"]["fees"] == 1.0
    assert log[0]["change"] == "stage_actuals_recorded"


def test_small_changes_cannot_creep_past_review(template, timeline):
    state = _state(timeline)
    baseline = forecast(template, timeline["matter"], state)
    assert materiality(template, baseline, baseline) == []


def test_title_vii_cap_follows_headcount(template, timeline):
    state = _state(timeline)
    small = copy.deepcopy(timeline["matter"])
    small["employer_headcount"] = 50
    large = copy.deepcopy(timeline["matter"])
    large["employer_headcount"] = 900
    small_cap = forecast(template, small, state)["damages_if_liable_at_likely"][
        "compensatory_punitive"
    ]
    large_cap = forecast(template, large, state)["damages_if_liable_at_likely"][
        "compensatory_punitive"
    ]
    assert small_cap == pytest.approx(50000 * 0.6)
    assert large_cap == pytest.approx(300000 * 0.6)


def test_rejects_non_synthetic_inputs(repo_root, tmp_path, timeline):
    timeline = copy.deepcopy(timeline)
    timeline["data_origin"] = "client_matter"
    with pytest.raises(LivingBudgetInputError):
        _replay(repo_root, tmp_path, timeline=timeline)


def test_rejects_probabilities_that_do_not_sum_to_one(repo_root, tmp_path, timeline):
    timeline = copy.deepcopy(timeline)
    timeline["events"][3]["extracted_changes"]["scenario_probabilities"]["through_trial"] = 0.5
    with pytest.raises(LivingBudgetInputError):
        _replay(repo_root, tmp_path, timeline=timeline)


def test_rejects_inverted_driver_range(repo_root, tmp_path, timeline):
    timeline = copy.deepcopy(timeline)
    timeline["events"][1]["extracted_changes"]["drivers"]["num_depositions"]["min"] = 99
    with pytest.raises(LivingBudgetInputError):
        _replay(repo_root, tmp_path, timeline=timeline)


def test_cli_living_budget_replay(repo_root, tmp_path, capsys):
    code = main(
        [
            "living-budget-replay",
            "--template",
            str(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE),
            "--timeline",
            str(repo_root / DEFAULT_LIVING_BUDGET_TIMELINE),
            "--out-dir",
            str(tmp_path / "cli"),
        ]
    )
    assert code == 0
    assert '"material_event_count": 5' in capsys.readouterr().out

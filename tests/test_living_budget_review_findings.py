"""Executable findings from the independent review of the living-budget engine.

Each test states a property the engine should have and does not have yet. They are
strict expected failures: the suite stays green today, and the day a fix lands the
matching test reports XPASS and fails loudly until its marker is removed. None of
these is skipped. See docs/living-budget-review-and-learning-loop.md.
"""

import copy

import pytest

from lawfirm_os_intake.living_budget import (
    DEFAULT_LIVING_BUDGET_TEMPLATE,
    DEFAULT_LIVING_BUDGET_TIMELINE,
    LivingBudgetInputError,
    apply_changes,
    forecast,
)
from lawfirm_os_intake.living_budget_extraction import (
    DEFAULT_ARCHETYPE_CATALOG,
    price_extraction,
)
from lawfirm_os_intake.util import load_json

finding = pytest.mark.xfail(strict=True, reason="open review finding; see test docstring")


@pytest.fixture
def template(repo_root):
    return load_json(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE)


@pytest.fixture
def timeline(repo_root):
    return load_json(repo_root / DEFAULT_LIVING_BUDGET_TIMELINE)


def _states(template, timeline):
    state = copy.deepcopy(timeline["initial_state"])
    state.setdefault("evidence_findings", [])
    state.setdefault("actuals_by_stage", {})
    out = []
    for event in sorted(timeline["events"], key=lambda e: e["day"]):
        state, _ = apply_changes(template, state, event)
        out.append(copy.deepcopy(state))
    return out


@finding
def test_m1_common_random_numbers_survive_an_irrelevant_input_change(template, timeline):
    """M1. Widening a fixed driver by one millionth moves expected cost by about 1%,
    because skipping the draw for fixed drivers shifts the random stream for every
    later driver. Deltas between forecasts therefore include sampling noise."""
    state = _states(template, timeline)[0]
    base = forecast(template, timeline["matter"], state)["expected_cost"]
    nudged = copy.deepcopy(state)
    nudged["drivers"]["num_dispositive_motions"] = {"min": 1, "likely": 1, "max": 1.000001}
    moved = forecast(template, timeline["matter"], nudged)["expected_cost"]
    assert moved == pytest.approx(base, rel=1e-4)


@finding
def test_m2_actuals_on_an_unfinished_stage_do_not_lower_the_forecast(template, timeline):
    """M2. Recording $5,000 billed so far on depositions replaces the whole stage
    forecast with $5,000 and drops expected cost by tens of thousands. Estimate at
    completion needs actual-to-date plus remaining work, and a stage-closed flag."""
    state = _states(template, timeline)[4]
    base = forecast(template, timeline["matter"], state)["expected_cost"]
    state["actuals_by_stage"] = {"depositions": 5000.0}
    assert forecast(template, timeline["matter"], state)["expected_cost"] >= base - 5000.0


@finding
def test_m3_money_already_spent_stays_in_every_remaining_path(template, timeline):
    """M3. After $150,000 of discovery is billed, the early-resolution path still
    totals about $60,000 and keeps its probability. Sunk cost must be in every path,
    and paths the matter has passed must drop to zero probability."""
    state = _states(template, timeline)[5]
    state["actuals_by_stage"]["written_discovery"] = 150000.0
    result = forecast(template, timeline["matter"], state)
    assert result["scenario_totals"]["early_resolution"]["likely"] >= 150000.0


@finding
def test_m4_the_same_evidence_finding_cannot_move_liability_twice(template, timeline):
    """M4. Re-reading the same transcript adds the same finding again and liability
    goes from 0.42 to 0.63. Findings need ids that de-duplicate, and correlated
    findings should not be multiplied as if independent."""
    state = _states(template, timeline)[5]
    base = forecast(template, timeline["matter"], state)["liability_probability"]
    state["evidence_findings"].append(dict(state["evidence_findings"][-1]))
    assert forecast(template, timeline["matter"], state)["liability_probability"] == base


@finding
def test_m5_one_more_opt_in_does_not_add_tens_of_thousands(template, timeline):
    """M5. 49 to 50 opt-ins raises expected cost about 16% (a tier step). One person
    crossing a threshold trips the materiality triggers. Tiers should interpolate."""
    state = _states(template, timeline)[3]

    def cost(n):
        s = copy.deepcopy(state)
        s["drivers"]["opt_in_count"] = {"min": n, "likely": n, "max": n}
        return forecast(template, timeline["matter"], s)["expected_cost"]

    assert cost(50) / cost(49) < 1.02


@finding
def test_m6_a_dismissed_claim_can_be_removed(template, timeline):
    """M6. The change contract has ``claims_added`` only. When the FLSA collective
    claim is dismissed or decertified the budget cannot come back down."""
    state = _states(template, timeline)[3]
    event = {
        "event_id": "evt-x",
        "day": 300,
        "extracted_changes": {"claims_removed": ["flsa_collective"]},
    }
    new_state, _ = apply_changes(template, state, event)
    assert "flsa_collective" not in new_state["claims"]


@finding
def test_m7_early_resolution_cost_has_some_uncertainty(template, timeline):
    """M7. Only count drivers vary, so every early-resolution draw is the identical
    dollar figure and P10 is an exact constant. Hours per task need their own
    estimation error or the low end of the range is false precision."""
    result = forecast(template, timeline["matter"], _states(template, timeline)[0])
    early = result["scenario_totals"]["early_resolution"]
    assert early["high"] > early["low"]


@finding
def test_m8_title_vii_damages_need_a_covered_employer(template, timeline):
    """M8. With 10 employees (below the 15-employee Title VII threshold) the model
    still awards Title VII back pay and front pay."""
    matter = {**timeline["matter"], "employer_headcount": 10}
    damages = forecast(template, matter, _states(template, timeline)[0])[
        "damages_if_liable_at_likely"
    ]
    assert damages["back_pay"] == 0.0


@finding
def test_x1_a_pure_wage_claim_is_not_blocked_on_title_vii_facts(repo_root, template):
    """X1. An FLSA collective with every wage input present is still blocked on
    employer headcount and monthly compensation, which only Title VII math uses."""
    catalog = load_json(repo_root / DEFAULT_ARCHETYPE_CATALOG)
    ref = "doc#p1"
    extraction = {
        "data_origin": "synthetic",
        "archetype": {"value": "le_flsa_collective", "evidence_ref": ref},
        "modifiers": [],
        "facts": {
            "flsa_regular_hourly_rate": {"status": "stated", "value": 22.0, "evidence_ref": ref},
            "flsa_weekly_unpaid_ot_hours": {"status": "stated", "value": 2.5, "evidence_ref": ref},
            "flsa_weeks_in_lookback": {"status": "stated", "value": 156, "evidence_ref": ref},
            "opt_in_count": {"status": "stated", "value": 185, "evidence_ref": ref},
        },
    }
    assert (
        price_extraction(template, catalog, extraction)["forecast"]["outcome_status"] == "computed"
    )


@finding
def test_x2_malformed_model_output_is_rejected_not_a_crash(repo_root, template):
    """X2. A reader that returns a list of names for a count raises TypeError inside
    the engine. Model output must be validated, rejected, and turned into a question.
    (``living_budget_grounding`` does this in front of the engine.)"""
    catalog = load_json(repo_root / DEFAULT_ARCHETYPE_CATALOG)
    extraction = {
        "data_origin": "synthetic",
        "archetype": {
            "value": "le_single_plaintiff_discrimination_retaliation",
            "evidence_ref": "d#p",
        },
        "modifiers": [],
        "facts": {
            "esi_custodians": {"status": "stated", "value": ["A", "B"], "evidence_ref": "d#p"}
        },
    }
    try:
        price_extraction(template, catalog, extraction)
    except LivingBudgetInputError:
        pass

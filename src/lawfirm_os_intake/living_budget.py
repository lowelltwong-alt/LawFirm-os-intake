"""Living legal budget: deterministic re-forecast when new documents change the matter.

SYNTHETIC-ONLY proof of concept. A matter timeline is a sequence of document events.
Each event carries ``extracted_changes`` that stand in for what reading agents would
propose after human confirmation (driver updates, new claims, evidence findings,
scenario probabilities, stage actuals). For every event this module:

1. applies the changes to the matter state (append-only, with provenance);
2. re-prices the budget with the deterministic driver engine;
3. runs a seeded Monte Carlo over driver ranges and resolution scenarios;
4. updates the adverse-outcome model (log-odds liability, capped damages);
5. tests materiality against the previous forecast; and
6. emits a re-forecast record that is ``proposed_for_human_review``.

Nothing here adopts a budget, submits to a carrier, writes Lake/SQLite records,
calls a model, or gives legal advice. All numbers are synthetic.
"""

from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import digest_json, digest_text, load_json, write_json

LIVING_BUDGET_REPORT_FILENAME = "living_budget_reforecast_report.json"
LIVING_BUDGET_NOTES_FILENAME = "living_budget_reforecast_report.md"
DEFAULT_LIVING_BUDGET_TEMPLATE = (
    "examples/synthetic/labor-employment/living-budget/"
    "le-single-plaintiff-living-budget-template.json"
)
DEFAULT_LIVING_BUDGET_TIMELINE = (
    "examples/synthetic/labor-employment/living-budget/le-retaliation-to-collective-timeline.json"
)
TITLE_VII_CLAIMS = {"title_vii_retaliation", "title_vii_discrimination"}
FLSA_CLAIMS = {"flsa_overtime", "flsa_collective"}
OUTCOME_REQUIRED_MATTER_FACTS = (
    "employer_headcount",
    "plaintiff_monthly_compensation",
    "back_pay_months_to_trial",
    "front_pay_months",
    "mitigation_offset_fraction",
)
SIDE_EFFECT_FLAGS = {
    "budget_adopted": False,
    "carrier_submission_performed": False,
    "lake_write_performed": False,
    "sqlite_write_performed": False,
    "model_call_performed": False,
    "external_write_performed": False,
    "legal_advice_given": False,
}


class LivingBudgetInputError(ValueError):
    """Raised when inputs are not synthetic or are internally inconsistent."""


@dataclass(frozen=True)
class _Draw:
    numeric: dict[str, float]
    scenario_id: str
    effort: dict[str, float] | None = None


# ---------------------------------------------------------------------------
# Input guards
# ---------------------------------------------------------------------------


def _require_synthetic(template: dict[str, Any], timeline: dict[str, Any]) -> None:
    if template.get("data_origin") != "synthetic" or template.get("contains_real_firm_data"):
        raise LivingBudgetInputError("living budget template must be synthetic-only")
    if timeline.get("data_origin") != "synthetic" or timeline.get("contains_real_client_data"):
        raise LivingBudgetInputError("living budget timeline must be synthetic-only")


def _check_probabilities(probabilities: dict[str, float], scenario_ids: list[str]) -> None:
    if set(probabilities) != set(scenario_ids):
        raise LivingBudgetInputError(
            f"scenario probabilities must cover exactly {scenario_ids}; got {sorted(probabilities)}"
        )
    if any(p < 0 for p in probabilities.values()):
        raise LivingBudgetInputError("scenario probabilities must be non-negative")
    if not math.isclose(sum(probabilities.values()), 1.0, abs_tol=1e-9):
        raise LivingBudgetInputError("scenario probabilities must sum to 1")


def _check_range(name: str, spec: dict[str, Any]) -> None:
    low, likely, high = float(spec["min"]), float(spec["likely"]), float(spec["max"])
    if not low <= likely <= high:
        raise LivingBudgetInputError(f"driver {name} must satisfy min <= likely <= max")


# ---------------------------------------------------------------------------
# Deterministic engine
# ---------------------------------------------------------------------------


def _intensity(
    template: dict[str, Any], task: dict[str, Any], categorical: dict[str, Any]
) -> float:
    multiplier = 1.0
    for driver_id in task.get("intensity_drivers", []):
        value = categorical[driver_id]["value"]
        multiplier *= float(template["intensity_multipliers"][driver_id][value])
    return min(multiplier, float(template["cumulative_intensity_cap"]))


def _collective_multiplier(template: dict[str, Any], opt_ins: float) -> tuple[str, float]:
    """Tier label plus a multiplier interpolated between tier anchors.

    Each tier's multiplier applies at its ``min_opt_ins``; between anchors the
    multiplier moves linearly, so one more opt-in never adds a step of cost.
    """
    tiers = template["collective_tiers"]
    selected = tiers[0]
    upper = None
    for index, tier in enumerate(tiers):
        if opt_ins >= tier["min_opt_ins"]:
            selected = tier
            upper = tiers[index + 1] if index + 1 < len(tiers) else None
    multiplier = float(selected["multiplier"])
    if upper is not None and template.get("collective_tier_interpolation", "linear") == "linear":
        span = float(upper["min_opt_ins"]) - float(selected["min_opt_ins"])
        share = (opt_ins - float(selected["min_opt_ins"])) / span
        multiplier += share * (float(upper["multiplier"]) - multiplier)
    return selected["tier_id"], multiplier


def _task_cost(
    template: dict[str, Any],
    task: dict[str, Any],
    numeric: dict[str, float],
    categorical: dict[str, Any],
) -> tuple[float, float, float]:
    """Return (hours, fees, expenses) for one task at one set of driver values.

    hours = (base_hours + per_unit_hours * count) * min(prod(intensity), cap) * tier
    fees  = sum(hours_role * rate_role)
    expenses = base_expense + per_unit_expense * count + per_opt_in_expense * opt_ins
    """
    rates = template["rates_by_role"]
    count = numeric.get(task["count_driver"], 0.0) if task.get("count_driver") else 0.0
    intensity = _intensity(template, task, categorical)
    tier_multiplier = 1.0
    if task.get("collective_tiered"):
        _, tier_multiplier = _collective_multiplier(template, numeric.get("opt_in_count", 0.0))
    hours = 0.0
    fees = 0.0
    roles = set(task.get("base_hours", {})) | set(task.get("per_unit_hours", {}))
    for role in sorted(roles):
        role_hours = float(task.get("base_hours", {}).get(role, 0.0))
        role_hours += float(task.get("per_unit_hours", {}).get(role, 0.0)) * count
        role_hours *= intensity * tier_multiplier
        hours += role_hours
        fees += role_hours * float(rates[role])
    expenses = float(task.get("base_expense", 0.0)) * tier_multiplier
    expenses += float(task.get("per_unit_expense", 0.0)) * count
    expenses += float(task.get("per_opt_in_expense", 0.0)) * numeric.get("opt_in_count", 0.0)
    return hours, fees, expenses


def _categorical_value(template: dict[str, Any], state: dict[str, Any], driver: str) -> Any:
    spec = state["categorical_drivers"].get(driver)
    if spec is not None:
        return spec["value"]
    return template.get("categorical_defaults", {}).get(driver)


def _active_tasks(template: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    tasks = []
    for task in template["tasks"]:
        if task.get("requires_claim") and task["requires_claim"] not in state["claims"]:
            continue
        required = task.get("requires_categorical", {})
        if any(_categorical_value(template, state, k) != v for k, v in required.items()):
            continue
        tasks.append(task)
    return tasks


def _stage_costs(
    template: dict[str, Any],
    state: dict[str, Any],
    numeric: dict[str, float],
    effort: dict[str, float] | None = None,
) -> dict[str, dict[str, float]]:
    """Estimate at completion per stage.

    ``effort`` is the hours-estimation error per stage (1.0 = as templated). A closed
    stage costs exactly its actuals. An open stage with spend to date costs at least
    that spend: actuals never pull an unfinished stage's forecast down.
    """
    stages = {stage: {"hours": 0.0, "fees": 0.0, "expenses": 0.0} for stage in template["stages"]}
    for task in _active_tasks(template, state):
        hours, fees, expenses = _task_cost(template, task, numeric, state["categorical_drivers"])
        factor = (effort or {}).get(task["stage"], 1.0)
        bucket = stages[task["stage"]]
        bucket["hours"] += hours * factor
        bucket["fees"] += fees * factor
        bucket["expenses"] += expenses
    closed = set(state.get("closed_stages", []))
    for stage, actual in state.get("actuals_by_stage", {}).items():
        spent = float(actual)
        bucket = stages[stage]
        if stage in closed:
            stages[stage] = {"hours": bucket["hours"], "fees": spent, "expenses": 0.0}
        elif spent > bucket["fees"] + bucket["expenses"]:
            bucket["fees"] = spent - bucket["expenses"]
    return stages


def _scenario_total(
    template: dict[str, Any],
    stages: dict[str, dict[str, float]],
    scenario: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> float:
    """Cost of one resolution path, including money already spent outside the path."""
    included = set(scenario["included_stages"])
    total = sum(stages[s]["fees"] + stages[s]["expenses"] for s in included)
    if state is not None:
        total += sum(
            float(amount)
            for stage, amount in state.get("actuals_by_stage", {}).items()
            if stage not in included
        )
    return total


def effective_scenario_probabilities(
    template: dict[str, Any], state: dict[str, Any]
) -> dict[str, float]:
    """Zero out resolution paths the matter has already passed, then renormalize.

    A path is passed when work has started on a stage outside it, or when every stage
    in it is closed and the matter is still open.
    """
    probabilities = dict(state["scenario_probabilities"])
    started = {s for s, amount in state.get("actuals_by_stage", {}).items() if float(amount) > 0}
    closed = set(state.get("closed_stages", []))
    live = {}
    for scenario in template["scenarios"]:
        included = set(scenario["included_stages"])
        passed = bool((started | closed) - included) or included <= closed
        live[scenario["scenario_id"]] = 0.0 if passed else probabilities[scenario["scenario_id"]]
    total = sum(live.values())
    if total <= 0:
        last = template["scenarios"][-1]["scenario_id"]
        return {sid: (1.0 if sid == last else 0.0) for sid in live}
    return {sid: p / total for sid, p in live.items()}


def _point_values(state: dict[str, Any], key: str) -> dict[str, float]:
    return {name: float(spec[key]) for name, spec in state["drivers"].items()}


# ---------------------------------------------------------------------------
# Outcome model
# ---------------------------------------------------------------------------


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _liability_probability(state: dict[str, Any]) -> float:
    """Posterior odds = prior odds * product of likelihood ratios (Bayes in log-odds form)."""
    log_odds = _logit(float(state["liability_prior"]))
    # One finding moves the odds once: the same finding id (or the same source span)
    # read twice is counted a single time, last value wins.
    unique: dict[str, float] = {}
    for finding in state["evidence_findings"]:
        key = str(finding.get("finding_id") or finding.get("evidence_ref"))
        unique[key] = float(finding["likelihood_ratio"])
    for ratio in unique.values():
        log_odds += math.log(ratio)
    return _sigmoid(log_odds)


def _title_vii_cap(outcome_model: dict[str, Any], headcount: int) -> float:
    cap = 0.0
    for row in outcome_model["title_vii_caps"]:
        if headcount >= row["min_employees"]:
            cap = float(row["cap"])
    return cap


def _title_vii_covered(outcome_model: dict[str, Any], matter: dict[str, Any]) -> bool:
    """Title VII reaches only employers at or above the smallest cap row's headcount."""
    threshold = min(row["min_employees"] for row in outcome_model["title_vii_caps"])
    return int(matter["employer_headcount"]) >= threshold


def _triangular_inverse(u: float, low: float, likely: float, high: float) -> float:
    """Inverse CDF of the triangular distribution; a fixed value when low == high."""
    if high <= low:
        return low
    cut = (likely - low) / (high - low)
    if u < cut:
        return low + math.sqrt(u * (high - low) * (likely - low))
    return high - math.sqrt((1.0 - u) * (high - low) * (high - likely))


def _effort_point(template: dict[str, Any], key: str) -> dict[str, float] | None:
    spec = template["simulation"].get("hours_estimation_error")
    if not spec:
        return None
    return {stage: float(spec[key]) for stage in template["stages"]}


def _damages_if_liable(
    template: dict[str, Any],
    matter: dict[str, Any],
    state: dict[str, Any],
    numeric: dict[str, float],
    defense_trial_fees: float,
) -> dict[str, float]:
    model = template["outcome_model"]
    claims = set(state["claims"])
    parts = {"back_pay": 0.0, "front_pay": 0.0, "compensatory_punitive": 0.0, "flsa": 0.0}
    if claims & TITLE_VII_CLAIMS and _title_vii_covered(model, matter):
        monthly = float(matter["plaintiff_monthly_compensation"])
        parts["back_pay"] = (
            monthly
            * float(matter["back_pay_months_to_trial"])
            * (1.0 - float(matter["mitigation_offset_fraction"]))
        )
        parts["front_pay"] = monthly * float(matter["front_pay_months"])
        parts["compensatory_punitive"] = _title_vii_cap(
            model, int(matter["employer_headcount"])
        ) * float(model["compensatory_punitive_fraction_of_cap"])
    if claims & FLSA_CLAIMS:
        per_person = (
            1.5
            * numeric.get("flsa_regular_hourly_rate", 0.0)
            * numeric.get("flsa_weekly_unpaid_ot_hours", 0.0)
            * numeric.get("flsa_weeks_in_lookback", 0.0)
            * float(model["flsa_liquidated_damages_multiplier"])
        )
        opt_ins = numeric.get("opt_in_count", 0.0) if "flsa_collective" in claims else 0.0
        opt_in_fraction = float(model.get("opt_in_exposure_fraction_of_named_plaintiff", 1.0))
        parts["flsa"] = per_person * (1.0 + opt_ins * opt_in_fraction)
    parts["plaintiff_fee_award"] = (
        float(model["plaintiff_fee_award_ratio_to_defense_trial_fees"]) * defense_trial_fees
    )
    parts["total"] = sum(parts.values())
    return parts


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------


def _quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    index = q * (len(sorted_values) - 1)
    low = math.floor(index)
    high = math.ceil(index)
    if low == high:
        return sorted_values[low]
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (index - low)


def _draws(template: dict[str, Any], state: dict[str, Any]) -> list[_Draw]:
    """Seeded draws with one independent random stream per input.

    Each driver, each stage's effort error, and the resolution path has its own stream
    keyed by name, and every draw consumes exactly one number from each. Adding a
    driver, or turning a fixed value into a range, therefore cannot shift the numbers
    any other input receives: a delta between two forecasts is caused by inputs only.
    """
    sim = template["simulation"]
    seed = int(sim["seed"])
    scenario_ids = [s["scenario_id"] for s in template["scenarios"]]
    weights = [float(state["scenario_probabilities"][sid]) for sid in scenario_ids]
    path_rng = random.Random(f"{seed}|path")
    driver_rngs = {name: random.Random(f"{seed}|driver|{name}") for name in state["drivers"]}
    effort_spec = sim.get("hours_estimation_error")
    effort_rngs = {stage: random.Random(f"{seed}|effort|{stage}") for stage in template["stages"]}
    draws = []
    for _ in range(int(sim["draws"])):
        numeric = {}
        for name in sorted(state["drivers"]):
            spec = state["drivers"][name]
            numeric[name] = _triangular_inverse(
                driver_rngs[name].random(),
                float(spec["min"]),
                float(spec["likely"]),
                float(spec["max"]),
            )
        effort = None
        if effort_spec:
            effort = {
                stage: _triangular_inverse(
                    effort_rngs[stage].random(),
                    float(effort_spec["low"]),
                    float(effort_spec["likely"]),
                    float(effort_spec["high"]),
                )
                for stage in template["stages"]
            }
        u = path_rng.random() * sum(weights)
        chosen = scenario_ids[-1]
        running = 0.0
        for sid, weight in zip(scenario_ids, weights, strict=True):
            running += weight
            if u < running:
                chosen = sid
                break
        draws.append(_Draw(numeric=numeric, scenario_id=chosen, effort=effort))
    return draws


def _weighted_likely_total(
    template: dict[str, Any], state: dict[str, Any], numeric: dict[str, float]
) -> float:
    stages = _stage_costs(template, state, numeric)
    return sum(
        float(state["scenario_probabilities"][s["scenario_id"]])
        * _scenario_total(template, stages, s, state)
        for s in template["scenarios"]
    )


def sensitivity(template: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    """One-at-a-time swing of each driver from min to max, others held at likely.

    Uses the probability-weighted total so the ranking reflects resolution-path odds.
    This is the tornado chart a reviewer reads to see which unknown matters most.
    """
    likely = _point_values(state, "likely")
    base = _weighted_likely_total(template, state, likely)
    rows = []
    for name, spec in sorted(state["drivers"].items()):
        if math.isclose(float(spec["min"]), float(spec["max"])):
            continue
        low = _weighted_likely_total(template, state, {**likely, name: float(spec["min"])})
        high = _weighted_likely_total(template, state, {**likely, name: float(spec["max"])})
        if math.isclose(low, high):
            continue
        rows.append(
            {
                "driver": name,
                "provenance": spec.get("provenance", "unknown"),
                "at_min": round(low - base, 2),
                "at_max": round(high - base, 2),
                "swing": round(high - low, 2),
            }
        )
    return sorted(rows, key=lambda row: -row["swing"])


def forecast(
    template: dict[str, Any], matter: dict[str, Any], state: dict[str, Any]
) -> dict[str, Any]:
    """Price one matter state. Deterministic for a given template, matter, and state."""
    scenarios = {s["scenario_id"]: s for s in template["scenarios"]}
    trial = scenarios["through_trial"]
    # Fail closed: never guess a fact the outcome math needs. Missing facts block the
    # outcome model and become questions; the cost budget still prices from priors.
    input_probabilities = dict(state["scenario_probabilities"])
    state = {
        **state,
        "scenario_probabilities": effective_scenario_probabilities(template, state),
    }
    title_vii = bool(set(state["claims"]) & TITLE_VII_CLAIMS)
    missing_outcome_facts = (
        [key for key in OUTCOME_REQUIRED_MATTER_FACTS if matter.get(key) is None]
        if title_vii
        else []
    )
    outcome_notes = []
    if (
        title_vii
        and matter.get("employer_headcount") is not None
        and not _title_vii_covered(template["outcome_model"], matter)
    ):
        outcome_notes.append("title_vii_employer_size_threshold_not_met_no_title_vii_damages")
    if set(state["claims"]) & FLSA_CLAIMS and not float(
        state["drivers"].get("flsa_regular_hourly_rate", {}).get("likely", 0) or 0
    ):
        missing_outcome_facts.append("flsa_wage_inputs")
    outcome_ready = not missing_outcome_facts

    point = {}
    for label, effort_key in (("min", "low"), ("likely", "likely"), ("max", "high")):
        stages = _stage_costs(
            template, state, _point_values(state, label), _effort_point(template, effort_key)
        )
        point[label] = {
            sid: _scenario_total(template, stages, s, state) for sid, s in scenarios.items()
        }
    likely_stages = _stage_costs(template, state, _point_values(state, "likely"))

    totals: list[float] = []
    by_scenario: dict[str, list[float]] = {sid: [] for sid in scenarios}
    damages_totals: list[float] = []
    for draw in _draws(template, state):
        stages = _stage_costs(template, state, draw.numeric, draw.effort)
        total = _scenario_total(template, stages, scenarios[draw.scenario_id], state)
        totals.append(total)
        by_scenario[draw.scenario_id].append(total)
        if outcome_ready:
            trial_fees = sum(stages[s]["fees"] for s in trial["included_stages"])
            damages_totals.append(
                _damages_if_liable(template, matter, state, draw.numeric, trial_fees)["total"]
            )
    totals.sort()
    expected_cost = sum(totals) / len(totals)

    p_liability = _liability_probability(state)
    p_trial = float(state["scenario_probabilities"]["through_trial"])
    mean_damages = sum(damages_totals) / len(damages_totals) if outcome_ready else None
    likely_trial_fees = sum(likely_stages[s]["fees"] for s in trial["included_stages"])
    damages_breakdown = (
        _damages_if_liable(
            template, matter, state, _point_values(state, "likely"), likely_trial_fees
        )
        if outcome_ready
        else None
    )
    most_likely = max(state["scenario_probabilities"], key=state["scenario_probabilities"].get)
    collective_tier = None
    if "flsa_collective" in state["claims"]:
        collective_tier, _ = _collective_multiplier(
            template, float(state["drivers"]["opt_in_count"]["likely"])
        )

    return {
        "claims": list(state["claims"]),
        "collective_tier_at_likely": collective_tier,
        "scenario_probabilities": dict(state["scenario_probabilities"]),
        "scenario_probabilities_before_passed_paths": input_probabilities,
        "outcome_notes": outcome_notes,
        "closed_stages": sorted(state.get("closed_stages", [])),
        "scenario_totals": {
            sid: {
                "low": round(point["min"][sid], 2),
                "likely": round(point["likely"][sid], 2),
                "high": round(point["max"][sid], 2),
                "simulated_mean": (
                    round(sum(by_scenario[sid]) / len(by_scenario[sid]), 2)
                    if by_scenario[sid]
                    else None
                ),
            }
            for sid in scenarios
        },
        "stage_costs_at_likely": {
            stage: {k: round(v, 2) for k, v in values.items()}
            for stage, values in likely_stages.items()
        },
        "headline_scenario": most_likely,
        "headline_budget": round(point["likely"][most_likely], 2),
        "expected_cost": round(expected_cost, 2),
        "p10": round(_quantile(totals, 0.10), 2),
        "p50": round(_quantile(totals, 0.50), 2),
        "p80_reserve": round(_quantile(totals, 0.80), 2),
        "p90": round(_quantile(totals, 0.90), 2),
        "liability_probability": round(p_liability, 4),
        "outcome_status": "computed" if outcome_ready else "blocked_missing_facts",
        "outcome_missing_facts": missing_outcome_facts,
        "damages_if_liable_at_likely": (
            {k: round(v, 2) for k, v in damages_breakdown.items()} if damages_breakdown else None
        ),
        "expected_damages_if_liable": round(mean_damages, 2) if outcome_ready else None,
        "expected_judgment_exposure": (
            round(p_trial * p_liability * mean_damages, 2) if outcome_ready else None
        ),
        "actuals_by_stage": dict(state.get("actuals_by_stage", {})),
        "sensitivity": sensitivity(template, state),
    }


# ---------------------------------------------------------------------------
# Change application and materiality
# ---------------------------------------------------------------------------


def _initial_state(timeline: dict[str, Any]) -> dict[str, Any]:
    state = copy.deepcopy(timeline["initial_state"])
    state.setdefault("evidence_findings", [])
    state.setdefault("actuals_by_stage", {})
    state.setdefault("closed_stages", [])
    return state


def apply_changes(
    template: dict[str, Any], state: dict[str, Any], event: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return a new state plus a provenance-bearing list of what changed."""
    new_state = copy.deepcopy(state)
    new_state.setdefault("closed_stages", [])
    changes = event.get("extracted_changes", {})
    log: list[dict[str, Any]] = []
    for claim in changes.get("claims_added", []):
        if claim not in new_state["claims"]:
            new_state["claims"].append(claim)
            log.append({"change": "claim_added", "claim": claim, "event_id": event["event_id"]})
    for claim in changes.get("claims_removed", []):
        if claim in new_state["claims"]:
            new_state["claims"].remove(claim)
            log.append({"change": "claim_removed", "claim": claim, "event_id": event["event_id"]})
    for name, spec in changes.get("drivers", {}).items():
        _check_range(name, spec)
        before = new_state["drivers"].get(name)
        new_state["drivers"][name] = dict(spec)
        log.append({"change": "driver_updated", "driver": name, "before": before, "after": spec})
    for name, spec in changes.get("categorical_drivers", {}).items():
        before = new_state["categorical_drivers"].get(name)
        new_state["categorical_drivers"][name] = dict(spec)
        if before != spec:
            log.append(
                {
                    "change": "categorical_driver_updated",
                    "driver": name,
                    "before": before,
                    "after": spec,
                }
            )
    if "scenario_probabilities" in changes:
        _check_probabilities(
            changes["scenario_probabilities"], [s["scenario_id"] for s in template["scenarios"]]
        )
        log.append(
            {
                "change": "scenario_probabilities_updated",
                "before": new_state["scenario_probabilities"],
                "after": changes["scenario_probabilities"],
                "source": changes.get("scenario_probability_source", "unspecified"),
            }
        )
        new_state["scenario_probabilities"] = dict(changes["scenario_probabilities"])
    for finding in changes.get("evidence_findings", []):
        if float(finding["likelihood_ratio"]) <= 0:
            raise LivingBudgetInputError("likelihood ratios must be positive")
        key = finding.get("finding_id") or finding.get("evidence_ref")
        existing = [
            f
            for f in new_state["evidence_findings"]
            if (f.get("finding_id") or f.get("evidence_ref")) == key
        ]
        if existing:
            existing[0].update(finding)
            log.append({"change": "evidence_finding_updated", **finding})
        else:
            new_state["evidence_findings"].append(dict(finding))
            log.append({"change": "evidence_finding_added", **finding})
    for stage, amount in changes.get("actuals_by_stage", {}).items():
        if stage not in template["stages"]:
            raise LivingBudgetInputError(f"unknown stage for actuals: {stage}")
        new_state["actuals_by_stage"][stage] = float(amount)
        log.append({"change": "stage_actuals_recorded", "stage": stage, "amount": amount})
    for stage in changes.get("stages_closed", []):
        if stage not in template["stages"]:
            raise LivingBudgetInputError(f"unknown stage to close: {stage}")
        if stage not in new_state["actuals_by_stage"]:
            raise LivingBudgetInputError(f"cannot close stage without actuals: {stage}")
        if stage not in new_state["closed_stages"]:
            new_state["closed_stages"].append(stage)
            log.append({"change": "stage_closed", "stage": stage})
    return new_state, log


def _relative(new: float, old: float) -> float:
    return abs(new - old) / old if old else (math.inf if new else 0.0)


def materiality(
    template: dict[str, Any],
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return the triggers that fired. An empty list means the change is not material."""
    policy = template["materiality_policy"]
    triggers: list[dict[str, Any]] = []
    cap = float(policy["carrier_budget_cap"])
    if previous is None:
        triggers.append({"trigger": "T0_baseline", "detail": "first forecast for the matter"})
        if current["p80_reserve"] > cap:
            triggers.append(
                {
                    "trigger": "T6_carrier_cap",
                    "detail": f"P80 {current['p80_reserve']} exceeds cap {cap}",
                }
            )
        return triggers

    delta = current["expected_cost"] - previous["expected_cost"]
    rel = _relative(current["expected_cost"], previous["expected_cost"])
    if (
        rel >= policy["expected_cost_relative_threshold"]
        or abs(delta) >= policy["expected_cost_absolute_threshold"]
    ):
        triggers.append(
            {"trigger": "T1_expected_cost", "delta": round(delta, 2), "relative": round(rel, 4)}
        )
    p90_rel = _relative(current["p90"], previous["p90"])
    if p90_rel >= policy["p90_relative_threshold"]:
        triggers.append({"trigger": "T2_tail_risk", "relative": round(p90_rel, 4)})
    for sid, p in current["scenario_probabilities"].items():
        shift = p - previous["scenario_probabilities"][sid]
        if abs(shift) >= policy["scenario_probability_shift_threshold"] - 1e-12:
            triggers.append(
                {"trigger": "T3_resolution_path", "scenario": sid, "shift": round(shift, 4)}
            )
    liability_shift = current["liability_probability"] - previous["liability_probability"]
    if (
        current["expected_judgment_exposure"] is None
        or previous["expected_judgment_exposure"] is None
    ):
        exposure_rel = (
            0.0
            if current["expected_judgment_exposure"] == previous["expected_judgment_exposure"]
            else math.inf
        )
    else:
        exposure_rel = _relative(
            current["expected_judgment_exposure"], previous["expected_judgment_exposure"]
        )
    if (
        abs(liability_shift) >= policy["liability_probability_shift_threshold"]
        or exposure_rel >= policy["expected_exposure_relative_threshold"]
    ):
        triggers.append(
            {
                "trigger": "T4_outcome",
                "liability_shift": round(liability_shift, 4),
                "exposure_relative": round(exposure_rel, 4)
                if math.isfinite(exposure_rel)
                else "new_exposure",
            }
        )
    new_claims = sorted(set(current["claims"]) - set(previous["claims"]))
    dropped_claims = sorted(set(previous["claims"]) - set(current["claims"]))
    if (
        new_claims
        or dropped_claims
        or current["collective_tier_at_likely"] != previous["collective_tier_at_likely"]
    ):
        triggers.append(
            {
                "trigger": "T5_structural",
                "claims_added": new_claims,
                "claims_removed": dropped_claims,
                "collective_tier": current["collective_tier_at_likely"],
            }
        )
    if current["p80_reserve"] > cap >= previous["p80_reserve"]:
        triggers.append({"trigger": "T6_carrier_cap", "detail": f"P80 crossed cap {cap}"})
    return triggers


_RESEARCH_TASKS = {
    "flsa_overtime": [
        "wage-hour research agent: exemption test and lookback period (2 vs 3 years) for the pleaded facts",
        "damages agent: rebuild overtime exposure from payroll and timekeeping data",
    ],
    "flsa_collective": [
        "procedure research agent: conditional certification standard in the confirmed forum",
        "damages agent: opt-in rate assumptions and per-person exposure sampling plan",
        "budget agent: confirm collective tier and staffing with the responsible partner",
    ],
}


def _proposed_agent_tasks(log: list[dict[str, Any]], triggers: list[dict[str, Any]]) -> list[str]:
    tasks: list[str] = []
    for entry in log:
        if entry["change"] == "claim_added":
            tasks.extend(_RESEARCH_TASKS.get(entry["claim"], []))
        if entry["change"] == "evidence_finding_added":
            tasks.append(
                f"evidence critic: confirm source span {entry['evidence_ref']} and the likelihood ratio before it moves the outcome model"
            )
    if any(t["trigger"] == "T6_carrier_cap" for t in triggers):
        tasks.append("carrier guideline agent: draft budget-revision notice for human approval")
    return tasks


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------


def run_living_budget_replay(
    *,
    template_path: str | Path = DEFAULT_LIVING_BUDGET_TEMPLATE,
    timeline_path: str | Path = DEFAULT_LIVING_BUDGET_TIMELINE,
    out_dir: str | Path,
) -> tuple[dict[str, Any], Path]:
    template = load_json(template_path)
    timeline = load_json(timeline_path)
    _require_synthetic(template, timeline)
    scenario_ids = [s["scenario_id"] for s in template["scenarios"]]
    state = _initial_state(timeline)
    _check_probabilities(state["scenario_probabilities"], scenario_ids)
    for name, spec in state["drivers"].items():
        _check_range(name, spec)

    records: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    adopted_baseline: dict[str, Any] | None = None
    for event in sorted(timeline["events"], key=lambda e: e["day"]):
        state, log = apply_changes(template, state, event)
        current = forecast(template, timeline["matter"], state)
        # Compare against the last forecast a human would have reviewed (the last material
        # one), so a run of small changes cannot creep past the thresholds unnoticed.
        triggers = materiality(template, adopted_baseline, current)
        material = bool(triggers)
        records.append(
            {
                "event_id": event["event_id"],
                "day": event["day"],
                "document_kind": event["document_kind"],
                "document_hash": digest_text(event["document_text"]),
                "changes": log,
                "forecast": current,
                "delta_vs_last_reviewed": None
                if adopted_baseline is None
                else {
                    "expected_cost": round(
                        current["expected_cost"] - adopted_baseline["expected_cost"], 2
                    ),
                    "p90": round(current["p90"] - adopted_baseline["p90"], 2),
                    "liability_probability": round(
                        current["liability_probability"]
                        - adopted_baseline["liability_probability"],
                        4,
                    ),
                    "expected_judgment_exposure": _diff(
                        current["expected_judgment_exposure"],
                        adopted_baseline["expected_judgment_exposure"],
                    ),
                },
                "material": material,
                "triggers": triggers,
                "review_status": "proposed_for_human_review" if material else "logged_not_material",
                "proposed_agent_tasks": _proposed_agent_tasks(log, triggers),
            }
        )
        if material:
            adopted_baseline = current
        previous = current

    report = {
        "report_id": f"living-budget-replay:{digest_json([template, timeline]).split(':')[-1][:16]}",
        "template_id": template["template_id"],
        "timeline_id": timeline["timeline_id"],
        "template_hash": digest_json(template),
        "timeline_hash": digest_json(timeline),
        "data_origin": "synthetic",
        "status": "reforecasts_proposed_for_human_review",
        "event_count": len(records),
        "material_event_count": sum(1 for r in records if r["material"]),
        "final_forecast": previous,
        "records": records,
        "side_effects": dict(SIDE_EFFECT_FLAGS),
        "boundaries": [
            "synthetic numbers only; not calibrated to any firm, carrier, or market",
            "materiality routes to human review; no budget is adopted or submitted",
            "outcome model is an illustrative synthetic calculation, not legal advice or a prediction",
        ],
    }
    run_dir = Path(out_dir)
    write_json(run_dir / LIVING_BUDGET_REPORT_FILENAME, report)
    (run_dir / LIVING_BUDGET_NOTES_FILENAME).write_text(
        _markdown(report), encoding="utf-8", newline="\n"
    )
    return report, run_dir


def _diff(new: float | None, old: float | None) -> float | None:
    return None if new is None or old is None else round(new - old, 2)


def _money(value: float | None) -> str:
    return "not computed" if value is None else f"${value:,.0f}"


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Living budget re-forecast replay (synthetic)",
        "",
        f"Template `{report['template_id']}`, timeline `{report['timeline_id']}`.",
        f"{report['material_event_count']} of {report['event_count']} document events were material.",
        "",
        "| Day | Document | Expected cost | P10 to P90 | P(liability) | Expected judgment exposure | Triggers | Status |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in report["records"]:
        f = r["forecast"]
        triggers = ", ".join(t["trigger"] for t in r["triggers"]) or "none"
        lines.append(
            f"| {r['day']} | {r['document_kind']} | {_money(f['expected_cost'])} | "
            f"{_money(f['p10'])} to {_money(f['p90'])} | {f['liability_probability']:.2f} | "
            f"{_money(f['expected_judgment_exposure'])} | {triggers} | {r['review_status']} |"
        )
    lines += [
        "",
        "All figures are synthetic. Nothing was adopted, submitted, or written outside this run directory.",
        "",
    ]
    return "\n".join(lines)

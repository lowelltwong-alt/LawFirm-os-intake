"""From documents to a priced living budget, and how to score the reader.

SYNTHETIC-ONLY proof of concept. A reading agent (an LLM, later) returns a typed
extraction: the case archetype, any modifiers, and the facts it found, each with an
evidence ref back to a document paragraph. This module turns that extraction into a
matter state the living-budget engine can price, and fills every gap explicitly:

- a fact stated in the documents, with an evidence ref, is used (``observed_support``);
- a stated value with no evidence ref is rejected as ungrounded and treated as missing;
- a forecast the documents cannot contain (depositions, trial days) comes from the
  archetype prior and is labeled as such;
- a missing document fact the outcome math needs blocks the outcome model instead of
  being guessed, and becomes a question for a human;
- a missing assumption uses the catalog default, labeled, and becomes a low-priority
  question.

It also scores an extraction against reviewed gold: archetype, modifiers, per-field
accuracy, hallucination, abstention, and the effect on the budget itself.

No model is called here. Nothing is adopted, submitted, or written outside the run
directory.
"""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

from .living_budget import (
    DEFAULT_LIVING_BUDGET_TEMPLATE,
    SIDE_EFFECT_FLAGS,
    LivingBudgetInputError,
    forecast,
)
from .util import digest_json, load_json, write_json

DEFAULT_ARCHETYPE_CATALOG = (
    "examples/synthetic/labor-employment/living-budget/le-case-archetype-catalog.seed.json"
)
EXTRACTION_EVAL_REPORT_FILENAME = "living_budget_extraction_eval_report.json"
EXTRACTION_EVAL_NOTES_FILENAME = "living_budget_extraction_eval_report.md"
NOT_APPLICABLE_DRIVERS = (
    "opt_in_count",
    "flsa_weekly_unpaid_ot_hours",
    "flsa_regular_hourly_rate",
    "flsa_weeks_in_lookback",
)
OBSERVED = "observed_support"
EVAL_GATES = {
    "archetype_must_match": True,
    "max_hallucinated_fields": 0,
    "max_wrong_outcome_facts": 0,
    "max_expected_cost_relative_error": 0.10,
}


def _require_synthetic(*payloads: dict[str, Any]) -> None:
    for payload in payloads:
        if payload.get("data_origin") != "synthetic" or payload.get("contains_real_firm_data"):
            raise LivingBudgetInputError("living budget extraction inputs must be synthetic-only")


def _as_range(value: Any) -> dict[str, float]:
    if isinstance(value, dict):
        rng = {k: float(value[k]) for k in ("min", "likely", "max")}
    else:
        rng = {"min": float(value), "likely": float(value), "max": float(value)}
    if not rng["min"] <= rng["likely"] <= rng["max"]:
        raise LivingBudgetInputError("extracted range must satisfy min <= likely <= max")
    return rng


def _stated(fact: dict[str, Any] | None) -> bool:
    """True when the reader supplied a value: quoted (``stated``) or computed from a
    quoted figure (``derived``, which must carry a ``derivation``)."""
    return bool(fact) and fact.get("status") in ("stated", "derived")


def _usable_number(value: Any) -> bool:
    try:
        _as_range(value)
    except (TypeError, ValueError, KeyError):
        return False
    return True


# ---------------------------------------------------------------------------
# Extraction -> matter state
# ---------------------------------------------------------------------------


def build_matter_from_extraction(
    template: dict[str, Any],
    catalog: dict[str, Any],
    extraction: dict[str, Any],
) -> dict[str, Any]:
    """Resolve an extraction into ``{state, matter, resolution}`` or a blocked result."""
    _require_synthetic(template, catalog, extraction)
    archetype_id = (extraction.get("archetype") or {}).get("value")
    archetype = catalog["archetypes"].get(archetype_id) if archetype_id else None
    resolution: dict[str, Any] = {
        "archetype_id": archetype_id,
        "field_sources": {},
        "applied_modifiers": [],
        "rejected": [],
        "questions": [],
    }
    if archetype is None or not (extraction.get("archetype") or {}).get("evidence_ref"):
        resolution["budget_readiness"] = "blocked_no_case_type"
        resolution["rejected"].append(
            {"field": "archetype", "reason": "missing, unknown, or ungrounded case type"}
        )
        resolution["questions"].append(
            {
                "field": "archetype",
                "priority": "blocks_budget",
                "question": "What type of employment case is this?",
            }
        )
        return {"state": None, "matter": None, "resolution": resolution}

    drivers: dict[str, dict[str, Any]] = {
        name: {"min": 0, "likely": 0, "max": 0, "provenance": "not_applicable"}
        for name in NOT_APPLICABLE_DRIVERS
    }
    for name, prior in archetype["driver_priors"].items():
        drivers[name] = {**prior, "provenance": "archetype_prior"}
        resolution["field_sources"][name] = "archetype_prior"
    state: dict[str, Any] = {
        "claims": list(archetype["claims"]),
        "drivers": drivers,
        "categorical_drivers": {
            "liability_dispute": {"value": "disputed", "provenance": "archetype_prior"},
            "venue_difficulty": {"value": "neutral", "provenance": "archetype_prior"},
        },
        "scenario_probabilities": dict(archetype["scenario_probabilities"]),
        "liability_prior": float(archetype["liability_prior"]),
        "evidence_findings": [],
        "actuals_by_stage": {},
    }

    for modifier in extraction.get("modifiers", []):
        _apply_modifier(catalog, state, modifier, resolution)

    matter: dict[str, Any] = {}
    for name, spec in catalog["facts"].items():
        fact = (extraction.get("facts") or {}).get(name)
        if _stated(fact) and not fact.get("evidence_ref"):
            resolution["rejected"].append(
                {"field": name, "reason": "value given without an evidence ref; treated as missing"}
            )
            fact = None
        if _stated(fact) and fact.get("status") == "derived" and not fact.get("derivation"):
            resolution["rejected"].append(
                {"field": name, "reason": "derived value without a derivation; treated as missing"}
            )
            fact = None
        if _stated(fact) and not _usable_number(fact.get("value")):
            resolution["rejected"].append(
                {"field": name, "reason": "value is not a number or range; treated as missing"}
            )
            fact = None
        applies = spec.get("applies_to_claims")
        if applies and not set(applies) & set(state["claims"]):
            continue
        if spec.get("driver"):
            if _stated(fact):
                state["drivers"][name] = {**_as_range(fact["value"]), "provenance": OBSERVED}
                state["drivers"][name]["evidence_ref"] = fact["evidence_ref"]
                resolution["field_sources"][name] = OBSERVED
            elif spec["needed_for"] == "outcome":
                resolution["field_sources"][name] = "missing"
                resolution["questions"].append(
                    {"field": name, "priority": "blocks_outcome", "question": spec["question"]}
                )
            elif name in state["drivers"] and resolution["field_sources"].get(name):
                if spec["kind"] == "document_fact":
                    resolution["questions"].append(
                        {"field": name, "priority": "narrows_budget", "question": spec["question"]}
                    )
                else:
                    resolution["questions"].append(
                        {"field": name, "priority": "forecast", "question": spec["question"]}
                    )
            continue
        if _stated(fact):
            matter[name] = _as_range(fact["value"])["likely"]
            resolution["field_sources"][name] = OBSERVED
        elif spec["kind"] == "assumption":
            matter[name] = float(spec["default"])
            resolution["field_sources"][name] = "catalog_default"
            resolution["questions"].append(
                {"field": name, "priority": "assumption", "question": spec["question"]}
            )
        else:
            matter[name] = None
            resolution["field_sources"][name] = "missing"
            resolution["questions"].append(
                {"field": name, "priority": "blocks_outcome", "question": spec["question"]}
            )

    observed_drivers = [n for n, d in state["drivers"].items() if d.get("provenance") == OBSERVED]
    resolution["observed_driver_ids"] = sorted(observed_drivers)
    resolution["budget_readiness"] = (
        "priced_for_review" if observed_drivers else "priced_from_archetype_priors_for_review"
    )
    return {"state": state, "matter": matter, "resolution": resolution}


def _apply_modifier(
    catalog: dict[str, Any],
    state: dict[str, Any],
    modifier: dict[str, Any],
    resolution: dict[str, Any],
) -> None:
    modifier_id = modifier.get("modifier_id")
    spec = catalog["modifiers"].get(modifier_id)
    if spec is None or not modifier.get("evidence_ref"):
        resolution["rejected"].append(
            {"field": f"modifier:{modifier_id}", "reason": "unknown or ungrounded modifier"}
        )
        return
    for effect in spec["effects"]:
        kind = effect["type"]
        if kind == "driver_add":
            driver = state["drivers"][effect["driver"]]
            for key in ("min", "likely", "max"):
                driver[key] = float(driver[key]) + float(effect[key])
            driver["provenance"] = "archetype_prior_with_modifier"
        elif kind == "scenario_shift":
            probs = state["scenario_probabilities"]
            for sid, delta in effect["deltas"].items():
                probs[sid] = max(0.0, probs[sid] + float(delta))
            total = sum(probs.values())
            for sid in probs:
                probs[sid] = probs[sid] / total
        elif kind == "liability_likelihood_ratio":
            state["evidence_findings"].append(
                {
                    "finding_id": f"modifier:{modifier_id}",
                    "likelihood_ratio": float(effect["value"]),
                    "evidence_ref": modifier["evidence_ref"],
                }
            )
        elif kind == "categorical_set":
            state["categorical_drivers"][effect["driver"]] = {
                "value": effect["value"],
                "provenance": OBSERVED,
            }
        else:
            raise LivingBudgetInputError(f"unknown modifier effect type: {kind}")
    resolution["applied_modifiers"].append(modifier_id)


def _collapse_assumed(state: dict[str, Any]) -> dict[str, Any]:
    collapsed = copy.deepcopy(state)
    for driver in collapsed["drivers"].values():
        if driver.get("provenance") != OBSERVED:
            driver["min"] = driver["max"] = driver["likely"]
    return collapsed


def price_extraction(
    template: dict[str, Any], catalog: dict[str, Any], extraction: dict[str, Any]
) -> dict[str, Any]:
    """Build and price a matter from an extraction, ranking the questions worth asking."""
    built = build_matter_from_extraction(template, catalog, extraction)
    resolution = built["resolution"]
    if built["state"] is None:
        return {"resolution": resolution, "forecast": None}
    state, matter = built["state"], built["matter"]
    result = forecast(template, matter, state)

    # How much of the P10-P90 width comes from values nobody has observed yet.
    collapsed = forecast(template, matter, _collapse_assumed(state))
    width = result["p90"] - result["p10"]
    collapsed_width = collapsed["p90"] - collapsed["p10"]
    resolution["uncertainty_share_from_unobserved_drivers"] = (
        round(max(0.0, 1.0 - collapsed_width / width), 4) if width > 0 else 0.0
    )

    fixed_path = copy.deepcopy(state)
    headline = result["headline_scenario"]
    fixed_path["scenario_probabilities"] = {
        sid: (1.0 if sid == headline else 0.0) for sid in state["scenario_probabilities"]
    }
    path_fixed = forecast(template, matter, fixed_path)
    path_width = path_fixed["p90"] - path_fixed["p10"]
    resolution["uncertainty_share_from_resolution_path"] = (
        round(max(0.0, 1.0 - path_width / width), 4) if width > 0 else 0.0
    )

    swing = {row["driver"]: row["swing"] for row in result["sensitivity"]}
    order = {
        "blocks_budget": 0,
        "blocks_outcome": 1,
        "narrows_budget": 2,
        "forecast": 3,
        "assumption": 4,
    }
    for question in resolution["questions"]:
        question["budget_swing"] = swing.get(question["field"])
    resolution["questions"].sort(
        key=lambda q: (order[q["priority"]], -(q["budget_swing"] or 0.0), q["field"])
    )
    return {"resolution": resolution, "forecast": result}


# ---------------------------------------------------------------------------
# Scoring an extractor against gold
# ---------------------------------------------------------------------------


def _values_match(gold: Any, pred: Any) -> bool:
    if not _usable_number(pred):
        return False
    g, p = _as_range(gold), _as_range(pred)
    likely_ok = math.isclose(g["likely"], p["likely"], rel_tol=0.01, abs_tol=1e-9)
    overlap = p["min"] <= g["max"] and g["min"] <= p["max"]
    return likely_ok and overlap


def score_extraction(
    gold: dict[str, Any], prediction: dict[str, Any], catalog: dict[str, Any]
) -> dict[str, Any]:
    gold_facts = gold.get("facts", {})
    pred_facts = prediction.get("facts", {})
    rows = []
    counts = {
        "correct": 0,
        "wrong_value": 0,
        "missed": 0,
        "correct_abstention": 0,
        "hallucinated": 0,
        "ungrounded": 0,
    }
    for field in sorted(set(gold_facts) | set(pred_facts)):
        g = gold_facts.get(field, {"status": "not_stated"})
        p = pred_facts.get(field, {"status": "not_stated"})
        if _stated(p) and not p.get("evidence_ref"):
            counts["ungrounded"] += 1
        if _stated(g) and _stated(p):
            outcome = "correct" if _values_match(g["value"], p["value"]) else "wrong_value"
        elif _stated(g):
            outcome = "missed"
        elif _stated(p):
            outcome = "hallucinated"
        else:
            outcome = "correct_abstention"
        counts[outcome] += 1
        rows.append(
            {
                "field": field,
                "outcome": outcome,
                "needed_for": catalog["facts"].get(field, {}).get("needed_for"),
                "gold": g.get("value"),
                "predicted": p.get("value"),
                "predicted_evidence_ref": p.get("evidence_ref"),
            }
        )
    gold_stated = counts["correct"] + counts["wrong_value"] + counts["missed"]
    gold_absent = counts["correct_abstention"] + counts["hallucinated"]
    gold_mods = {m["modifier_id"] for m in gold.get("modifiers", [])}
    pred_mods = {m["modifier_id"] for m in prediction.get("modifiers", [])}
    tp = len(gold_mods & pred_mods)
    wrong_outcome_facts = [
        r["field"] for r in rows if r["outcome"] == "wrong_value" and r["needed_for"] == "outcome"
    ]
    return {
        "archetype_correct": (gold.get("archetype") or {}).get("value")
        == (prediction.get("archetype") or {}).get("value"),
        "modifiers": {
            "true_positive": sorted(gold_mods & pred_mods),
            "false_positive": sorted(pred_mods - gold_mods),
            "missed": sorted(gold_mods - pred_mods),
            "precision": round(tp / len(pred_mods), 4) if pred_mods else 1.0,
            "recall": round(tp / len(gold_mods), 4) if gold_mods else 1.0,
        },
        "fields": rows,
        "counts": counts,
        "accuracy_on_stated_facts": round(counts["correct"] / gold_stated, 4)
        if gold_stated
        else 1.0,
        "hallucination_rate": round(counts["hallucinated"] / gold_absent, 4)
        if gold_absent
        else 0.0,
        "abstention_recall": (
            round(counts["correct_abstention"] / gold_absent, 4) if gold_absent else 1.0
        ),
        "wrong_outcome_facts": wrong_outcome_facts,
    }


def _budget_view(priced: dict[str, Any]) -> dict[str, Any]:
    f = priced["forecast"]
    if f is None:
        return {"budget_readiness": priced["resolution"]["budget_readiness"]}
    return {
        "budget_readiness": priced["resolution"]["budget_readiness"],
        "expected_cost": f["expected_cost"],
        "p10": f["p10"],
        "p90": f["p90"],
        "outcome_status": f["outcome_status"],
        "expected_judgment_exposure": f["expected_judgment_exposure"],
        "uncertainty_share_from_unobserved_drivers": priced["resolution"].get(
            "uncertainty_share_from_unobserved_drivers"
        ),
        "uncertainty_share_from_resolution_path": priced["resolution"].get(
            "uncertainty_share_from_resolution_path"
        ),
    }


def run_extraction_eval(
    *,
    gold_path: str | Path,
    prediction_paths: list[str | Path],
    template_path: str | Path = DEFAULT_LIVING_BUDGET_TEMPLATE,
    catalog_path: str | Path = DEFAULT_ARCHETYPE_CATALOG,
    out_dir: str | Path,
) -> tuple[dict[str, Any], Path]:
    template = load_json(template_path)
    catalog = load_json(catalog_path)
    gold = load_json(gold_path)
    gold_priced = price_extraction(template, catalog, gold)
    gold_view = _budget_view(gold_priced)
    results = []
    for path in prediction_paths:
        prediction = load_json(path)
        score = score_extraction(gold, prediction, catalog)
        priced = price_extraction(template, catalog, prediction)
        view = _budget_view(priced)
        cost_error = None
        if view.get("expected_cost") is not None and gold_view.get("expected_cost"):
            cost_error = round(
                abs(view["expected_cost"] - gold_view["expected_cost"])
                / gold_view["expected_cost"],
                4,
            )
        failed_gates = []
        if not score["archetype_correct"]:
            failed_gates.append("archetype_must_match")
        if score["counts"]["hallucinated"] > EVAL_GATES["max_hallucinated_fields"]:
            failed_gates.append("max_hallucinated_fields")
        if len(score["wrong_outcome_facts"]) > EVAL_GATES["max_wrong_outcome_facts"]:
            failed_gates.append("max_wrong_outcome_facts")
        if cost_error is None or cost_error > EVAL_GATES["max_expected_cost_relative_error"]:
            failed_gates.append("max_expected_cost_relative_error")
        results.append(
            {
                "extraction_id": prediction.get("extraction_id"),
                "extractor": prediction.get("extractor"),
                "score": score,
                "budget": view,
                "expected_cost_relative_error": cost_error,
                "rejected_by_engine": priced["resolution"]["rejected"],
                "questions": priced["resolution"]["questions"],
                "failed_gates": failed_gates,
                "gate_status": "passed" if not failed_gates else "failed",
            }
        )
    report = {
        "report_id": f"living-budget-extraction-eval:{digest_json([gold, catalog]).split(':')[-1][:16]}",
        "data_origin": "synthetic",
        "catalog_id": catalog["catalog_id"],
        "template_id": template["template_id"],
        "gold_extraction_id": gold.get("extraction_id"),
        "gold_budget": gold_view,
        "gold_questions": gold_priced["resolution"]["questions"],
        "gates": dict(EVAL_GATES),
        "results": results,
        "side_effects": dict(SIDE_EFFECT_FLAGS),
    }
    run_dir = Path(out_dir)
    write_json(run_dir / EXTRACTION_EVAL_REPORT_FILENAME, report)
    (run_dir / EXTRACTION_EVAL_NOTES_FILENAME).write_text(
        _markdown(report), encoding="utf-8", newline="\n"
    )
    return report, run_dir


def _money(value: float | None) -> str:
    return "not computed" if value is None else f"${value:,.0f}"


def _markdown(report: dict[str, Any]) -> str:
    g = report["gold_budget"]
    lines = [
        "# Living budget extraction eval (synthetic)",
        "",
        (
            f"Gold budget: expected cost {_money(g.get('expected_cost'))}, "
            f"exposure {_money(g.get('expected_judgment_exposure'))}."
        ),
        "",
        "| Extractor | Archetype | Fact accuracy | Hallucinated | Modifiers P/R | Cost error | Gates |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        s = r["score"]
        lines.append(
            f"| {r['extraction_id']} | {'ok' if s['archetype_correct'] else 'wrong'} | "
            f"{s['accuracy_on_stated_facts']:.0%} | {s['counts']['hallucinated']} | "
            f"{s['modifiers']['precision']:.2f}/{s['modifiers']['recall']:.2f} | "
            f"{r['expected_cost_relative_error']} | {r['gate_status']} "
            f"{', '.join(r['failed_gates'])} |"
        )
    lines += ["", "All figures are synthetic. No model was called.", ""]
    return "\n".join(lines)

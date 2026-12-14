"""End-to-end synthetic demo of the living-budget learning loop.

Automated draft, three attorney saves, a LEDES billing file at close, the close-out
attribution, then a calibration overlay fitted on a simulated book of closed matters
and checked against the hidden truth the simulator used. Writes one JSON report and
one Markdown summary into the run directory. Synthetic only.
"""

from __future__ import annotations

import copy
import math
import random
from pathlib import Path
from typing import Any

from .living_budget import DEFAULT_LIVING_BUDGET_TEMPLATE, SIDE_EFFECT_FLAGS, LivingBudgetInputError
from .living_budget_editor import save_edit
from .living_budget_extraction import DEFAULT_ARCHETYPE_CATALOG
from .living_budget_grounding import build_grounded_matter
from .living_budget_learning import (
    BUDGET_VERSIONS_FILENAME,
    BudgetVersionStore,
    apply_overlay,
    attribute_close_variance,
    build_draft_budget,
    calibrate,
    parse_ledes1998b,
    price_lines,
    render_ledes1998b,
    simulate_closed_matters,
)
from .util import digest_json, load_json, write_json

DEFAULT_LEARNING_SCENARIO = (
    "examples/synthetic/labor-employment/living-budget/learning/le-learning-demo-scenario.json"
)
DEFAULT_LEARNING_EXTRACTION = (
    "examples/synthetic/labor-employment/living-budget/extraction/le-intake-extraction.gold.json"
)
DEFAULT_LEARNING_DOCUMENTS = (
    "examples/synthetic/labor-employment/living-budget/extraction/le-intake-documents.json"
)
LEARNING_REPORT_FILENAME = "living_budget_learning_report.json"
LEARNING_NOTES_FILENAME = "living_budget_learning_report.md"
LEDES_FILENAME = "synthetic_close_actuals.ledes1998b.txt"


def _synthetic_ledes(
    template: dict[str, Any],
    draft: dict[str, Any],
    close: dict[str, Any],
    truth: dict[str, Any],
    seed: int,
) -> str:
    rng = random.Random(seed)
    lines = price_lines(
        template,
        claims=draft["claims"],
        counts={**draft["drivers"], **close["actual_counts"]},
        categorical=draft["categorical_drivers"],
        scenario_id=close["resolution_scenario"],
    )
    out = []
    for line in lines:
        bias = float(truth.get("hours_bias", {}).get(line["utbms_code"], 1.0))
        noise = math.exp(rng.gauss(0.0, float(truth.get("noise_sd", 0.15))))
        for role, hours in line["hours"].items():
            billed = round(hours * bias * noise, 1)
            if billed > 0:
                rate = float(template["rates_by_role"][role]) * float(truth.get("rate_drift", 1.0))
                out.append(
                    {
                        "kind": "F",
                        "code": line["utbms_code"],
                        "role": role,
                        "hours": billed,
                        "amount": round(billed * rate, 2),
                    }
                )
        if line["expenses"] > 0:
            out.append({"kind": "E", "code": line["utbms_code"], "amount": line["expenses"]})
    return render_ledes1998b(draft["matter_id"], out)


def run_learning_demo(
    *,
    out_dir: str | Path,
    template_path: str | Path = DEFAULT_LIVING_BUDGET_TEMPLATE,
    catalog_path: str | Path = DEFAULT_ARCHETYPE_CATALOG,
    extraction_path: str | Path = DEFAULT_LEARNING_EXTRACTION,
    documents_path: str | Path = DEFAULT_LEARNING_DOCUMENTS,
    scenario_path: str | Path = DEFAULT_LEARNING_SCENARIO,
) -> tuple[dict[str, Any], Path]:
    template = load_json(template_path)
    catalog = load_json(catalog_path)
    extraction = load_json(extraction_path)
    scenario = load_json(scenario_path)
    documents = load_json(documents_path)
    for payload in (template, catalog, extraction, scenario, documents):
        if payload.get("data_origin") != "synthetic" or payload.get("contains_real_client_data"):
            raise LivingBudgetInputError(
                "living budget learning demo inputs must be synthetic-only"
            )
    run_dir = Path(out_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    versions_path = run_dir / BUDGET_VERSIONS_FILENAME
    if versions_path.exists():
        raise LivingBudgetInputError("run directory already holds budget versions; use a fresh one")

    built = build_grounded_matter(template, catalog, extraction, documents)
    if built["state"] is None:
        raise LivingBudgetInputError("extraction did not resolve to a case type")
    store = BudgetVersionStore(run_dir)
    draft = build_draft_budget(
        template,
        built["state"],
        matter_id="SYN-DEMO-0001",
        archetype_id=built["resolution"]["archetype_id"],
    )
    store.append(
        draft, author_kind="auto_draft", author="intake-workflow", saved_at="2026-01-05T09:00:00Z"
    )
    saves = []
    for index, edit in enumerate(scenario["attorney_edit_sequence"], start=1):
        result = save_edit(
            template,
            store,
            drivers=edit.get("drivers") or None,
            grid=edit.get("grid", {}),
            author="synthetic-attorney",
            saved_at=f"2026-01-{5 + index:02d}T09:00:00Z",
        )
        asked = [p["prompt_id"] for p in result["why_prompts"]]
        for prompt in result["why_prompts"]:
            store.record_why_answer(
                version=result["version"],
                prompt_id=prompt["prompt_id"],
                answer=prompt["choices"][0],
                answered_at=f"2026-01-{5 + index:02d}T09:01:00Z",
            )
        saves.append(
            {
                "note": edit["note"],
                "version": result["version"],
                "total": result["totals"]["total"],
                "inferred": result["attributions"],
                "why_prompts_asked": asked,
            }
        )

    final = store.latest()["budget"]  # type: ignore[index]
    truth = scenario["hidden_truth"]
    ledes_text = _synthetic_ledes(template, draft, scenario["close"], truth, int(scenario["seed"]))
    (run_dir / LEDES_FILENAME).write_text(ledes_text, encoding="utf-8", newline="\n")
    actuals = parse_ledes1998b(ledes_text)
    close_record = attribute_close_variance(
        template,
        draft=draft,
        final=final,
        close={**scenario["close"], "claims": draft["claims"]},
        actuals=actuals,
    )

    book = simulate_closed_matters(
        template,
        catalog,
        matters_per_archetype=int(scenario["matters_per_archetype"]),
        seed=int(scenario["seed"]),
        truth=truth,
    )
    overlay = calibrate(template, book, catalog=catalog)
    recovered = {
        code: {
            "hidden_truth": bias,
            "learned_factor": overlay["hours_factors"].get(code, {}).get("factor"),
        }
        for code, bias in truth["hours_bias"].items()
    }
    after = None
    if overlay["promotion_gate"]["eligible"]:
        calibrated = apply_overlay(template, overlay)
        residual = copy.deepcopy(truth)
        residual["hours_bias"] = {
            code: bias / overlay["hours_factors"][code]["factor"]
            for code, bias in truth["hours_bias"].items()
        }
        fresh = simulate_closed_matters(
            calibrated,
            catalog,
            matters_per_archetype=int(scenario["matters_per_archetype"]),
            seed=int(scenario["seed"]) + 1,
            truth=residual,
        )
        after = calibrate(calibrated, fresh, catalog=catalog)["scorecard"]

    report = {
        "report_id": f"living-budget-learning:{digest_json([template, catalog, scenario]).split(':')[-1][:16]}",
        "data_origin": "synthetic",
        "status": "candidate_overlay_proposed_for_owner_review",
        "matter": {
            "matter_id": draft["matter_id"],
            "version_count": len(store.versions()),
            "chain_verified": store.verify_chain(),
            "auto_draft_total": draft["totals"]["total"],
            "attorney_final_total": final["totals"]["total"],
            "saves": saves,
            "why_answers": store.why_answers(),
            "close": close_record,
        },
        "book": {
            "closed_matters": len(book),
            "overlay": overlay,
            "recovered_vs_hidden_truth": recovered,
        },
        "scorecard_before": overlay["scorecard"],
        "scorecard_after_overlay_on_fresh_matters": after,
        "side_effects": dict(SIDE_EFFECT_FLAGS),
        "boundaries": [
            "synthetic numbers only; the hidden truth is invented to test recovery",
            "the overlay is a candidate artifact; no template, catalog, or profile file is changed",
            "no budget is adopted or submitted; no model, connector, or network is used",
        ],
    }
    write_json(run_dir / LEARNING_REPORT_FILENAME, report)
    (run_dir / LEARNING_NOTES_FILENAME).write_text(
        _markdown(report), encoding="utf-8", newline="\n"
    )
    return report, run_dir


def _money(value: float) -> str:
    return f"${value:,.0f}"


def _markdown(report: dict[str, Any]) -> str:
    matter, book = report["matter"], report["book"]
    close = matter["close"]
    lines = [
        "# Living budget learning loop (synthetic)",
        "",
        (
            f"Matter `{matter['matter_id']}`: {matter['version_count']} budget versions, hash chain "
            f"{'verified' if matter['chain_verified'] else 'BROKEN'}."
        ),
        (
            f"Automated draft {_money(matter['auto_draft_total'])}; attorney's last version "
            f"{_money(matter['attorney_final_total'])}; billed at close {_money(close['actual_total'])}."
        ),
        "",
        "## What each save looked like to the system",
        "",
        "| Version | Total | Inferred changes | Question asked |",
        "|---|---|---|---|",
    ]
    for save in matter["saves"]:
        inferred = "; ".join(
            f"{a['cause']} {a.get('driver') or a.get('line_id') or ''}".strip()
            for a in save["inferred"]
        )
        lines.append(
            f"| {save['version']} | {_money(save['total'])} | {inferred} | "
            f"{'yes' if save['why_prompts_asked'] else 'no'} |"
        )
    lines += [
        "",
        "## Why the automated draft differed from the bill",
        "",
        "| Effect | Amount |",
        "|---|---|",
    ]
    for name, amount in close["effects"].items():
        lines.append(f"| {name.replace('_', ' ')} | {amount:+,.0f} |")
    lines += [
        "",
        (
            f"Draft error {close['auto_draft']['error']:+.1%}; on the stages actually reached "
            f"{close['auto_draft_given_path']['error']:+.1%}; attorney's version "
            f"{close['attorney_final']['error']:+.1%}."
        ),
        "",
        f"## What {book['closed_matters']} closed matters taught",
        "",
        "| Task code | Hidden truth | Learned factor |",
        "|---|---|---|",
    ]
    for code, row in book["recovered_vs_hidden_truth"].items():
        lines.append(f"| {code} | {row['hidden_truth']} | {row['learned_factor']} |")
    backtest = book["overlay"]["backtest"]
    lines += [
        "",
        (
            f"Backtest error {backtest['mean_abs_pct_error_before']:.1%} before, "
            f"{backtest['mean_abs_pct_error_after']:.1%} after. Promotion gate eligible: "
            f"{book['overlay']['promotion_gate']['eligible']}."
        ),
        "",
        "All figures are synthetic. The overlay is a candidate; nothing was applied to any file.",
        "",
    ]
    return "\n".join(lines)

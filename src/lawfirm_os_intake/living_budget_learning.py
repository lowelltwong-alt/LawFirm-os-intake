"""Living legal budget: passive learning loop (synthetic-only candidate).

The automated workflow writes the first budget. An attorney changes it, usually more
than once. The matter eventually closes with billing actuals. This module captures all
three without asking anyone to log anything:

1. ``BudgetVersionStore`` keeps every budget version in an append-only, hash-chained
   file. Version 0 is the automated draft; every later save is a new version.
2. ``diff_budgets`` and ``attribute_edits`` work out what the attorney changed and the
   most likely reason, from the numbers alone.
3. ``select_why_prompts`` decides when an edit is large or unusual enough to justify
   one optional question. Most saves ask nothing.
4. ``parse_ledes1998b`` reads billing actuals from the LEDES 1998B export that billing
   systems such as Aderant produce. No connector is built here; it reads a file.
5. ``attribute_close_variance`` explains the gap between a budget and the final cost as
   resolution path, scope, volume, rate, efficiency, and expenses. The parts sum to the
   gap exactly.
6. ``calibrate`` turns closed matters into a candidate calibration overlay (hours
   factors per task code, resolution-path odds, driver ranges) with a leave-one-out
   backtest. The overlay is a new versioned artifact. Nothing here overwrites a
   template, a catalog, or a profile, and nothing is applied unless the backtest gate
   passes and the caller applies it explicitly.

Nothing here adopts or submits a budget, calls a model, reaches a network, or reads
real client or firm data. All fixtures and numbers are synthetic.
"""

from __future__ import annotations

import copy
import math
import random
import statistics
from pathlib import Path
from typing import Any

from .living_budget import (
    LivingBudgetInputError,
    _active_tasks,
    _collective_multiplier,
    _intensity,
)
from .util import append_jsonl, digest_json, load_jsonl, now_iso

BUDGET_VERSIONS_FILENAME = "budget_versions.jsonl"
WHY_ANSWERS_FILENAME = "budget_why_answers.jsonl"
AUTHOR_KINDS = ("auto_draft", "human_edit", "auto_reforecast")
LEDES_ROLE_BY_CLASSIFICATION = {
    "PT": "partner",
    "PARTNR": "partner",
    "OC": "partner",
    "AS": "associate",
    "ASSOC": "associate",
    "LA": "paralegal",
    "PARALGL": "paralegal",
}
DEFAULT_LEARNING_POLICY: dict[str, Any] = {
    # A budget "hit" when the final cost lands within this share of the budget.
    "accuracy_tolerance": 0.10,
    # Why-question policy: ask only about large or unusual edits, and rarely.
    "why_relative_floor": 0.10,
    "why_absolute_floor": 5000.0,
    "why_anomaly_z": 2.5,
    "why_anomaly_min_history": 8,
    "why_max_per_save": 1,
    "why_max_per_matter": 3,
    # Calibration: shrink toward "no change" until there is enough evidence.
    "min_matters_per_code": 3,
    "shrinkage_k": 5.0,
    "scenario_prior_weight": 10.0,
    "min_matters_to_promote": 20,
    "min_backtest_improvement": 0.01,
}
WHY_REASONS = {
    "driver_count_changed": [
        "Known witnesses or custodians not in the documents",
        "Opposing counsel's usual approach",
        "Client or carrier instruction",
        "The draft was simply wrong for this kind of case",
    ],
    "implied_count_changed": [
        "More or fewer of these events expected than the draft assumed",
        "Client or carrier instruction",
        "The draft was simply wrong for this kind of case",
    ],
    "task_hours_changed": [
        "This task takes more or less time than the draft assumes",
        "Unusual facts in this matter",
        "Client or carrier guideline",
        "Staffing change",
    ],
    "staffing_mix_changed": [
        "Different staffing on this matter",
        "Client or carrier guideline on who may bill",
    ],
    "uniform_scaling": [
        "Client or carrier budget cap",
        "Overall the draft was too high or too low",
        "Fee arrangement or discount",
    ],
    "task_removed": [
        "Not needed in this matter",
        "Handled by someone else (client, co-counsel, vendor)",
    ],
    "expense_changed": ["Known vendor quote", "Client or carrier guideline"],
}


def learning_policy(template: dict[str, Any]) -> dict[str, Any]:
    return {**DEFAULT_LEARNING_POLICY, **template.get("learning_policy", {})}


def utbms_code(line_id: str) -> str:
    """Template task ids look like ``L330`` or ``L240-cc``; billing sees only ``L330``."""
    return line_id.split("-", maxsplit=1)[0]


# ---------------------------------------------------------------------------
# Budget document: the editable grid
# ---------------------------------------------------------------------------


def _line_from_task(
    template: dict[str, Any],
    task: dict[str, Any],
    numeric: dict[str, float],
    categorical: dict[str, Any],
) -> dict[str, Any]:
    count = float(numeric.get(task["count_driver"], 0.0)) if task.get("count_driver") else 0.0
    multiplier = _intensity(template, task, categorical)
    tier = 1.0
    opt_ins = float(numeric.get("opt_in_count", 0.0))
    if task.get("collective_tiered"):
        _, tier = _collective_multiplier(template, opt_ins)
    hours: dict[str, float] = {}
    for role in sorted(set(task.get("base_hours", {})) | set(task.get("per_unit_hours", {}))):
        value = float(task.get("base_hours", {}).get(role, 0.0))
        value += float(task.get("per_unit_hours", {}).get(role, 0.0)) * count
        hours[role] = round(value * multiplier * tier, 4)
    expenses = float(task.get("base_expense", 0.0)) * tier
    expenses += float(task.get("per_unit_expense", 0.0)) * count
    expenses += float(task.get("per_opt_in_expense", 0.0)) * opt_ins
    return {
        "line_id": task["task_id"],
        "utbms_code": utbms_code(task["task_id"]),
        "stage": task["stage"],
        "label": task["label"],
        "count_driver": task.get("count_driver"),
        "hours": hours,
        "expenses": round(expenses, 2),
    }


def price_lines(
    template: dict[str, Any],
    *,
    claims: list[str],
    counts: dict[str, float],
    categorical: dict[str, Any],
    scenario_id: str,
) -> list[dict[str, Any]]:
    """Price every active task in one resolution path at fixed driver counts."""
    scenario = next((s for s in template["scenarios"] if s["scenario_id"] == scenario_id), None)
    if scenario is None:
        raise LivingBudgetInputError(f"unknown scenario: {scenario_id}")
    stages = set(scenario["included_stages"])
    return [
        _line_from_task(template, task, counts, categorical)
        for task in _active_tasks(template, {"claims": claims, "categorical_drivers": categorical})
        if task["stage"] in stages
    ]


def budget_totals(budget: dict[str, Any]) -> dict[str, float]:
    rates = budget["rates_by_role"]
    fees = sum(
        h * float(rates[role]) for line in budget["lines"] for role, h in line["hours"].items()
    )
    expenses = sum(float(line["expenses"]) for line in budget["lines"])
    hours = sum(h for line in budget["lines"] for h in line["hours"].values())
    return {
        "hours": round(hours, 2),
        "fees": round(fees, 2),
        "expenses": round(expenses, 2),
        "total": round(fees + expenses, 2),
    }


def build_draft_budget(
    template: dict[str, Any],
    state: dict[str, Any],
    *,
    matter_id: str,
    archetype_id: str | None = None,
    scenario_id: str | None = None,
) -> dict[str, Any]:
    """The automated first draft: likely driver values on the most probable path."""
    if template.get("data_origin") != "synthetic":
        raise LivingBudgetInputError("living budget learning inputs must be synthetic-only")
    probabilities = state["scenario_probabilities"]
    scenario_id = scenario_id or max(probabilities, key=probabilities.get)
    counts = {name: float(spec["likely"]) for name, spec in state["drivers"].items()}
    budget = {
        "matter_id": matter_id,
        "data_origin": "synthetic",
        "archetype_id": archetype_id,
        "template_id": template["template_id"],
        "calibration_overlay_id": template.get("calibration_overlay_id"),
        "scenario_id": scenario_id,
        "claims": list(state["claims"]),
        "drivers": counts,
        "driver_provenance": {
            name: spec.get("provenance", "unknown") for name, spec in state["drivers"].items()
        },
        "categorical_drivers": copy.deepcopy(state["categorical_drivers"]),
        "rates_by_role": dict(template["rates_by_role"]),
        "lines": price_lines(
            template,
            claims=state["claims"],
            counts=counts,
            categorical=state["categorical_drivers"],
            scenario_id=scenario_id,
        ),
    }
    budget["totals"] = budget_totals(budget)
    return budget


def reprice_for_driver_change(
    template: dict[str, Any], budget: dict[str, Any], drivers: dict[str, float]
) -> dict[str, Any]:
    """Re-price only the lines a changed driver feeds; keep every other cell as edited."""
    changed = {
        name
        for name, value in drivers.items()
        if not math.isclose(value, budget["drivers"].get(name, 0.0))
    }
    new_budget = copy.deepcopy(budget)
    new_budget["drivers"] = {**budget["drivers"], **{k: float(v) for k, v in drivers.items()}}
    if not changed:
        return new_budget
    fresh = {
        line["line_id"]: line
        for line in price_lines(
            template,
            claims=budget["claims"],
            counts=new_budget["drivers"],
            categorical=budget["categorical_drivers"],
            scenario_id=budget["scenario_id"],
        )
    }
    tasks = {task["task_id"]: task for task in template["tasks"]}
    for index, line in enumerate(new_budget["lines"]):
        task = tasks.get(line["line_id"], {})
        feeds = {task.get("count_driver")}
        if task.get("collective_tiered") or task.get("per_opt_in_expense"):
            feeds.add("opt_in_count")
        if feeds & changed and line["line_id"] in fresh:
            new_budget["lines"][index] = fresh[line["line_id"]]
    new_budget["totals"] = budget_totals(new_budget)
    return new_budget


# ---------------------------------------------------------------------------
# Version store: append-only and hash-chained
# ---------------------------------------------------------------------------


class BudgetVersionStore:
    """Every budget version for one matter, oldest first. Nothing is ever rewritten."""

    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / BUDGET_VERSIONS_FILENAME
        self.why_path = self.run_dir / WHY_ANSWERS_FILENAME

    def versions(self) -> list[dict[str, Any]]:
        return load_jsonl(self.path)

    def latest(self) -> dict[str, Any] | None:
        versions = self.versions()
        return versions[-1] if versions else None

    def append(
        self,
        budget: dict[str, Any],
        *,
        author_kind: str,
        author: str,
        saved_at: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        if author_kind not in AUTHOR_KINDS:
            raise LivingBudgetInputError(f"unknown author kind: {author_kind}")
        if budget.get("data_origin") != "synthetic":
            raise LivingBudgetInputError("only synthetic budgets may be stored")
        versions = self.versions()
        if not versions and author_kind != "auto_draft":
            raise LivingBudgetInputError("the first version must be the automated draft")
        if versions and author_kind == "auto_draft":
            raise LivingBudgetInputError("the automated draft already exists; append a revision")
        previous = versions[-1] if versions else None
        budget = copy.deepcopy(budget)
        budget["totals"] = budget_totals(budget)
        edits = diff_budgets(previous["budget"], budget) if previous else []
        record = {
            "version": len(versions),
            "matter_id": budget["matter_id"],
            "author_kind": author_kind,
            "author": author,
            "saved_at": saved_at or now_iso(),
            "note": note,
            "parent_hash": previous["content_hash"] if previous else None,
            "budget": budget,
            "edits": edits,
            "status": "proposed_for_human_review"
            if author_kind != "human_edit"
            else "edited_by_human_not_submitted",
        }
        record["content_hash"] = digest_json(
            {k: v for k, v in record.items() if k != "content_hash"}
        )
        append_jsonl(self.path, record)
        return record

    def verify_chain(self) -> bool:
        parent = None
        for index, record in enumerate(self.versions()):
            body = {k: v for k, v in record.items() if k != "content_hash"}
            if record["version"] != index or record["parent_hash"] != parent:
                return False
            if digest_json(body) != record["content_hash"]:
                return False
            parent = record["content_hash"]
        return True

    def record_why_answer(
        self, *, version: int, prompt_id: str, answer: str | None, answered_at: str | None = None
    ) -> dict[str, Any]:
        record = {
            "matter_id": (self.latest() or {}).get("matter_id"),
            "version": version,
            "prompt_id": prompt_id,
            "answer": answer,
            "skipped": answer is None,
            "answered_at": answered_at or now_iso(),
        }
        append_jsonl(self.why_path, record)
        return record

    def why_answers(self) -> list[dict[str, Any]]:
        return load_jsonl(self.why_path)


# ---------------------------------------------------------------------------
# Passive capture: diff and likely cause
# ---------------------------------------------------------------------------


def _line_amount(line: dict[str, Any] | None, rates: dict[str, float]) -> float:
    if line is None:
        return 0.0
    return sum(h * float(rates[role]) for role, h in line["hours"].items()) + float(
        line["expenses"]
    )


def diff_budgets(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """Cell-level differences between two budget versions."""
    edits: list[dict[str, Any]] = []
    for name in sorted(set(old["drivers"]) | set(new["drivers"])):
        before, after = old["drivers"].get(name), new["drivers"].get(name)
        if before is None or after is None or not math.isclose(before, after, abs_tol=1e-9):
            edits.append({"target": "driver", "driver": name, "before": before, "after": after})
    for role in sorted(set(old["rates_by_role"]) | set(new["rates_by_role"])):
        before, after = old["rates_by_role"].get(role), new["rates_by_role"].get(role)
        if before != after:
            edits.append({"target": "rate", "role": role, "before": before, "after": after})
    if old["scenario_id"] != new["scenario_id"]:
        edits.append(
            {"target": "scenario", "before": old["scenario_id"], "after": new["scenario_id"]}
        )
    old_lines = {line["line_id"]: line for line in old["lines"]}
    new_lines = {line["line_id"]: line for line in new["lines"]}
    for line_id in sorted(set(old_lines) | set(new_lines)):
        a, b = old_lines.get(line_id), new_lines.get(line_id)
        if a is None or b is None:
            edits.append(
                {
                    "target": "line_added" if a is None else "line_removed",
                    "line_id": line_id,
                    "before": None
                    if a is None
                    else round(_line_amount(a, old["rates_by_role"]), 2),
                    "after": None if b is None else round(_line_amount(b, new["rates_by_role"]), 2),
                }
            )
            continue
        for role in sorted(set(a["hours"]) | set(b["hours"])):
            before, after = float(a["hours"].get(role, 0.0)), float(b["hours"].get(role, 0.0))
            if not math.isclose(before, after, abs_tol=1e-6):
                edits.append(
                    {
                        "target": "line_hours",
                        "line_id": line_id,
                        "role": role,
                        "before": before,
                        "after": after,
                    }
                )
        if not math.isclose(float(a["expenses"]), float(b["expenses"]), abs_tol=0.005):
            edits.append(
                {
                    "target": "line_expenses",
                    "line_id": line_id,
                    "before": float(a["expenses"]),
                    "after": float(b["expenses"]),
                }
            )
    return edits


def attribute_edits(
    template: dict[str, Any], old: dict[str, Any], new: dict[str, Any]
) -> list[dict[str, Any]]:
    """Infer the most likely reason for each change, from the numbers alone.

    The result is a hypothesis for the learning loop, never a statement of the
    attorney's reasoning. Causes: ``driver_count_changed``, ``implied_count_changed``,
    ``staffing_mix_changed``, ``task_hours_changed``, ``task_removed``,
    ``expense_changed``, ``uniform_scaling``, ``rate_changed``, ``path_changed``.
    """
    edits = diff_budgets(old, new)
    rates_old, rates_new = old["rates_by_role"], new["rates_by_role"]
    old_lines = {line["line_id"]: line for line in old["lines"]}
    new_lines = {line["line_id"]: line for line in new["lines"]}
    tasks = {task["task_id"]: task for task in template["tasks"]}
    out: list[dict[str, Any]] = []

    changed_drivers = {e["driver"]: e for e in edits if e["target"] == "driver"}
    explained: set[str] = set()
    if changed_drivers:
        expected = {
            line["line_id"]: line
            for line in reprice_for_driver_change(template, old, new["drivers"])["lines"]
        }
        for name, edit in changed_drivers.items():
            effect = 0.0
            for line_id, line in expected.items():
                task = tasks.get(line_id, {})
                feeds = task.get("count_driver") == name or (
                    name == "opt_in_count"
                    and (task.get("collective_tiered") or task.get("per_opt_in_expense"))
                )
                if not feeds:
                    continue
                effect += _line_amount(line, rates_old) - _line_amount(
                    old_lines.get(line_id), rates_old
                )
                actual = new_lines.get(line_id)
                if actual and math.isclose(
                    _line_amount(actual, rates_old),
                    _line_amount(line, rates_old),
                    rel_tol=0.005,
                    abs_tol=1.0,
                ):
                    explained.add(line_id)
            out.append(
                {
                    "cause": "driver_count_changed",
                    "driver": name,
                    "before": edit["before"],
                    "after": edit["after"],
                    "driver_provenance": old.get("driver_provenance", {}).get(name, "unknown"),
                    "dollar_effect": round(effect, 2),
                }
            )
    for edit in edits:
        if edit["target"] == "rate":
            hours = sum(line["hours"].get(edit["role"], 0.0) for line in new["lines"])
            out.append(
                {
                    "cause": "rate_changed",
                    "role": edit["role"],
                    "before": edit["before"],
                    "after": edit["after"],
                    "dollar_effect": round(
                        hours * (float(edit["after"] or 0) - float(edit["before"] or 0)), 2
                    ),
                }
            )
        if edit["target"] == "scenario":
            out.append(
                {
                    "cause": "path_changed",
                    "before": edit["before"],
                    "after": edit["after"],
                    "dollar_effect": None,
                }
            )

    line_rows: list[dict[str, Any]] = []
    for line_id in sorted(set(old_lines) | set(new_lines)):
        if line_id in explained:
            continue
        a, b = old_lines.get(line_id), new_lines.get(line_id)
        before, after = _line_amount(a, rates_old), _line_amount(b, rates_old)
        if math.isclose(before, after, abs_tol=0.5) and (a is None) == (b is None):
            hours_same = (
                a is not None
                and b is not None
                and all(
                    math.isclose(a["hours"].get(r, 0.0), b["hours"].get(r, 0.0), abs_tol=1e-6)
                    for r in set(a["hours"]) | set(b["hours"])
                )
            )
            if hours_same:
                continue
        row: dict[str, Any] = {
            "line_id": line_id,
            "utbms_code": utbms_code(line_id),
            "before": round(before, 2),
            "after": round(after, 2),
            "dollar_effect": round(after - before, 2),
            "ratio": round(after / before, 4) if before > 0 else None,
        }
        hours_a = sum(a["hours"].values()) if a else 0.0
        hours_b = sum(b["hours"].values()) if b else 0.0
        task = tasks.get(line_id, {})
        if b is None or (hours_b == 0 and float(b["expenses"]) == 0 and before > 0):
            row["cause"] = "task_removed"
        elif a is not None and math.isclose(hours_a, hours_b, abs_tol=1e-6):
            row["cause"] = "expense_changed"
        elif a is not None and hours_a > 0 and hours_b > 0:
            factor = hours_b / hours_a
            proportional = all(
                math.isclose(
                    b["hours"].get(r, 0.0),
                    a["hours"].get(r, 0.0) * factor,
                    rel_tol=0.05,
                    abs_tol=0.26,
                )
                for r in set(a["hours"]) | set(b["hours"])
            )
            row["hours_ratio"] = round(factor, 4)
            if proportional and task.get("count_driver") and not task.get("base_hours"):
                driver = task["count_driver"]
                row["cause"] = "implied_count_changed"
                row["driver"] = driver
                row["implied_count"] = round(float(old["drivers"].get(driver, 0.0)) * factor, 2)
                row["driver_provenance"] = old.get("driver_provenance", {}).get(driver, "unknown")
            elif proportional:
                row["cause"] = "task_hours_changed"
            else:
                row["cause"] = "staffing_mix_changed"
        else:
            row["cause"] = "task_hours_changed"
        line_rows.append(row)

    ratios = [r["ratio"] for r in line_rows if r.get("ratio")]
    untouched = len(new_lines) - len(line_rows)
    if (
        len(ratios) >= 3
        and untouched <= max(1, len(new_lines) // 5)
        and max(ratios) - min(ratios) <= 0.02
        and not math.isclose(ratios[0], 1.0, abs_tol=0.005)
    ):
        out.append(
            {
                "cause": "uniform_scaling",
                "factor": round(statistics.median(ratios), 4),
                "lines": len(ratios),
                "dollar_effect": round(sum(r["dollar_effect"] for r in line_rows), 2),
            }
        )
    else:
        out.extend(line_rows)
    del rates_new
    return sorted(out, key=lambda r: -abs(r.get("dollar_effect") or 0.0))


def select_why_prompts(
    template: dict[str, Any],
    attributions: list[dict[str, Any]],
    *,
    budget_total_before: float,
    prior_log_ratios: dict[str, list[float]] | None = None,
    prompts_already_asked: int = 0,
) -> list[dict[str, Any]]:
    """Pick the few edits worth one optional question. Usually returns nothing.

    An edit qualifies when it is large (relative and absolute floors both met), when
    it overrides a value the documents supported, or when it is far outside what this
    line's past edits looked like. A per-save and per-matter cap keeps it rare.
    """
    policy = learning_policy(template)
    remaining = int(policy["why_max_per_matter"]) - prompts_already_asked
    if remaining <= 0:
        return []
    floor = max(
        float(policy["why_absolute_floor"]),
        float(policy["why_relative_floor"]) * budget_total_before,
    )
    history = prior_log_ratios or {}
    candidates = []
    for row in attributions:
        effect = abs(row.get("dollar_effect") or 0.0)
        reasons = []
        if effect >= floor:
            reasons.append("large_edit")
        if row.get("driver_provenance") in {"observed_support", "human_confirmed"} and effect > 0:
            reasons.append("overrides_document_supported_value")
        key = row.get("utbms_code") or row.get("driver")
        past = history.get(key or "", [])
        ratio = row.get("ratio") or row.get("hours_ratio")
        if ratio and ratio > 0 and len(past) >= int(policy["why_anomaly_min_history"]):
            spread = statistics.pstdev(past) or 1e-9
            z = abs(math.log(ratio) - statistics.mean(past)) / spread
            if (
                z >= float(policy["why_anomaly_z"])
                and effect >= float(policy["why_absolute_floor"]) / 5
            ):
                reasons.append("unusual_for_this_line")
        if not reasons or row["cause"] not in WHY_REASONS:
            continue
        subject = row.get("driver") or row.get("line_id") or "the whole budget"
        candidates.append(
            {
                "prompt_id": f"why:{row['cause']}:{subject}",
                "cause": row["cause"],
                "subject": subject,
                "dollar_effect": row.get("dollar_effect"),
                "triggered_by": reasons,
                "question": f"Optional: what drove the change to {subject}?",
                "choices": [*WHY_REASONS[row["cause"]], "Other", "Skip"],
            }
        )
    candidates.sort(key=lambda c: (-len(c["triggered_by"]), -abs(c["dollar_effect"] or 0.0)))
    return candidates[: min(int(policy["why_max_per_save"]), remaining)]


# ---------------------------------------------------------------------------
# Billing actuals: LEDES 1998B file reader (no connector)
# ---------------------------------------------------------------------------


def parse_ledes1998b(text: str) -> dict[str, Any]:
    """Aggregate a LEDES 1998B export by UTBMS task code and timekeeper role.

    The file is pipe-delimited; every record ends with ``[]``. Line 1 is the literal
    ``LEDES1998B[]`` and line 2 names the fields. Fee lines carry ``F``, expense lines
    ``E``, invoice-level adjustments ``IF`` and ``IE``.
    """
    records = [chunk.strip() for chunk in text.replace("\r", "").split("[]") if chunk.strip()]
    if len(records) < 2 or records[0].upper() != "LEDES1998B":
        raise LivingBudgetInputError("not a LEDES 1998B file")
    header = [name.strip().upper() for name in records[1].split("|")]
    required = {
        "LAW_FIRM_MATTER_ID",
        "EXP/FEE/INV_ADJ_TYPE",
        "LINE_ITEM_NUMBER_OF_UNITS",
        "LINE_ITEM_TOTAL",
        "LINE_ITEM_TASK_CODE",
        "TIMEKEEPER_CLASSIFICATION",
    }
    if not required <= set(header):
        raise LivingBudgetInputError(
            f"LEDES file is missing fields: {sorted(required - set(header))}"
        )
    by_code: dict[str, dict[str, Any]] = {}
    matters: set[str] = set()
    invoices: set[str] = set()
    unmapped = {"lines": 0, "amount": 0.0}
    adjustments = 0.0
    for raw in records[2:]:
        values = [v.strip() for v in raw.split("|")]
        if len(values) != len(header):
            raise LivingBudgetInputError("LEDES record has the wrong number of fields")
        row = dict(zip(header, values, strict=True))
        matters.add(row["LAW_FIRM_MATTER_ID"])
        invoices.add(row.get("INVOICE_NUMBER", ""))
        kind = row["EXP/FEE/INV_ADJ_TYPE"].upper()
        amount = float(row["LINE_ITEM_TOTAL"] or 0.0)
        code = row["LINE_ITEM_TASK_CODE"].upper()
        if kind in {"IF", "IE"}:
            adjustments += amount
            continue
        if not code:
            unmapped["lines"] += 1
            unmapped["amount"] += amount
            continue
        bucket = by_code.setdefault(code, {"hours": {}, "fees": {}, "expenses": 0.0})
        if kind == "E":
            bucket["expenses"] += amount
            continue
        role = LEDES_ROLE_BY_CLASSIFICATION.get(row["TIMEKEEPER_CLASSIFICATION"].upper())
        if role is None:
            unmapped["lines"] += 1
            unmapped["amount"] += amount
            continue
        bucket["hours"][role] = bucket["hours"].get(role, 0.0) + float(
            row["LINE_ITEM_NUMBER_OF_UNITS"] or 0.0
        )
        bucket["fees"][role] = bucket["fees"].get(role, 0.0) + amount
    if len(matters) != 1:
        raise LivingBudgetInputError("one LEDES file must cover exactly one matter")
    fees = sum(sum(b["fees"].values()) for b in by_code.values())
    expenses = sum(b["expenses"] for b in by_code.values())
    return {
        "matter_id": next(iter(matters)),
        "invoice_count": len(invoices - {""}),
        "by_code": by_code,
        "fees": round(fees, 2),
        "expenses": round(expenses, 2),
        "invoice_adjustments": round(adjustments, 2),
        "unmapped": {"lines": unmapped["lines"], "amount": round(unmapped["amount"], 2)},
        "total": round(fees + expenses + adjustments + unmapped["amount"], 2),
    }


def render_ledes1998b(matter_id: str, lines: list[dict[str, Any]]) -> str:
    """Write synthetic fee and expense lines as a LEDES 1998B file (fixtures and tests)."""
    header = (
        "INVOICE_DATE|INVOICE_NUMBER|CLIENT_ID|LAW_FIRM_MATTER_ID|INVOICE_TOTAL|"
        "BILLING_START_DATE|BILLING_END_DATE|INVOICE_DESCRIPTION|LINE_ITEM_NUMBER|"
        "EXP/FEE/INV_ADJ_TYPE|LINE_ITEM_NUMBER_OF_UNITS|LINE_ITEM_ADJUSTMENT_AMOUNT|"
        "LINE_ITEM_TOTAL|LINE_ITEM_DATE|LINE_ITEM_TASK_CODE|LINE_ITEM_EXPENSE_CODE|"
        "LINE_ITEM_ACTIVITY_CODE|TIMEKEEPER_ID|LINE_ITEM_DESCRIPTION|LAW_FIRM_ID|"
        "LINE_ITEM_UNIT_COST|TIMEKEEPER_NAME|TIMEKEEPER_CLASSIFICATION|CLIENT_MATTER_ID"
    )
    classification = {"partner": "PT", "associate": "AS", "paralegal": "LA"}
    total = sum(float(line["amount"]) for line in lines)
    rows = ["LEDES1998B[]", header + "[]"]
    for number, line in enumerate(lines, start=1):
        is_fee = line["kind"] == "F"
        units = float(line.get("hours", 1.0)) if is_fee else 1.0
        rows.append(
            "|".join(
                [
                    "20260101",
                    "SYN-INV-1",
                    "SYN-CLIENT",
                    matter_id,
                    f"{total:.2f}",
                    "20260101",
                    "20261231",
                    "Synthetic invoice",
                    str(number),
                    line["kind"],
                    f"{units:.2f}",
                    "0.00",
                    f"{float(line['amount']):.2f}",
                    "20260601",
                    line["code"],
                    "" if is_fee else "E100",
                    "A100" if is_fee else "",
                    f"TK-{line.get('role', 'na')}" if is_fee else "",
                    "Synthetic line",
                    "SYN-FIRM",
                    f"{float(line['amount']) / units:.2f}" if units else "0.00",
                    "Synthetic Timekeeper" if is_fee else "",
                    classification.get(line.get("role", ""), "") if is_fee else "",
                    matter_id,
                ]
            )
            + "[]"
        )
    return "\n".join(rows) + "\n"


# ---------------------------------------------------------------------------
# Close-out: why the budget missed or hit
# ---------------------------------------------------------------------------


def _by_code(lines: list[dict[str, Any]], rates: dict[str, float]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for line in lines:
        bucket = out.setdefault(line["utbms_code"], {"hours": 0.0, "fees": 0.0, "expenses": 0.0})
        bucket["hours"] += sum(line["hours"].values())
        bucket["fees"] += sum(h * float(rates[role]) for role, h in line["hours"].items())
        bucket["expenses"] += float(line["expenses"])
    return out


def _total(lines: list[dict[str, Any]], rates: dict[str, float]) -> float:
    return sum(_line_amount(line, rates) for line in lines)


def attribute_close_variance(
    template: dict[str, Any],
    *,
    draft: dict[str, Any],
    final: dict[str, Any],
    close: dict[str, Any],
    actuals: dict[str, Any],
) -> dict[str, Any]:
    """Explain actual cost minus the automated draft as six effects that sum exactly.

    Re-price the draft in steps, changing one thing at a time, then compare with
    billing: resolution path, scope (claims), volume (driver counts), then rate,
    efficiency (hours at budget rates), and expenses.
    """
    rates = draft["rates_by_role"]
    categorical = draft["categorical_drivers"]
    b0 = _total(draft["lines"], rates)
    path = close["resolution_scenario"]
    step1 = price_lines(
        template,
        claims=draft["claims"],
        counts=draft["drivers"],
        categorical=categorical,
        scenario_id=path,
    )
    claims = list(close.get("claims") or draft["claims"])
    step2 = price_lines(
        template, claims=claims, counts=draft["drivers"], categorical=categorical, scenario_id=path
    )
    counts = {
        **draft["drivers"],
        **{k: float(v) for k, v in close.get("actual_counts", {}).items()},
    }
    step3 = price_lines(
        template, claims=claims, counts=counts, categorical=categorical, scenario_id=path
    )
    b1, b2, b3 = _total(step1, rates), _total(step2, rates), _total(step3, rates)
    predicted = _by_code(step3, rates)

    rate_effect = 0.0
    actual_fees = 0.0
    actual_expenses = 0.0
    by_code: dict[str, dict[str, Any]] = {}
    draft_codes = _by_code(draft["lines"], rates)
    final_codes = _by_code(final["lines"], final["rates_by_role"])
    for code in sorted(set(predicted) | set(actuals["by_code"])):
        bucket = actuals["by_code"].get(code, {"hours": {}, "fees": {}, "expenses": 0.0})
        hours = sum(bucket["hours"].values())
        fees = sum(bucket["fees"].values())
        code_rate_effect = sum(
            bucket["fees"].get(role, 0.0) - h * float(rates.get(role, 0.0))
            for role, h in bucket["hours"].items()
        )
        rate_effect += code_rate_effect
        actual_fees += fees
        actual_expenses += float(bucket["expenses"])
        actual_amount = fees + float(bucket["expenses"])
        draft_amount = draft_codes.get(code, {}).get("fees", 0.0) + draft_codes.get(code, {}).get(
            "expenses", 0.0
        )
        final_amount = final_codes.get(code, {}).get("fees", 0.0) + final_codes.get(code, {}).get(
            "expenses", 0.0
        )
        edited = not math.isclose(draft_amount, final_amount, abs_tol=0.5)
        by_code[code] = {
            "predicted_hours_at_actuals": round(predicted.get(code, {}).get("hours", 0.0), 2),
            "actual_hours": round(hours, 2),
            "draft_amount": round(draft_amount, 2),
            "final_amount": round(final_amount, 2),
            "actual_amount": round(actual_amount, 2),
            "attorney_edited": edited,
            "edit_moved_toward_actual": (
                abs(final_amount - actual_amount) < abs(draft_amount - actual_amount)
                if edited
                else None
            ),
        }
    other = float(actuals.get("invoice_adjustments", 0.0)) + float(
        actuals.get("unmapped", {}).get("amount", 0.0)
    )
    b3_fees = sum(v["fees"] for v in predicted.values())
    b3_expenses = sum(v["expenses"] for v in predicted.values())
    effects = {
        "resolution_path": b1 - b0,
        "scope_claims": b2 - b1,
        "volume_driver_counts": b3 - b2,
        "rate": rate_effect,
        "efficiency_hours": (actual_fees - rate_effect) - b3_fees,
        "expenses": actual_expenses - b3_expenses,
        "adjustments_and_unmapped": other,
    }
    actual_total = actual_fees + actual_expenses + other
    policy = learning_policy(template)
    tolerance = float(policy["accuracy_tolerance"])
    final_total = _total(final["lines"], final["rates_by_role"])

    def _score(budget_total: float) -> dict[str, Any]:
        error = (actual_total - budget_total) / budget_total if budget_total else math.inf
        return {
            "budget": round(budget_total, 2),
            "error": round(error, 4),
            "within_tolerance": abs(error) <= tolerance,
        }

    ranked = sorted(effects.items(), key=lambda kv: -abs(kv[1]))
    return {
        "matter_id": draft["matter_id"],
        "archetype_id": draft.get("archetype_id"),
        "data_origin": "synthetic",
        "resolution_scenario": path,
        "budgeted_scenario": draft["scenario_id"],
        "actual_counts": {k: float(v) for k, v in close.get("actual_counts", {}).items()},
        "draft_counts": dict(draft["drivers"]),
        "actual_total": round(actual_total, 2),
        "tolerance": tolerance,
        "auto_draft": _score(b0),
        # Same draft, judged only on the stages the matter actually reached. A case
        # that settles early is not a pricing miss.
        "auto_draft_given_path": _score(b1),
        "attorney_final": _score(final_total),
        "attorney_edits_helped": abs(final_total - actual_total) < abs(b0 - actual_total)
        if not math.isclose(final_total, b0, abs_tol=0.5)
        else None,
        "effects": {k: round(v, 2) for k, v in effects.items()},
        "effects_sum_check": round(b0 + sum(effects.values()) - actual_total, 2),
        "largest_effect": ranked[0][0],
        "by_code": by_code,
    }


# ---------------------------------------------------------------------------
# Self-calibration: a candidate overlay with a backtest, never a silent change
# ---------------------------------------------------------------------------


def _shrunk_factor(log_ratios: list[float], k: float) -> float:
    n = len(log_ratios)
    return math.exp((n / (n + k)) * statistics.mean(log_ratios)) if n else 1.0


def _hours_factors(
    records: list[dict[str, Any]], policy: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    logs: dict[str, list[float]] = {}
    for record in records:
        for code, row in record["by_code"].items():
            if row["predicted_hours_at_actuals"] > 0 and row["actual_hours"] > 0:
                logs.setdefault(code, []).append(
                    math.log(row["actual_hours"] / row["predicted_hours_at_actuals"])
                )
    out = {}
    for code, values in sorted(logs.items()):
        enough = len(values) >= int(policy["min_matters_per_code"])
        out[code] = {
            "n": len(values),
            "raw_ratio": round(math.exp(statistics.mean(values)), 4),
            "factor": round(_shrunk_factor(values, float(policy["shrinkage_k"])), 4)
            if enough
            else 1.0,
            "status": "calibrated" if enough else "insufficient_data",
        }
    return out


def _predict_fees(
    record: dict[str, Any], factors: dict[str, dict[str, Any]], blended: dict[str, float]
) -> float:
    return sum(
        row["predicted_hours_at_actuals"]
        * factors.get(code, {}).get("factor", 1.0)
        * blended.get(code, 0.0)
        for code, row in record["by_code"].items()
    )


def calibrate(
    template: dict[str, Any],
    close_records: list[dict[str, Any]],
    *,
    catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fit a candidate calibration overlay from closed matters and backtest it.

    Hours factors compare billed hours with what the template predicts at the counts
    and path that actually happened, so a matter that simply ran longer than expected
    does not masquerade as a pricing error. Factors shrink toward 1.0 with few
    matters. Resolution-path odds and driver ranges update per archetype with the
    seed prior weighted like ``scenario_prior_weight`` matters.
    """
    if any(r.get("data_origin") != "synthetic" for r in close_records):
        raise LivingBudgetInputError("calibration accepts synthetic close records only")
    policy = learning_policy(template)
    factors = _hours_factors(close_records, policy)

    # Blended actual rate per code is held fixed in the backtest so it isolates hours.
    blended: dict[str, float] = {}
    for record in close_records:
        for code, row in record["by_code"].items():
            if row["actual_hours"] > 0:
                blended.setdefault(code, 0.0)
    fee_sum: dict[str, float] = dict.fromkeys(blended, 0.0)
    hour_sum: dict[str, float] = dict.fromkeys(blended, 0.0)
    for record in close_records:
        for code, row in record["by_code"].items():
            if code in blended and row.get("actual_fees") is not None:
                fee_sum[code] += row["actual_fees"]
                hour_sum[code] += row["actual_hours"]
    for code in blended:
        blended[code] = fee_sum[code] / hour_sum[code] if hour_sum[code] else 1.0

    before, after = [], []
    for index, record in enumerate(close_records):
        actual = sum(
            row["actual_hours"] * blended.get(code, 0.0) for code, row in record["by_code"].items()
        )
        if actual <= 0:
            continue
        rest = close_records[:index] + close_records[index + 1 :]
        held_out = _hours_factors(rest, policy)
        before.append(abs(_predict_fees(record, {}, blended) - actual) / actual)
        after.append(abs(_predict_fees(record, held_out, blended) - actual) / actual)
    mape_before = statistics.mean(before) if before else None
    mape_after = statistics.mean(after) if after else None

    archetypes: dict[str, dict[str, Any]] = {}
    weight = float(policy["scenario_prior_weight"])
    scenario_ids = [s["scenario_id"] for s in template["scenarios"]]
    for archetype_id in sorted({r.get("archetype_id") for r in close_records} - {None}):
        rows = [r for r in close_records if r.get("archetype_id") == archetype_id]
        prior = (catalog or {}).get("archetypes", {}).get(archetype_id, {})
        prior_probs = prior.get("scenario_probabilities") or {
            s: 1 / len(scenario_ids) for s in scenario_ids
        }
        counts = {s: sum(1 for r in rows if r["resolution_scenario"] == s) for s in scenario_ids}
        probabilities = {
            s: round((weight * float(prior_probs[s]) + counts[s]) / (weight + len(rows)), 4)
            for s in scenario_ids
        }
        drift = round(1.0 - sum(probabilities.values()), 4)
        top = max(probabilities, key=probabilities.get)
        probabilities[top] = round(probabilities[top] + drift, 4)
        driver_ranges = {}
        for driver in sorted({d for r in rows for d in r["actual_counts"]}):
            seen = sorted(r["actual_counts"][driver] for r in rows if driver in r["actual_counts"])
            if len(seen) < int(policy["min_matters_per_code"]):
                continue
            w = len(seen) / (len(seen) + float(policy["shrinkage_k"]))
            seed = prior.get("driver_priors", {}).get(driver)
            observed = {
                "min": seen[int(0.1 * (len(seen) - 1))],
                "likely": statistics.median(seen),
                "max": seen[math.ceil(0.9 * (len(seen) - 1))],
            }
            blended_range = {
                key: round(w * observed[key] + (1 - w) * float(seed[key]), 2)
                if seed
                else observed[key]
                for key in ("min", "likely", "max")
            }
            blended_range["likely"] = min(
                max(blended_range["likely"], blended_range["min"]), blended_range["max"]
            )
            driver_ranges[driver] = {**blended_range, "n": len(seen)}
        archetypes[archetype_id] = {
            "n": len(rows),
            "observed_paths": counts,
            "scenario_probabilities": probabilities,
            "driver_ranges": driver_ranges,
        }

    edited = [r for r in close_records if r.get("attorney_edits_helped") is not None]
    draft_hits = sum(1 for r in close_records if r["auto_draft"]["within_tolerance"])
    path_hits = sum(1 for r in close_records if r["auto_draft_given_path"]["within_tolerance"])
    final_hits = sum(1 for r in close_records if r["attorney_final"]["within_tolerance"])
    causes: dict[str, int] = {}
    for record in close_records:
        if not record["auto_draft"]["within_tolerance"]:
            causes[record["largest_effect"]] = causes.get(record["largest_effect"], 0) + 1
    improvement = (mape_before - mape_after) if before else 0.0
    eligible = len(close_records) >= int(policy["min_matters_to_promote"]) and improvement >= float(
        policy["min_backtest_improvement"]
    )
    overlay = {
        "overlay_kind": "living_budget_calibration_overlay",
        "data_origin": "synthetic",
        "status": "candidate_not_applied",
        "base_template_id": template["template_id"],
        "matters": len(close_records),
        "hours_factors": factors,
        "archetypes": archetypes,
        "scorecard": {
            "auto_draft_within_tolerance": round(draft_hits / len(close_records), 4)
            if close_records
            else None,
            "auto_draft_within_tolerance_given_path": round(path_hits / len(close_records), 4)
            if close_records
            else None,
            "attorney_final_within_tolerance": round(final_hits / len(close_records), 4)
            if close_records
            else None,
            "attorney_edits_helped_rate": round(
                sum(1 for r in edited if r["attorney_edits_helped"]) / len(edited), 4
            )
            if edited
            else None,
            "miss_causes": dict(sorted(causes.items(), key=lambda kv: -kv[1])),
        },
        "backtest": {
            "method": "leave-one-out on fee dollars at the counts and path that happened",
            "mean_abs_pct_error_before": round(mape_before, 4) if before else None,
            "mean_abs_pct_error_after": round(mape_after, 4) if after else None,
            "improvement": round(improvement, 4),
        },
        "promotion_gate": {
            "min_matters": int(policy["min_matters_to_promote"]),
            "min_improvement": float(policy["min_backtest_improvement"]),
            "eligible": eligible,
            "requires": "pricing owner approval before the overlay becomes the default",
        },
    }
    overlay["overlay_id"] = "overlay:" + digest_json(overlay).split(":")[-1][:16]
    return overlay


def apply_overlay(
    template: dict[str, Any], overlay: dict[str, Any], *, allow_ineligible: bool = False
) -> dict[str, Any]:
    """Return a NEW template with the overlay's hours factors. The input is untouched."""
    if overlay["base_template_id"] != template["template_id"]:
        raise LivingBudgetInputError("overlay was fitted on a different template")
    if not overlay["promotion_gate"]["eligible"] and not allow_ineligible:
        raise LivingBudgetInputError("overlay has not passed its promotion gate")
    calibrated = copy.deepcopy(template)
    for task in calibrated["tasks"]:
        factor = overlay["hours_factors"].get(utbms_code(task["task_id"]), {}).get("factor", 1.0)
        for key in ("base_hours", "per_unit_hours"):
            if key in task:
                task[key] = {role: round(float(h) * factor, 4) for role, h in task[key].items()}
    calibrated["calibration_overlay_id"] = overlay["overlay_id"]
    return calibrated


def apply_overlay_to_catalog(
    catalog: dict[str, Any], overlay: dict[str, Any], *, allow_ineligible: bool = False
) -> dict[str, Any]:
    """Return a NEW archetype catalog with learned path odds and driver ranges."""
    if not overlay["promotion_gate"]["eligible"] and not allow_ineligible:
        raise LivingBudgetInputError("overlay has not passed its promotion gate")
    updated = copy.deepcopy(catalog)
    for archetype_id, learned in overlay["archetypes"].items():
        target = updated["archetypes"].get(archetype_id)
        if target is None:
            continue
        target["scenario_probabilities"] = dict(learned["scenario_probabilities"])
        for driver, spec in learned["driver_ranges"].items():
            target["driver_priors"][driver] = {k: spec[k] for k in ("min", "likely", "max")}
    updated["calibration_overlay_id"] = overlay["overlay_id"]
    return updated


# ---------------------------------------------------------------------------
# Synthetic closed-matter generator with a known hidden truth
# ---------------------------------------------------------------------------


def simulate_closed_matter(
    template: dict[str, Any],
    catalog: dict[str, Any],
    *,
    archetype_id: str,
    index: int,
    seed: int,
    truth: dict[str, Any],
) -> dict[str, Any]:
    """One synthetic matter from draft to close, with a hidden truth to recover.

    ``truth`` holds what the template gets wrong on purpose: ``hours_bias`` per task
    code, ``path_probabilities``, ``count_shift`` per driver, ``rate_drift``, and how
    well the simulated attorney anticipates it (``attorney_insight`` 0 to 1).
    """
    rng = random.Random(f"{seed}:{archetype_id}:{index}")
    archetype = catalog["archetypes"][archetype_id]
    drivers = {
        name: {"min": 0, "likely": 0, "max": 0, "provenance": "not_applicable"}
        for name in (
            "opt_in_count",
            "flsa_weekly_unpaid_ot_hours",
            "flsa_regular_hourly_rate",
            "flsa_weeks_in_lookback",
        )
    }
    for name, prior in archetype["driver_priors"].items():
        drivers[name] = {**prior, "provenance": "archetype_prior"}
    state = {
        "claims": list(archetype["claims"]),
        "drivers": drivers,
        "categorical_drivers": {
            "liability_dispute": {"value": "disputed", "provenance": "archetype_prior"},
            "venue_difficulty": {"value": "neutral", "provenance": "archetype_prior"},
        },
        "scenario_probabilities": dict(archetype["scenario_probabilities"]),
    }
    matter_id = f"SYN-{archetype_id[-12:]}-{index:03d}"
    draft = build_draft_budget(template, state, matter_id=matter_id, archetype_id=archetype_id)

    insight = float(truth.get("attorney_insight", 0.5))
    final = copy.deepcopy(draft)
    for line in final["lines"]:
        bias = float(truth.get("hours_bias", {}).get(line["utbms_code"], 1.0))
        if math.isclose(bias, 1.0) or rng.random() > 0.6:
            continue
        guess = 1.0 + (bias - 1.0) * insight + rng.gauss(0.0, 0.08)
        line["hours"] = {role: round(h * guess, 1) for role, h in line["hours"].items()}
    final["totals"] = budget_totals(final)

    path_probs = truth.get("path_probabilities", {}).get(
        archetype_id, archetype["scenario_probabilities"]
    )
    ids = list(path_probs)
    path = rng.choices(ids, [path_probs[s] for s in ids])[0]
    counts = {}
    for name, prior in archetype["driver_priors"].items():
        shift = float(truth.get("count_shift", {}).get(name, 0.0))
        low, likely, high = (
            float(prior["min"]),
            float(prior["likely"]) + shift,
            float(prior["max"]) + shift,
        )
        value = (
            low
            if math.isclose(low, high)
            else rng.triangular(low, high, min(max(likely, low), high))
        )
        counts[name] = float(round(value))
    lines = price_lines(
        template,
        claims=state["claims"],
        counts={**draft["drivers"], **counts},
        categorical=state["categorical_drivers"],
        scenario_id=path,
    )
    drift = float(truth.get("rate_drift", 1.0))
    ledes_lines = []
    for line in lines:
        bias = float(truth.get("hours_bias", {}).get(line["utbms_code"], 1.0))
        noise = math.exp(rng.gauss(0.0, float(truth.get("noise_sd", 0.15))))
        for role, hours in line["hours"].items():
            billed = round(hours * bias * noise, 1)
            if billed > 0:
                ledes_lines.append(
                    {
                        "kind": "F",
                        "code": line["utbms_code"],
                        "role": role,
                        "hours": billed,
                        "amount": round(billed * float(template["rates_by_role"][role]) * drift, 2),
                    }
                )
        if line["expenses"] > 0:
            ledes_lines.append(
                {"kind": "E", "code": line["utbms_code"], "amount": round(line["expenses"], 2)}
            )
    actuals = parse_ledes1998b(render_ledes1998b(matter_id, ledes_lines))
    record = attribute_close_variance(
        template,
        draft=draft,
        final=final,
        close={"resolution_scenario": path, "claims": state["claims"], "actual_counts": counts},
        actuals=actuals,
    )
    for code, row in record["by_code"].items():
        row["actual_fees"] = round(
            sum(actuals["by_code"].get(code, {}).get("fees", {}).values()), 2
        )
    return record


def simulate_closed_matters(
    template: dict[str, Any],
    catalog: dict[str, Any],
    *,
    matters_per_archetype: int,
    seed: int,
    truth: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        simulate_closed_matter(
            template, catalog, archetype_id=archetype_id, index=i, seed=seed, truth=truth
        )
        for archetype_id in sorted(catalog["archetypes"])
        for i in range(matters_per_archetype)
    ]

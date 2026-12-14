"""Capture attorney budget edits automatically by diffing workbook versions.

SYNTHETIC-ONLY proof of concept. The attorney never fills in a change form. The
workflow keeps three versions of the same UTBMS budget form and derives everything
else:

- ``auto_draft``: the workbook the automated workflow produced;
- ``attorney_edited``: the same workbook after the attorney changed cells in Excel;
- ``actuals``: what was billed, by UTBMS code, as the matter runs or closes.

From those this module computes the cell-level diff, rolls it up by phase, infers
*candidate* reasons (never asserted as fact), translates edits into implied driver
corrections, and, once actuals exist, scores whether the auto-draft or the attorney's
version was closer and which codes missed tolerance.

Every inferred reason and learning signal is a candidate for the reviewed learning
gate. Nothing here mutates a template, profile, guideline, or budget, and nothing is
written outside the run directory.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from statistics import median
from typing import Any

from .budget_form import (
    _CODE_RE,
    _PHASE_TASKS,
    _ROW_KINDS,
    AMOUNT_BILLED_HEADER,
    AMOUNT_HEADER,
    TASK_HEADER,
)
from .util import digest_json, write_json

BUDGET_VERSION_RECORD_FILENAME = "budget_version_record.json"
BUDGET_VERSION_NOTES_FILENAME = "budget_version_record.md"
BUDGET_EDIT_SIGNALS_FILENAME = "budget_edit_learning_signals.json"
NEW_AMOUNT_HEADER = "New Budgeted Amount"
DEFAULT_TOLERANCE = 0.10
MIN_MATTERS_FOR_SIGNAL = 5
# Which case driver a UTBMS line mostly tracks. Candidate mapping, synthetic.
CODE_DRIVER_HINTS = {
    "L310": "written_discovery_rounds",
    "L320": "esi_volume",
    "L330": "num_depositions",
    "L340": "num_experts",
    "L130": "num_experts",
    "L240": "num_dispositive_motions",
    "L440": "trial_days",
    "L450": "trial_days",
    "E119": "num_experts",
    "E115": "num_depositions",
}
SIDE_EFFECTS = {
    "attorney_reason_form_required": False,
    "template_mutated": False,
    "budget_adopted": False,
    "carrier_submission_performed": False,
    "lake_write_performed": False,
    "sqlite_write_performed": False,
    "model_call_performed": False,
    "silent_learning_performed": False,
}
_PHASE_OF = {task: phase for phase, tasks in _PHASE_TASKS.items() for task in tasks}
_ROUND_RE = re.compile(r"^\d+(000|500)$")


class BudgetVersionCaptureError(ValueError):
    """Raised when a workbook cannot be read as a UTBMS budget form."""


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def read_budget_form(path: str | Path) -> dict[str, Any]:
    """Read task-level amounts from a UTBMS budget form workbook.

    Only numeric task-row cells are read; formula cells are ignored so the totals are
    rebuilt from the task rows and cannot be spoofed by a broken formula.
    """
    from openpyxl import load_workbook

    ws = load_workbook(Path(path), data_only=False).active
    columns: dict[str, int] = {}
    task_col = 1
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 40)):
        for cell in row:
            if not isinstance(cell.value, str):
                continue
            text = cell.value.strip()
            if text in (AMOUNT_HEADER, AMOUNT_BILLED_HEADER, NEW_AMOUNT_HEADER):
                columns[text] = cell.column
            elif TASK_HEADER in text:
                task_col = cell.column
    if AMOUNT_HEADER not in columns:
        raise BudgetVersionCaptureError(f"{path}: no '{AMOUNT_HEADER}' column")

    budget: dict[str, float] = {}
    billed: dict[str, float] = {}
    phase_cells: dict[str, float] = {}
    for row_index in range(1, ws.max_row + 1):
        label = ws.cell(row=row_index, column=task_col).value
        if not isinstance(label, str):
            continue
        match = _CODE_RE.search(label)
        if match is None:
            continue
        code = match.group(1)
        amount = _number(ws.cell(row=row_index, column=columns[AMOUNT_HEADER]).value)
        # An attorney's revision typed into "New Budgeted Amount" wins over the original.
        if NEW_AMOUNT_HEADER in columns:
            revised = _number(ws.cell(row=row_index, column=columns[NEW_AMOUNT_HEADER]).value)
            if revised is not None:
                amount = revised
        if _ROW_KINDS.get(code) == "phase":
            if amount is not None:
                phase_cells[code] = amount
            continue
        if amount is not None:
            budget[code] = amount
        if AMOUNT_BILLED_HEADER in columns:
            spent = _number(ws.cell(row=row_index, column=columns[AMOUNT_BILLED_HEADER]).value)
            if spent is not None:
                billed[code] = spent
    return {"budget": budget, "billed": billed, "phase_cells": phase_cells}


def _phase_totals(amounts: dict[str, float]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for code, amount in amounts.items():
        phase = _PHASE_OF.get(code, "unmapped")
        totals[phase] = round(totals.get(phase, 0.0) + amount, 2)
    return totals


def _infer_reasons(
    edit: dict[str, Any], phase_ratio: dict[str, float], uniform_ratio: float | None
) -> list[dict[str, Any]]:
    """Candidate explanations for one edit. Hypotheses only; never asserted."""
    reasons: list[dict[str, Any]] = []
    before, after = edit["auto_draft"], edit["attorney_edited"]
    if before == 0 and after > 0:
        reasons.append({"reason": "scope_added_line_the_draft_omitted", "confidence": "high"})
    elif after == 0 and before > 0:
        reasons.append({"reason": "scope_removed_line_not_needed", "confidence": "high"})
    else:
        ratio = after / before
        if uniform_ratio is not None and math.isclose(ratio, uniform_ratio, rel_tol=0.01):
            reasons.append({"reason": "across_the_board_adjustment", "confidence": "high"})
        elif math.isclose(ratio, phase_ratio.get(edit["phase"], math.nan), rel_tol=0.01):
            reasons.append({"reason": "whole_phase_rescaled", "confidence": "medium"})
        driver = CODE_DRIVER_HINTS.get(edit["code"])
        if driver:
            reasons.append(
                {
                    "reason": "driver_assumption_corrected",
                    "driver": driver,
                    "implied_driver_ratio": round(ratio, 4),
                    "confidence": "medium",
                }
            )
    if after > 0 and _ROUND_RE.match(str(int(after))) and after == int(after):
        reasons.append({"reason": "rounded_to_a_judgment_figure", "confidence": "low"})
    if not reasons:
        reasons.append({"reason": "unexplained_line_judgment", "confidence": "low"})
    return reasons


def diff_budget_versions(
    auto_draft: dict[str, float], attorney_edited: dict[str, float]
) -> dict[str, Any]:
    """Cell-level diff of two budgets keyed by UTBMS code, with inferred reasons."""
    codes = sorted(set(auto_draft) | set(attorney_edited))
    auto_phase, edited_phase = _phase_totals(auto_draft), _phase_totals(attorney_edited)
    phase_ratio = {
        phase: edited_phase.get(phase, 0.0) / total for phase, total in auto_phase.items() if total
    }
    ratios = [
        attorney_edited.get(c, 0.0) / auto_draft[c] for c in codes if auto_draft.get(c, 0.0) > 0
    ]
    uniform_ratio = None
    if (
        len(ratios) >= 3
        and not math.isclose(ratios[0], 1.0, rel_tol=1e-9)
        and all(math.isclose(r, ratios[0], rel_tol=0.01) for r in ratios)
    ):
        uniform_ratio = ratios[0]

    edits = []
    for code in codes:
        before, after = auto_draft.get(code, 0.0), attorney_edited.get(code, 0.0)
        if math.isclose(before, after, abs_tol=0.005):
            continue
        edit = {
            "code": code,
            "phase": _PHASE_OF.get(code, "unmapped"),
            "auto_draft": round(before, 2),
            "attorney_edited": round(after, 2),
            "delta": round(after - before, 2),
            "relative_change": round((after - before) / before, 4) if before else None,
        }
        edit["inferred_reason_candidates"] = _infer_reasons(edit, phase_ratio, uniform_ratio)
        edits.append(edit)
    auto_total, edited_total = sum(auto_draft.values()), sum(attorney_edited.values())
    return {
        "edit_count": len(edits),
        "untouched_line_count": len(codes) - len(edits),
        "accepted_without_change": not edits,
        "auto_draft_total": round(auto_total, 2),
        "attorney_edited_total": round(edited_total, 2),
        "total_delta": round(edited_total - auto_total, 2),
        "total_relative_change": round((edited_total - auto_total) / auto_total, 4)
        if auto_total
        else None,
        "phase_deltas": {
            phase: round(edited_phase.get(phase, 0.0) - auto_phase.get(phase, 0.0), 2)
            for phase in sorted(set(auto_phase) | set(edited_phase))
            if not math.isclose(
                edited_phase.get(phase, 0.0), auto_phase.get(phase, 0.0), abs_tol=0.005
            )
        },
        "edits": edits,
    }


def score_against_actuals(
    auto_draft: dict[str, float],
    attorney_edited: dict[str, float],
    actuals: dict[str, float],
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    matter_closed: bool = False,
) -> dict[str, Any]:
    """Compare both budget versions with what was actually billed.

    While a matter is open only overruns are meaningful (spend can still grow); once it
    is closed, under-runs count as misses too.
    """
    rows = []
    for code in sorted(set(auto_draft) | set(attorney_edited) | set(actuals)):
        actual = actuals.get(code, 0.0)
        auto, edited = auto_draft.get(code, 0.0), attorney_edited.get(code, 0.0)
        if not matter_closed and actual <= edited * (1 + tolerance):
            status = "within_budget_so_far"
        elif edited == 0:
            status = "unbudgeted_spend" if actual > 0 else "within_tolerance"
        else:
            miss = (actual - edited) / edited
            status = (
                "within_tolerance"
                if abs(miss) <= tolerance
                else ("over_tolerance" if miss > 0 else "under_tolerance")
            )
        auto_error, edited_error = abs(auto - actual), abs(edited - actual)
        closer = "tie"
        if not math.isclose(auto_error, edited_error, abs_tol=0.005):
            closer = "attorney_edited" if edited_error < auto_error else "auto_draft"
        rows.append(
            {
                "code": code,
                "phase": _PHASE_OF.get(code, "unmapped"),
                "auto_draft": round(auto, 2),
                "attorney_edited": round(edited, 2),
                "actual": round(actual, 2),
                "variance_vs_attorney_edited": round(actual - edited, 2),
                "status": status,
                "closer_version": closer,
                "driver_hint": CODE_DRIVER_HINTS.get(code),
            }
        )
    actual_total = sum(actuals.values())
    auto_total, edited_total = sum(auto_draft.values()), sum(attorney_edited.values())
    result: dict[str, Any] = {
        "matter_closed": matter_closed,
        "tolerance": tolerance,
        "actual_total": round(actual_total, 2),
        "rows": rows,
        "missed_tolerance_codes": [
            r["code"]
            for r in rows
            if r["status"] in ("over_tolerance", "under_tolerance", "unbudgeted_spend")
        ],
    }
    if matter_closed and actual_total:
        result["auto_draft_total_error"] = round((auto_total - actual_total) / actual_total, 4)
        result["attorney_edited_total_error"] = round(
            (edited_total - actual_total) / actual_total, 4
        )
        result["edit_improved_accuracy"] = abs(edited_total - actual_total) < abs(
            auto_total - actual_total
        )
        result["line_wins"] = {
            who: sum(1 for r in rows if r["closer_version"] == who)
            for who in ("auto_draft", "attorney_edited", "tie")
        }
    return result


def capture_budget_versions(
    *,
    matter_ref: str,
    auto_draft_path: str | Path,
    attorney_edited_path: str | Path,
    actuals_path: str | Path | None = None,
    matter_closed: bool = False,
    tolerance: float = DEFAULT_TOLERANCE,
    context: dict[str, Any] | None = None,
    out_dir: str | Path,
) -> tuple[dict[str, Any], Path]:
    """Build the three-version record for one matter from workbooks alone."""
    auto = read_budget_form(auto_draft_path)["budget"]
    edited_form = read_budget_form(attorney_edited_path)
    edited = edited_form["budget"]
    diff = diff_budget_versions(auto, edited)
    unallocated = {
        phase: round(value - _phase_totals(edited).get(phase, 0.0), 2)
        for phase, value in edited_form["phase_cells"].items()
        if not math.isclose(value, _phase_totals(edited).get(phase, 0.0), abs_tol=0.005)
    }
    record: dict[str, Any] = {
        "matter_ref": matter_ref,
        "data_origin": "synthetic",
        "context": context or {},
        "versions": {
            "auto_draft": {"hash": digest_json(auto), "amounts_by_code": auto},
            "attorney_edited": {"hash": digest_json(edited), "amounts_by_code": edited},
        },
        "attorney_edit_capture": diff,
        "phase_subtotals_edited_without_task_changes": unallocated,
        "reasons_are_inferred_candidates": True,
        "side_effects": dict(SIDE_EFFECTS),
    }
    if actuals_path is not None:
        actuals = read_budget_form(actuals_path)["billed"]
        record["versions"]["actuals"] = {"hash": digest_json(actuals), "amounts_by_code": actuals}
        record["actuals_scorecard"] = score_against_actuals(
            auto, edited, actuals, tolerance=tolerance, matter_closed=matter_closed
        )
    record["record_id"] = f"budget-version-record:{digest_json(record).split(':')[-1][:16]}"
    run_dir = Path(out_dir)
    write_json(run_dir / BUDGET_VERSION_RECORD_FILENAME, record)
    (run_dir / BUDGET_VERSION_NOTES_FILENAME).write_text(
        _markdown(record), encoding="utf-8", newline="\n"
    )
    return record, run_dir


def aggregate_edit_signals(
    records: list[dict[str, Any]], *, min_matters: int = MIN_MATTERS_FOR_SIGNAL
) -> dict[str, Any]:
    """Turn many matters' edits into template-change candidates for human review.

    A signal needs at least ``min_matters`` matters editing the same line in the same
    direction. One attorney's one edit never moves anything.
    """
    by_key: dict[tuple[str, str], list[float]] = {}
    seen: dict[tuple[str, str], int] = {}
    for record in records:
        group = str(record.get("context", {}).get("case_archetype", "unspecified"))
        auto = record["versions"]["auto_draft"]["amounts_by_code"]
        edited = record["versions"]["attorney_edited"]["amounts_by_code"]
        for code in set(auto) | set(edited):
            key = (group, code)
            seen[key] = seen.get(key, 0) + 1
            before, after = auto.get(code, 0.0), edited.get(code, 0.0)
            if before > 0 and not math.isclose(before, after, abs_tol=0.005):
                by_key.setdefault(key, []).append(after / before)
    signals = []
    for (group, code), ratios in sorted(by_key.items()):
        up = sum(1 for r in ratios if r > 1)
        consistent = max(up, len(ratios) - up) / len(ratios)
        enough = len(ratios) >= min_matters and consistent >= 0.8
        signals.append(
            {
                "case_archetype": group,
                "code": code,
                "driver_hint": CODE_DRIVER_HINTS.get(code),
                "matters_seen": seen[(group, code)],
                "matters_edited": len(ratios),
                "edit_rate": round(len(ratios) / seen[(group, code)], 4),
                "median_adjustment_ratio": round(median(ratios), 4),
                "direction_consistency": round(consistent, 4),
                "status": "template_change_candidate_for_review"
                if enough
                else "insufficient_evidence_keep_watching",
            }
        )
    total = len(records)
    untouched = sum(1 for r in records if r["attorney_edit_capture"]["accepted_without_change"])
    return {
        "matter_count": total,
        "accepted_without_change_rate": round(untouched / total, 4) if total else None,
        "min_matters_for_signal": min_matters,
        "signals": signals,
        "auto_applied": False,
        "next_gate": "reviewed_learning_gate",
    }


def _markdown(record: dict[str, Any]) -> str:
    diff = record["attorney_edit_capture"]
    lines = [
        f"# Budget version record: {record['matter_ref']} (synthetic)",
        "",
        (
            f"Auto-draft ${diff['auto_draft_total']:,.0f}; attorney-edited "
            f"${diff['attorney_edited_total']:,.0f}; {diff['edit_count']} lines changed, "
            f"{diff['untouched_line_count']} accepted as drafted."
        ),
        "",
        "| Code | Auto-draft | Attorney | Change | Inferred reason candidates |",
        "|---|---|---|---|---|",
    ]
    for e in diff["edits"]:
        reasons = "; ".join(r["reason"] for r in e["inferred_reason_candidates"])
        lines.append(
            f"| {e['code']} | ${e['auto_draft']:,.0f} | ${e['attorney_edited']:,.0f} | "
            f"${e['delta']:+,.0f} | {reasons} |"
        )
    score = record.get("actuals_scorecard")
    if score:
        lines += [
            "",
            (
                f"Actuals ${score['actual_total']:,.0f}; missed tolerance: "
                f"{', '.join(score['missed_tolerance_codes']) or 'none'}."
            ),
        ]
        if "edit_improved_accuracy" in score:
            lines.append(
                f"Auto-draft error {score['auto_draft_total_error']:+.1%}; attorney-edited error "
                f"{score['attorney_edited_total_error']:+.1%}."
            )
    lines += ["", "Reasons are inferred candidates, not attorney statements.", ""]
    return "\n".join(lines)

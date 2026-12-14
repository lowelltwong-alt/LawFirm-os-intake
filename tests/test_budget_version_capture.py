import shutil

import pytest
from openpyxl import load_workbook

from lawfirm_os_intake.budget_form import _CODE_RE, render_budget_form
from lawfirm_os_intake.budget_version_capture import (
    BudgetVersionCaptureError,
    aggregate_edit_signals,
    capture_budget_versions,
    diff_budget_versions,
    read_budget_form,
    score_against_actuals,
)
from lawfirm_os_intake.cli import main
from lawfirm_os_intake.models import BudgetProposal
from lawfirm_os_intake.util import load_json

BUDGET = (
    "examples/synthetic/labor-employment/replay-inputs/epli-carrier-clean/"
    "legal_budget_proposal.json"
)


def _set(path, column, values):
    wb = load_workbook(path)
    ws = wb.active
    for row in range(1, ws.max_row + 1):
        label = ws.cell(row=row, column=1).value
        match = _CODE_RE.search(label) if isinstance(label, str) else None
        if match and match.group(1) in values:
            ws.cell(row=row, column=column, value=values[match.group(1)])
    wb.save(path)


@pytest.fixture
def workbooks(repo_root, tmp_path):
    budget = BudgetProposal.model_validate(load_json(repo_root / BUDGET))
    auto = render_budget_form(budget, tmp_path / "auto.xlsx")
    amounts = read_budget_form(auto)["budget"]
    edited = tmp_path / "edited.xlsx"
    shutil.copy(auto, edited)
    code = "L330" if "L330" in amounts else min(amounts)
    _set(edited, 2, {code: amounts[code] * 1.5, "L150": 1500})
    return auto, edited, amounts, code


def test_diff_is_captured_from_workbooks_alone(workbooks, tmp_path):
    auto, edited, _amounts, code = workbooks
    record, run_dir = capture_budget_versions(
        matter_ref="synthetic-matter-001",
        auto_draft_path=auto,
        attorney_edited_path=edited,
        out_dir=tmp_path / "out",
    )
    capture = record["attorney_edit_capture"]
    by_code = {e["code"]: e for e in capture["edits"]}
    assert by_code[code]["relative_change"] == pytest.approx(0.5)
    assert capture["untouched_line_count"] >= 1
    assert record["side_effects"]["attorney_reason_form_required"] is False
    assert all(v is False for v in record["side_effects"].values())
    assert (run_dir / "budget_version_record.json").exists()


def test_unchanged_workbook_is_an_acceptance_signal(workbooks):
    _auto, _, amounts, _ = workbooks
    diff = diff_budget_versions(amounts, dict(amounts))
    assert diff["accepted_without_change"] is True
    assert diff["edits"] == []


def test_inferred_reasons():
    auto = {"L330": 20000.0, "L310": 8000.0, "L210": 6000.0, "L150": 0.0}
    edited = {"L330": 30000.0, "L310": 8000.0, "L210": 0.0, "L150": 1500.0}
    by_code = {e["code"]: e for e in diff_budget_versions(auto, edited)["edits"]}
    reasons = lambda c: {r["reason"] for r in by_code[c]["inferred_reason_candidates"]}
    assert "driver_assumption_corrected" in reasons("L330")
    assert "scope_removed_line_not_needed" in reasons("L210")
    assert "scope_added_line_the_draft_omitted" in reasons("L150")
    assert "L310" not in by_code
    haircut = diff_budget_versions(auto, {k: v * 0.9 for k, v in auto.items()})
    assert all(
        e["inferred_reason_candidates"][0]["reason"] == "across_the_board_adjustment"
        for e in haircut["edits"]
    )


def test_actuals_scorecard_says_who_was_closer():
    auto = {"L330": 20000.0, "L310": 8000.0}
    edited = {"L330": 30000.0, "L310": 8000.0}
    closed = score_against_actuals(
        auto, edited, {"L330": 31000.0, "L310": 12000.0}, matter_closed=True
    )
    rows = {r["code"]: r for r in closed["rows"]}
    assert rows["L330"]["closer_version"] == "attorney_edited"
    assert rows["L330"]["status"] == "within_tolerance"
    assert closed["missed_tolerance_codes"] == ["L310"]
    assert closed["edit_improved_accuracy"] is True
    still_open = score_against_actuals(auto, edited, {"L330": 5000.0}, matter_closed=False)
    assert still_open["missed_tolerance_codes"] == []
    assert "edit_improved_accuracy" not in still_open


def test_actuals_read_from_billed_column(workbooks, tmp_path):
    auto, edited, amounts, code = workbooks
    actuals = tmp_path / "actuals.xlsx"
    shutil.copy(edited, actuals)
    _set(actuals, 3, {code: amounts[code] * 2})
    record, _ = capture_budget_versions(
        matter_ref="synthetic-matter-001",
        auto_draft_path=auto,
        attorney_edited_path=edited,
        actuals_path=actuals,
        matter_closed=True,
        out_dir=tmp_path / "out",
    )
    assert code in record["actuals_scorecard"]["missed_tolerance_codes"]


def test_learning_signal_needs_several_matters():
    def rec(ratio):
        return {
            "context": {"case_archetype": "le_single_plaintiff_discrimination_retaliation"},
            "versions": {
                "auto_draft": {"amounts_by_code": {"L330": 20000.0, "L310": 8000.0}},
                "attorney_edited": {"amounts_by_code": {"L330": 20000.0 * ratio, "L310": 8000.0}},
            },
            "attorney_edit_capture": {"accepted_without_change": ratio == 1.0},
        }

    one = aggregate_edit_signals([rec(1.4)])
    assert one["signals"][0]["status"] == "insufficient_evidence_keep_watching"
    many = aggregate_edit_signals([rec(r) for r in (1.3, 1.4, 1.5, 1.35, 1.45, 1.0)])
    signal = many["signals"][0]
    assert signal["status"] == "template_change_candidate_for_review"
    assert signal["median_adjustment_ratio"] == pytest.approx(1.4)
    assert signal["driver_hint"] == "num_depositions"
    assert many["auto_applied"] is False
    assert many["accepted_without_change_rate"] == pytest.approx(1 / 6, abs=1e-4)


def test_rejects_non_budget_workbook(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "other.xlsx"
    Workbook().save(path)
    with pytest.raises(BudgetVersionCaptureError):
        read_budget_form(path)


def test_cli(workbooks, tmp_path, capsys):
    auto, edited, _, _ = workbooks
    code = main(
        [
            "capture-budget-edit",
            "--matter-ref",
            "synthetic-matter-001",
            "--auto-draft",
            str(auto),
            "--attorney-edited",
            str(edited),
            "--out-dir",
            str(tmp_path / "cli"),
        ]
    )
    assert code == 0
    assert '"edit_count": 2' in capsys.readouterr().out

import copy
import json

import pytest

from lawfirm_os_intake.cli import main
from lawfirm_os_intake.living_budget import DEFAULT_LIVING_BUDGET_TEMPLATE, LivingBudgetInputError
from lawfirm_os_intake.living_budget_extraction import DEFAULT_ARCHETYPE_CATALOG
from lawfirm_os_intake.living_budget_trigger import (
    DEFAULT_MATTER_OPENED_EVENT,
    HUMAN_CONFIRMATIONS_STILL_REQUIRED,
    REAL_DATA_FLAGS,
    auto_draft_from_matter_opened,
    run_matter_opened_trigger,
)
from lawfirm_os_intake.util import load_json


@pytest.fixture
def inputs(repo_root):
    event_path = repo_root / DEFAULT_MATTER_OPENED_EVENT
    event = load_json(event_path)
    return {
        "event": event,
        "documents": load_json(event_path.parent / event["documents_ref"]),
        "extraction": load_json(event_path.parent / event["extraction_ref"]),
        "template": load_json(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE),
        "catalog": load_json(repo_root / DEFAULT_ARCHETYPE_CATALOG),
    }


def test_matter_number_event_drafts_budget_with_no_human_check(inputs):
    record = auto_draft_from_matter_opened(**inputs)

    assert record["status"] == "auto_draft_pending_attorney_review"
    assert record["budget_version"] == "auto_draft"
    assert record["trigger"]["pre_budget_human_check"] == "none_synthetic_test_data_only"
    assert record["matter_number"] == "SYN-LE-000001"
    assert record["budget"]["expected_cost"] > 0
    assert record["budget"]["p10"] <= record["budget"]["p50"] <= record["budget"]["p90"]


def test_auto_draft_is_a_proposal_and_keeps_human_confirmations(inputs):
    record = auto_draft_from_matter_opened(**inputs)

    assert record["human_confirmation_still_required"] == list(HUMAN_CONFIRMATIONS_STILL_REQUIRED)
    assert not any(record["side_effects"].values())
    assert record["side_effects"]["budget_adopted"] is False
    assert record["side_effects"]["model_call_performed"] is False


@pytest.mark.parametrize("name", ["event", "documents", "extraction", "template", "catalog"])
@pytest.mark.parametrize("origin", ["real", "client", None])
def test_refuses_any_input_not_marked_synthetic(inputs, name, origin):
    changed = copy.deepcopy(inputs)
    if origin is None:
        changed[name].pop("data_origin", None)
    else:
        changed[name]["data_origin"] = origin

    with pytest.raises(LivingBudgetInputError, match="synthetic test data only"):
        auto_draft_from_matter_opened(**changed)


@pytest.mark.parametrize("name", ["event", "documents", "extraction"])
@pytest.mark.parametrize("flag", REAL_DATA_FLAGS)
def test_refuses_inputs_flagged_as_real_data(inputs, name, flag):
    changed = copy.deepcopy(inputs)
    changed[name][flag] = True

    with pytest.raises(LivingBudgetInputError, match="synthetic test data only"):
        auto_draft_from_matter_opened(**changed)


def test_refuses_other_event_types_and_missing_matter_number(inputs):
    wrong_type = copy.deepcopy(inputs)
    wrong_type["event"]["event_type"] = "document_received"
    with pytest.raises(LivingBudgetInputError, match="matter_number_assigned"):
        auto_draft_from_matter_opened(**wrong_type)

    no_number = copy.deepcopy(inputs)
    no_number["event"]["matter_number"] = " "
    with pytest.raises(LivingBudgetInputError, match="no matter_number"):
        auto_draft_from_matter_opened(**no_number)


def test_unpriceable_extraction_produces_no_budget(inputs):
    changed = copy.deepcopy(inputs)
    changed["extraction"]["archetype"] = {"value": None, "evidence_ref": None}

    record = auto_draft_from_matter_opened(**changed)

    assert record["status"] == "no_draft_needs_human"
    assert record["budget"] is None
    assert record["budget_readiness"] == "blocked_no_case_type"
    assert record["rejected"]


def test_same_event_gives_same_draft(inputs):
    first = auto_draft_from_matter_opened(**inputs)
    second = auto_draft_from_matter_opened(**copy.deepcopy(inputs))

    assert first == second


def test_cli_writes_auto_draft_record(repo_root, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo_root)

    assert main(["living-budget-auto-draft", "--out-dir", str(tmp_path)]) == 0

    printed = json.loads(capsys.readouterr().out)
    assert printed["status"] == "auto_draft_pending_attorney_review"
    written = load_json(tmp_path / "living_budget_auto_draft.json")
    assert written["record_id"] == printed["record_id"]
    assert "SYNTHETIC TEST DATA ONLY" in (tmp_path / "living_budget_auto_draft.md").read_text()


def test_runner_refuses_event_without_refs(repo_root, tmp_path):
    event = load_json(repo_root / DEFAULT_MATTER_OPENED_EVENT)
    event.pop("extraction_ref")
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event), encoding="utf-8")

    with pytest.raises(LivingBudgetInputError, match="extraction_ref"):
        run_matter_opened_trigger(
            event_path=path,
            template_path=repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE,
            catalog_path=repo_root / DEFAULT_ARCHETYPE_CATALOG,
            out_dir=tmp_path / "out",
        )

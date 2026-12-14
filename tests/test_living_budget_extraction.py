import copy

import pytest

from lawfirm_os_intake.cli import main
from lawfirm_os_intake.living_budget import DEFAULT_LIVING_BUDGET_TEMPLATE, LivingBudgetInputError
from lawfirm_os_intake.living_budget_extraction import (
    DEFAULT_ARCHETYPE_CATALOG,
    build_matter_from_extraction,
    price_extraction,
    run_extraction_eval,
    score_extraction,
)
from lawfirm_os_intake.util import load_json

EXTRACTION_DIR = "examples/synthetic/labor-employment/living-budget/extraction"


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
def overconfident(repo_root):
    return load_json(repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-overconfident.json")


def test_gold_extraction_prices_with_observed_facts(template, catalog, gold):
    priced = price_extraction(template, catalog, gold)
    resolution = priced["resolution"]
    assert resolution["budget_readiness"] == "priced_for_review"
    assert resolution["observed_driver_ids"] == ["esi_custodians"]
    assert resolution["applied_modifiers"] == ["individual_supervisor_defendant"]
    assert priced["forecast"]["outcome_status"] == "computed"
    # Forecasts the documents cannot contain come from the archetype prior, not a guess.
    assert resolution["field_sources"]["num_depositions"] == "archetype_prior"


def test_missing_case_type_blocks_the_budget(template, catalog, gold):
    gold = copy.deepcopy(gold)
    gold["archetype"] = {"value": None}
    priced = price_extraction(template, catalog, gold)
    assert priced["forecast"] is None
    assert priced["resolution"]["budget_readiness"] == "blocked_no_case_type"
    assert priced["resolution"]["questions"][0]["priority"] == "blocks_budget"


def test_missing_outcome_fact_blocks_outcome_not_budget(template, catalog, gold):
    gold = copy.deepcopy(gold)
    gold["facts"]["employer_headcount"] = {"status": "not_stated"}
    priced = price_extraction(template, catalog, gold)
    assert priced["forecast"]["expected_cost"] > 0
    assert priced["forecast"]["outcome_status"] == "blocked_missing_facts"
    assert priced["forecast"]["expected_judgment_exposure"] is None
    assert priced["resolution"]["questions"][0]["field"] == "employer_headcount"


def test_ungrounded_values_are_rejected(template, catalog, overconfident):
    built = build_matter_from_extraction(template, catalog, overconfident)
    rejected = {r["field"] for r in built["resolution"]["rejected"]}
    assert {"num_depositions", "trial_days", "modifier:arbitration_agreement"} <= rejected
    assert built["state"]["drivers"]["num_depositions"]["provenance"] != "observed_support"


def test_wage_hour_without_wage_facts_blocks_outcome(template, catalog, gold):
    extraction = copy.deepcopy(gold)
    extraction["archetype"]["value"] = "le_single_plaintiff_wage_hour"
    priced = price_extraction(template, catalog, extraction)
    assert "flsa_wage_inputs" in priced["forecast"]["outcome_missing_facts"]
    blocked = {
        q["field"] for q in priced["resolution"]["questions"] if q["priority"] == "blocks_outcome"
    }
    assert "flsa_regular_hourly_rate" in blocked


def test_scoring_separates_hallucination_from_missed(catalog, gold, overconfident):
    score = score_extraction(gold, overconfident, catalog)
    assert score["counts"]["hallucinated"] == 2
    assert score["wrong_outcome_facts"] == ["employer_headcount"]
    assert score["modifiers"]["false_positive"] == ["arbitration_agreement"]
    perfect = score_extraction(gold, gold, catalog)
    assert perfect["accuracy_on_stated_facts"] == 1.0
    assert perfect["hallucination_rate"] == 0.0


def test_eval_gates(repo_root, tmp_path):
    report, _ = run_extraction_eval(
        gold_path=repo_root / EXTRACTION_DIR / "le-intake-extraction.gold.json",
        prediction_paths=[
            repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-careful.json",
            repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-overconfident.json",
        ],
        template_path=repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE,
        catalog_path=repo_root / DEFAULT_ARCHETYPE_CATALOG,
        out_dir=tmp_path,
    )
    status = {r["extraction_id"]: r["gate_status"] for r in report["results"]}
    assert status == {"pred-careful": "passed", "pred-overconfident": "failed"}
    assert all(v is False for v in report["side_effects"].values())


def test_rejects_non_synthetic(template, catalog, gold):
    gold = copy.deepcopy(gold)
    gold["data_origin"] = "client_matter"
    with pytest.raises(LivingBudgetInputError):
        build_matter_from_extraction(template, catalog, gold)


def test_cli(repo_root, tmp_path, capsys):
    code = main(
        [
            "living-budget-extraction-eval",
            "--gold",
            str(repo_root / EXTRACTION_DIR / "le-intake-extraction.gold.json"),
            "--prediction",
            str(repo_root / EXTRACTION_DIR / "le-intake-extraction.pred-careful.json"),
            "--template",
            str(repo_root / DEFAULT_LIVING_BUDGET_TEMPLATE),
            "--catalog",
            str(repo_root / DEFAULT_ARCHETYPE_CATALOG),
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert '"gate_status": "passed"' in capsys.readouterr().out

"""Matter-opened trigger: draft the first budget with no human check, on test data only.

SYNTHETIC-ONLY. Owner decision 2026-12-14: a matter-number event may start the first
budget draft with nobody in the loop, but only on synthetic test data. Every input (the
event, the document bundle, the reader's extraction, the template, and the catalog)
must be marked synthetic and must not carry a real-data flag, or the trigger refuses.

What the trigger does not change:

- the result is an ``auto_draft`` proposal waiting for attorney review, never an
  approved or submitted budget;
- matter family, representation posture, and principal party roles are carried as
  unconfirmed and still need human confirmation before the draft is used for anything;
- an extraction that cannot be priced produces no budget, only questions for a human;
- no model is called here. The reader's extraction is an input file, so a stand-in or a
  separately authorized model run supplies it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .living_budget import (
    DEFAULT_LIVING_BUDGET_TEMPLATE,
    SIDE_EFFECT_FLAGS,
    LivingBudgetInputError,
)
from .living_budget_extraction import DEFAULT_ARCHETYPE_CATALOG, price_extraction
from .util import digest_json, load_json, write_json

DEFAULT_MATTER_OPENED_EVENT = (
    "examples/synthetic/labor-employment/living-budget/le-matter-opened-event.json"
)
AUTO_DRAFT_RECORD_FILENAME = "living_budget_auto_draft.json"
AUTO_DRAFT_NOTES_FILENAME = "living_budget_auto_draft.md"
MATTER_OPENED_EVENT_TYPE = "matter_number_assigned"
REAL_DATA_FLAGS = (
    "contains_real_client_data",
    "contains_real_firm_data",
    "contains_real_matter_data",
    "contains_privileged_data",
)
HUMAN_CONFIRMATIONS_STILL_REQUIRED = (
    "matter_family",
    "representation_posture",
    "principal_party_roles",
)


def _require_synthetic_test_data(**payloads: dict[str, Any]) -> None:
    """Refuse unless every input is explicitly synthetic with no real-data flag set."""
    for name, payload in payloads.items():
        if payload.get("data_origin") != "synthetic":
            raise LivingBudgetInputError(
                f"automatic first budget runs on synthetic test data only: {name} is not "
                "marked data_origin=synthetic"
            )
        for flag in REAL_DATA_FLAGS:
            if payload.get(flag):
                raise LivingBudgetInputError(
                    f"automatic first budget runs on synthetic test data only: {name} sets {flag}"
                )


def auto_draft_from_matter_opened(
    *,
    event: dict[str, Any],
    documents: dict[str, Any],
    extraction: dict[str, Any],
    template: dict[str, Any],
    catalog: dict[str, Any],
) -> dict[str, Any]:
    """Return the auto-draft record for one synthetic matter-opened event."""
    _require_synthetic_test_data(
        event=event,
        documents=documents,
        extraction=extraction,
        template=template,
        catalog=catalog,
    )
    if event.get("event_type") != MATTER_OPENED_EVENT_TYPE:
        raise LivingBudgetInputError(
            f"trigger accepts only {MATTER_OPENED_EVENT_TYPE} events, got {event.get('event_type')!r}"
        )
    matter_number = event.get("matter_number")
    if not isinstance(matter_number, str) or not matter_number.strip():
        raise LivingBudgetInputError("matter-opened event has no matter_number")
    if extraction.get("documents_bundle_id") not in (None, documents.get("bundle_id")):
        raise LivingBudgetInputError("extraction was not produced from this document bundle")

    priced = price_extraction(template, catalog, extraction)
    resolution = priced["resolution"]
    result = priced["forecast"]
    record: dict[str, Any] = {
        "record_id": "living-budget-auto-draft:"
        + digest_json([event, documents, extraction]).split(":")[-1][:16],
        "data_origin": "synthetic",
        "matter_number": matter_number,
        "trigger": {
            "event_id": event.get("event_id"),
            "event_type": MATTER_OPENED_EVENT_TYPE,
            "pre_budget_human_check": "none_synthetic_test_data_only",
            "owner_decision": "2026-12-14 automatic on test data only",
        },
        "documents_bundle_id": documents.get("bundle_id"),
        "extraction_id": extraction.get("extraction_id"),
        "extractor": extraction.get("extractor"),
        "template_id": template["template_id"],
        "catalog_id": catalog["catalog_id"],
        "budget_version": "auto_draft",
        "budget_readiness": resolution["budget_readiness"],
        "human_confirmation_still_required": list(HUMAN_CONFIRMATIONS_STILL_REQUIRED),
        "archetype_id": resolution.get("archetype_id"),
        "applied_modifiers": resolution.get("applied_modifiers", []),
        "rejected": resolution.get("rejected", []),
        "questions_for_attorney": resolution.get("questions", []),
        "side_effects": dict(SIDE_EFFECT_FLAGS),
        "boundaries": [
            "synthetic test data only; real matters keep the human check before any budget",
            "auto_draft is a proposal for attorney review; nothing is adopted or submitted",
            "matter family, posture, and party roles remain unconfirmed until a human confirms",
        ],
    }
    if result is None:
        record["status"] = "no_draft_needs_human"
        record["budget"] = None
        return record
    record["status"] = "auto_draft_pending_attorney_review"
    record["budget"] = {
        "expected_cost": result["expected_cost"],
        "p10": result["p10"],
        "p50": result["p50"],
        "p80_reserve": result["p80_reserve"],
        "p90": result["p90"],
        "headline_scenario": result["headline_scenario"],
        "scenario_totals": result["scenario_totals"],
        "outcome_status": result["outcome_status"],
        "outcome_missing_facts": result["outcome_missing_facts"],
        "uncertainty_share_from_unobserved_drivers": resolution.get(
            "uncertainty_share_from_unobserved_drivers"
        ),
        "uncertainty_share_from_resolution_path": resolution.get(
            "uncertainty_share_from_resolution_path"
        ),
    }
    return record


def _markdown(record: dict[str, Any]) -> str:
    lines = [
        f"# Automatic first budget draft: {record['matter_number']}",
        "",
        "SYNTHETIC TEST DATA ONLY. Proposal for attorney review; not adopted or submitted.",
        "",
        f"- Status: {record['status']}",
        f"- Human check before draft: {record['trigger']['pre_budget_human_check']}",
        f"- Case archetype: {record['archetype_id']}",
        f"- Budget readiness: {record['budget_readiness']}",
    ]
    budget = record["budget"]
    if budget is not None:
        lines += [
            f"- Expected cost: ${budget['expected_cost']:,.0f}",
            f"- P10 to P90: ${budget['p10']:,.0f} to ${budget['p90']:,.0f}",
            f"- Outcome model: {budget['outcome_status']}",
        ]
    lines += ["", "## Still needs human confirmation", ""]
    lines += [f"- {item}" for item in record["human_confirmation_still_required"]]
    lines += ["", "## Questions for the attorney", ""]
    questions = record["questions_for_attorney"]
    lines += [f"- [{q['priority']}] {q['field']}" for q in questions] or ["- none"]
    return "\n".join(lines) + "\n"


def run_matter_opened_trigger(
    *,
    event_path: str | Path = DEFAULT_MATTER_OPENED_EVENT,
    template_path: str | Path = DEFAULT_LIVING_BUDGET_TEMPLATE,
    catalog_path: str | Path = DEFAULT_ARCHETYPE_CATALOG,
    out_dir: str | Path,
) -> tuple[dict[str, Any], Path]:
    """Load one matter-opened event and its referenced inputs, then write the auto-draft."""
    event_file = Path(event_path)
    event = load_json(event_file)
    for key in ("documents_ref", "extraction_ref"):
        if not isinstance(event.get(key), str):
            raise LivingBudgetInputError(f"matter-opened event is missing {key}")
    record = auto_draft_from_matter_opened(
        event=event,
        documents=load_json(event_file.parent / event["documents_ref"]),
        extraction=load_json(event_file.parent / event["extraction_ref"]),
        template=load_json(template_path),
        catalog=load_json(catalog_path),
    )
    run_dir = Path(out_dir)
    write_json(run_dir / AUTO_DRAFT_RECORD_FILENAME, record)
    (run_dir / AUTO_DRAFT_NOTES_FILENAME).write_text(
        _markdown(record), encoding="utf-8", newline="\n"
    )
    return record, run_dir

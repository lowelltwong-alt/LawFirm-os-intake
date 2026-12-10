"""Structural checks for the candidate L&E case type catalog."""

import json

import yaml


CATALOG_REF = "config/labor-employment-case-type-catalog.v0.yaml"
TAXONOMY_REF = "config/budget-driver-taxonomy.v1.json"
EPLI_LINE = "epli_employment_defense"


def _load(repo_root):
    catalog = yaml.safe_load((repo_root / CATALOG_REF).read_text(encoding="utf-8"))
    taxonomy = json.loads((repo_root / TAXONOMY_REF).read_text(encoding="utf-8"))
    return catalog, taxonomy["lines"][EPLI_LINE]


def _driver_levels(line, driver_id):
    for driver in line["drivers"]:
        if driver["driver_id"] == driver_id:
            return {level["level"] for level in driver["levels"]}
    return None


def test_catalog_is_candidate_only(repo_root):
    catalog, _ = _load(repo_root)
    assert catalog["status"] == "candidate"
    assert catalog["candidate_only"] is True
    assert catalog["canonical"] is False
    assert catalog["calibrated"] is False
    assert catalog["contains_real_firm_data"] is False
    assert catalog["legal_advice"] is False


def test_ids_are_unique_per_section(repo_root):
    catalog, _ = _load(repo_root)
    for section, key in [
        ("claim_types", "type_id"),
        ("procedural_vehicles", "vehicle_id"),
        ("jurisdiction_overlays", "overlay_id"),
        ("modifiers", "modifier_id"),
        ("decision_tree", "step_id"),
    ]:
        ids = [item[key] for item in catalog[section]]
        assert len(ids) == len(set(ids)), section
    assert len(catalog["forum_postures"]) == len(set(catalog["forum_postures"]))


def test_claim_types_map_to_existing_epli_levels_or_explicit_gap(repo_root):
    catalog, line = _load(repo_root)
    allowed = _driver_levels(line, "claim_type")
    assert allowed
    for claim in catalog["claim_types"]:
        assert claim["signals"], claim["type_id"]
        assert claim["epli_claim_type"] is None or claim["epli_claim_type"] in allowed, claim["type_id"]


def test_existing_drivers_exist_and_proposed_drivers_do_not_collide(repo_root):
    catalog, line = _load(repo_root)
    existing = {driver["driver_id"] for driver in line["drivers"]}
    for modifier in catalog["modifiers"]:
        if "existing_driver" in modifier:
            assert modifier["existing_driver"] in existing, modifier["modifier_id"]
            assert not modifier.get("proposed_driver")
        else:
            assert modifier.get("proposed_driver") is True, modifier["modifier_id"]
            assert modifier["modifier_id"] not in existing


def test_vehicle_overlay_references_resolve(repo_root):
    catalog, _ = _load(repo_root)
    overlay_ids = {item["overlay_id"] for item in catalog["jurisdiction_overlays"]}
    assert "federal_baseline" in overlay_ids
    for vehicle in catalog["procedural_vehicles"]:
        if "requires_overlay" in vehicle:
            assert vehicle["requires_overlay"] in overlay_ids


def test_decision_tree_covers_every_axis_and_fails_closed(repo_root):
    catalog, _ = _load(repo_root)
    axes = {axis["axis_id"] for axis in catalog["classification_axes"]}
    covered = set()
    for step in catalog["decision_tree"]:
        output = step.get("output_axis")
        covered.update(output if isinstance(output, list) else [output] if output else [])
    assert axes <= covered
    final = catalog["decision_tree"][-1]
    assert final["step_id"] == "G_fail_closed"
    assert final["if_no"] == "hours_only_or_broad_range"

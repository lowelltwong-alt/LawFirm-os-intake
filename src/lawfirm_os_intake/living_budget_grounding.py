"""Deterministic grounding check for a budget-field extraction (synthetic-only candidate).

A reading model returns values with evidence refs. Nothing a model returns is trusted
until code has checked it against the source text:

- the evidence ref must point at a paragraph that exists;
- the quote must be a verbatim part of that paragraph;
- a ``stated`` number must appear in the quote (a ``derived`` one must show its work
  and is flagged for confirmation);
- the value must be a finite number or a well-formed ``min/likely/max`` range.

Anything that fails is downgraded to ``not_stated`` so the pricing engine falls back to
a labeled prior and asks a question instead of pricing an unverified value or crashing
on a malformed one. No model is called here.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from .living_budget_extraction import build_matter_from_extraction

USABLE_STATUSES = {"stated", "derived"}
_NUMBER = re.compile(r"\d[\d,]*\.?\d*")
_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50,
}  # fmt: skip


def _squash(text: str) -> str:
    return " ".join(text.split())


def _paragraph(bundle: dict[str, Any], ref: Any) -> str | None:
    if not isinstance(ref, str) or "#" not in ref:
        return None
    document_id, paragraph_id = ref.split("#", maxsplit=1)
    for document in bundle.get("documents", []):
        if document.get("document_id") == document_id:
            return document.get("paragraphs", {}).get(paragraph_id)
    return None


def _numbers_in(text: str) -> set[float]:
    found = {float(m.replace(",", "").rstrip(".")) for m in _NUMBER.findall(text) if m.strip(",.")}
    found |= {float(v) for word, v in _WORDS.items() if re.search(rf"\b{word}\b", text.lower())}
    return found


def _as_numbers(value: Any) -> list[float] | None:
    """Return the numbers in a value, or None when it is not a number or a full range."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return [float(value)] if math.isfinite(value) else None
    if isinstance(value, dict) and set(value) >= {"min", "likely", "max"}:
        parts = [value["min"], value["likely"], value["max"]]
        if any(
            isinstance(p, bool) or not isinstance(p, int | float) or not math.isfinite(p)
            for p in parts
        ):
            return None
        return [float(p) for p in parts] if parts[0] <= parts[1] <= parts[2] else None
    return None


def _check_ref(bundle: dict[str, Any], entry: dict[str, Any], field: str) -> list[dict[str, str]]:
    paragraph = _paragraph(bundle, entry.get("evidence_ref"))
    if paragraph is None:
        return [{"field": field, "defect": "evidence_ref_does_not_resolve"}]
    quote = entry.get("quote")
    if quote is not None and (
        not isinstance(quote, str) or _squash(quote) not in _squash(paragraph)
    ):
        return [{"field": field, "defect": "quote_not_verbatim"}]
    return []


def validate_extraction_grounding(
    bundle: dict[str, Any], extraction: dict[str, Any], *, require_quote: bool = False
) -> dict[str, Any]:
    """Check an extraction against its documents and return a sanitized copy.

    ``sanitized`` is safe to hand to ``build_matter_from_extraction``: every fact is
    either a verified ``stated`` value or ``not_stated``.
    """
    defects: list[dict[str, str]] = []
    needs_confirmation: list[str] = []
    sanitized = copy.deepcopy(extraction)

    archetype = sanitized.get("archetype") or {}
    if archetype.get("value") is not None:
        found = _check_ref(bundle, archetype, "archetype")
        if require_quote and not archetype.get("quote"):
            found.append({"field": "archetype", "defect": "quote_missing"})
        if found:
            defects += found
            sanitized["archetype"] = {"value": None}

    kept = []
    for modifier in sanitized.get("modifiers") or []:
        field = f"modifier:{modifier.get('modifier_id')}"
        found = _check_ref(bundle, modifier, field)
        if found:
            defects += found
        else:
            kept.append(modifier)
    sanitized["modifiers"] = kept

    for name, fact in list((sanitized.get("facts") or {}).items()):
        if not isinstance(fact, dict):
            defects.append({"field": name, "defect": "malformed_entry"})
            sanitized["facts"][name] = {"status": "not_stated"}
            continue
        status = fact.get("status")
        if status == "not_stated":
            continue
        if status == "conflicting":
            needs_confirmation.append(name)
            sanitized["facts"][name] = {"status": "not_stated", "was": "conflicting"}
            continue
        found = []
        if status not in USABLE_STATUSES:
            found.append({"field": name, "defect": "unknown_status"})
        numbers = _as_numbers(fact.get("value"))
        if numbers is None:
            found.append({"field": name, "defect": "value_not_a_number_or_full_range"})
        found += _check_ref(bundle, fact, name)
        if require_quote and not fact.get("quote"):
            found.append({"field": name, "defect": "quote_missing"})
        if not found and status == "stated":
            paragraph = _paragraph(bundle, fact["evidence_ref"]) or ""
            source = _numbers_in(fact.get("quote") or paragraph)
            if not any(n in source for n in numbers or []):
                found.append({"field": name, "defect": "stated_value_not_in_source_text"})
        if not found and status == "derived":
            if not fact.get("derivation"):
                found.append({"field": name, "defect": "derived_without_derivation"})
            else:
                needs_confirmation.append(name)
        if found:
            defects += found
            sanitized["facts"][name] = {"status": "not_stated", "was": "rejected_ungrounded"}
        else:
            sanitized["facts"][name] = dict(fact)
    return {
        "valid": not defects,
        "defects": defects,
        "needs_confirmation": sorted(needs_confirmation),
        "sanitized": sanitized,
    }


def build_grounded_matter(
    template: dict[str, Any],
    catalog: dict[str, Any],
    extraction: dict[str, Any],
    bundle: dict[str, Any],
    *,
    require_quote: bool = False,
) -> dict[str, Any]:
    """Check an extraction against its source documents, then price what survived.

    The engine only ever sees the sanitized copy, so a value that does not trace to
    the documents is priced as missing instead of as a fact. The grounding result is
    returned under ``grounding`` beside the engine's usual output.
    """
    grounding = validate_extraction_grounding(bundle, extraction, require_quote=require_quote)
    built = build_matter_from_extraction(template, catalog, grounding["sanitized"])
    return {**built, "grounding": {k: v for k, v in grounding.items() if k != "sanitized"}}

"""Controlling-guideline selection: which payer rules govern this matter, and why.

This is the step that runs BEFORE any guideline is applied to a budget. It answers
one question deterministically: of every compiled guideline pack on file, which
ones control this matter, in what order, and which clause supplies each rule.

Design rules (see ``docs/controlling-guideline-selection.md``):

- Selection uses only human-confirmed matter facts and human-approved packs with
  verified effective dates. An unverified fact that could change the answer is a
  hold, never a guess.
- Relationships between packs (``supersedes``, ``supplements``) are declared data.
  Two packs in force with no declared relationship are an overlap hold; the
  resolver never invents a tie-break such as "newest wins".
- Several packs can control at once. They form an ordered stack
  (matter instruction > client outside-counsel guideline > carrier guideline >
  firm default), and each rule is supplied by the highest pack that states it.
- A hold returns no number at all. It is not a zero.

No model call happens here. Synthetic, candidate-only; nothing in this module is
platform canon or submission authority.
"""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ConfigDict, Field, model_validator

from .models import StrictModel as _StrictModel
from .util import digest_json


class StrictModel(_StrictModel):
    """Immutable after construction, so a validated hold cannot be edited into a number."""

    model_config = ConfigDict(extra="forbid", frozen=True)


GuidelineLayer = Literal["matter_instruction", "client_ocg", "carrier_guideline", "firm_default"]
AnchorDateKind = Literal["assignment_date", "date_of_loss", "service_date"]
FactStatus = Literal["human_confirmed", "observed_unverified", "unknown"]

# Highest precedence first. Recorded on every resolved rule.
LAYER_PRECEDENCE: tuple[str, ...] = (
    "matter_instruction",
    "client_ocg",
    "carrier_guideline",
    "firm_default",
)
FIRM_PAYER_ID = "firm"

HOLD = "hold_for_human_review"
HOUR_CAP_RULE_TYPE = "task_role_hour_cap"
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HOUR_CAP_KEY = re.compile(r"task_role_hour_cap:[A-Z][0-9]{3}:[a-z][a-z_]*")


def parse_iso_date(value: str | None) -> date | None:
    """Strict YYYY-MM-DD only. Anything else is not a usable date."""

    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _norm_jurisdiction(value: str | None) -> str | None:
    return value.strip().upper() if isinstance(value, str) and value.strip() else None


class ClauseRef(StrictModel):
    """Where a rule lives in its source guideline document."""

    section: str
    paragraph: str | None = None
    quote: str


class GuidelinePackRule(StrictModel):
    rule_id: str
    rule_key: str
    rule_type: str
    value: float
    unit: str
    clause: ClauseRef

    @model_validator(mode="after")
    def _rule_is_well_formed(self) -> GuidelinePackRule:
        if not math.isfinite(self.value) or self.value < 0:
            raise ValueError(f"rule {self.rule_id} value must be a finite number >= 0")
        if not self.rule_key.startswith(self.rule_type + ":"):
            raise ValueError(f"rule {self.rule_id} rule_key must start with its rule_type")
        if self.rule_type == HOUR_CAP_RULE_TYPE:
            if self.unit != "hours":
                raise ValueError(f"rule {self.rule_id} is an hour cap and must use unit 'hours'")
            if not _HOUR_CAP_KEY.fullmatch(self.rule_key):
                raise ValueError(
                    f"rule {self.rule_id} rule_key must look like task_role_hour_cap:L330:role_name"
                )
        return self


class GuidelinePackEnvelope(StrictModel):
    """One compiled, versioned guideline rule set and the facts that scope it."""

    pack_id: str
    layer: GuidelineLayer
    payer_id: str
    payer_name: str | None = None
    # None means "applies to every program of this payer".
    program: str | None = None
    line_of_business: str | None = None
    # Empty means "every jurisdiction".
    jurisdictions: list[str] = Field(default_factory=list)
    revision: str
    effective_from: str | None = None
    effective_to: str | None = None
    effective_date_status: Literal["verified", "unverified"] = "unverified"
    # Which matter date decides whether this revision is in force.
    anchor_date_kind: AnchorDateKind = "assignment_date"
    # pending_review: uploaded but not yet checked. It can never control, and while it is
    # in scope for a matter it blocks selection. rejected: reviewed and set aside; ignored.
    approval_status: Literal["human_approved", "pending_review", "rejected"] = "pending_review"
    supersedes: list[str] = Field(default_factory=list)
    supplements: str | None = None
    source_document_ref: str
    rules: list[GuidelinePackRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def _envelope_is_coherent(self) -> GuidelinePackEnvelope:
        for label, value in (
            ("effective_from", self.effective_from),
            ("effective_to", self.effective_to),
        ):
            if value is not None and parse_iso_date(value) is None:
                raise ValueError(f"pack {self.pack_id} {label} must be a YYYY-MM-DD date")
        if self.effective_from and self.effective_to and self.effective_to < self.effective_from:
            raise ValueError(f"pack {self.pack_id} effective_to precedes effective_from")
        if self.effective_date_status == "verified" and not self.effective_from:
            raise ValueError(
                f"pack {self.pack_id} has a verified effective date but no effective_from"
            )
        if self.supplements == self.pack_id or self.pack_id in self.supersedes:
            raise ValueError(f"pack {self.pack_id} cannot supplement or supersede itself")
        keys = [rule.rule_key for rule in self.rules]
        if len(keys) != len(set(keys)):
            raise ValueError(f"pack {self.pack_id} states the same rule_key twice")
        return self

    def content_hash(self) -> str:
        return digest_json(self.model_dump(mode="json"))


class GuidelinePackRegistry(StrictModel):
    registry_id: str
    version: str
    status: Literal["candidate"] = "candidate"
    data_scope: Literal["synthetic_only"] = "synthetic_only"
    contains_real_carrier_guidelines: Literal[False] = False
    packs: list[GuidelinePackEnvelope]

    @model_validator(mode="after")
    def _pack_ids_resolve(self) -> GuidelinePackRegistry:
        ids = [pack.pack_id for pack in self.packs]
        if len(ids) != len(set(ids)):
            raise ValueError("guideline pack registry has duplicate pack_id values")
        known = {pack.pack_id: pack for pack in self.packs}
        for pack in self.packs:
            for ref in [*pack.supersedes, *([pack.supplements] if pack.supplements else [])]:
                if ref not in known:
                    raise ValueError(f"pack {pack.pack_id} references unknown pack {ref}")
                other = known[ref]
                if (other.layer, other.payer_id) != (pack.layer, pack.payer_id):
                    raise ValueError(
                        f"pack {pack.pack_id} may only supersede or supplement a pack of the "
                        f"same layer and payer, not {ref}"
                    )
        return self


class MatterFact(StrictModel):
    value: str | None = None
    status: FactStatus = "unknown"

    @property
    def confirmed(self) -> bool:
        return self.status == "human_confirmed" and bool(self.value)


class MatterGuidelineContext(StrictModel):
    """The matter facts that scope guideline selection, each with its review status."""

    matter_id: str
    carrier: MatterFact = Field(default_factory=MatterFact)
    client: MatterFact = Field(default_factory=MatterFact)
    program: MatterFact = Field(default_factory=MatterFact)
    jurisdiction: MatterFact = Field(default_factory=MatterFact)
    line_of_business: MatterFact = Field(default_factory=MatterFact)
    dates: dict[AnchorDateKind, MatterFact] = Field(default_factory=dict)
    data_scope: Literal["synthetic_only"] = "synthetic_only"


class ControllingPackRef(StrictModel):
    precedence_rank: int = Field(ge=0)
    pack_id: str
    layer: GuidelineLayer
    role_in_layer: Literal["base", "supplement"]
    payer_id: str
    program: str | None = None
    revision: str
    effective_from: str | None = None
    effective_to: str | None = None
    anchor_date_kind: AnchorDateKind
    anchor_date: str
    content_hash: str
    source_document_ref: str


class ExcludedPack(StrictModel):
    pack_id: str
    layer: GuidelineLayer
    revision: str
    reason: str


class OverriddenRule(StrictModel):
    pack_id: str
    layer: GuidelineLayer
    revision: str
    value: float
    clause: ClauseRef


class ResolvedRule(StrictModel):
    rule_key: str
    rule_type: str
    value: float
    unit: str
    pack_id: str
    layer: GuidelineLayer
    revision: str
    clause: ClauseRef
    overridden: list[OverriddenRule] = Field(default_factory=list)


class GuidelineReviewItem(StrictModel):
    code: str
    blocking: bool
    layer: GuidelineLayer | None = None
    detail: str
    question_for_reviewer: str
    candidate_pack_ids: list[str] = Field(default_factory=list)
    rule_key: str | None = None


class ControllingGuidelineDecision(StrictModel):
    """Typed, fail-closed result of controlling-guideline selection for one matter."""

    schema_version: str = "0.1"
    matter_id: str
    status: Literal["selected", "hold_for_human_review"]
    controlling_stack: list[ControllingPackRef] = Field(default_factory=list)
    resolved_rules: list[ResolvedRule] = Field(default_factory=list)
    excluded_packs: list[ExcludedPack] = Field(default_factory=list)
    review_items: list[GuidelineReviewItem] = Field(default_factory=list)
    registry_id: str
    registry_content_hash: str
    data_scope: Literal["synthetic_only"] = "synthetic_only"
    candidate_only: Literal[True] = True
    non_authoritative: Literal[True] = True
    not_authorized_for_client_submission: Literal[True] = True

    @model_validator(mode="after")
    def _decision_is_consistent(self) -> ControllingGuidelineDecision:
        blocking = [item for item in self.review_items if item.blocking]
        if self.status == "selected":
            if blocking:
                raise ValueError("a selected decision must not carry blocking review items")
            if not self.controlling_stack:
                raise ValueError("a selected decision requires at least one controlling pack")
        else:
            if not blocking:
                raise ValueError("a hold requires at least one blocking review item")
            if self.controlling_stack or self.resolved_rules:
                raise ValueError("a hold must not carry a controlling stack or resolved rules")
        ranks = [ref.precedence_rank for ref in self.controlling_stack]
        if ranks != list(range(len(ranks))):
            raise ValueError("controlling stack precedence ranks must be 0..n-1 in order")
        stack_ids = {ref.pack_id for ref in self.controlling_stack}
        for rule in self.resolved_rules:
            if rule.pack_id not in stack_ids:
                raise ValueError("a resolved rule must come from a pack in the controlling stack")
        bases: dict[str, int] = {}
        for ref in self.controlling_stack:
            if ref.role_in_layer == "base":
                bases[ref.layer] = bases.get(ref.layer, 0) + 1
        if any(count > 1 for count in bases.values()):
            raise ValueError("a layer may have at most one controlling base pack")
        return self


class AllowedHoursAnswer(StrictModel):
    """Answer to: how many of these planned hours does the controlling rule allow?"""

    matter_id: str
    status: Literal["answered", "answered_no_cap_stated", "hold_for_human_review"]
    task_id: str
    role: str
    planned_hours: float = Field(ge=0)
    allowed_hours: float | None = None
    excess_hours: float | None = None
    cap_hours: float | None = None
    pack_id: str | None = None
    revision: str | None = None
    clause: ClauseRef | None = None
    review_items: list[GuidelineReviewItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _hold_carries_no_number(self) -> AllowedHoursAnswer:
        if self.status == HOLD:
            if any(v is not None for v in (self.allowed_hours, self.excess_hours, self.cap_hours)):
                raise ValueError("a hold must not carry hours; a hold is not a zero")
            if not any(item.blocking for item in self.review_items):
                raise ValueError("a hold requires a blocking review item explaining it")
        elif self.allowed_hours is None:
            raise ValueError("an answered question requires allowed_hours")
        if self.status == "answered" and not (self.pack_id and self.revision and self.clause):
            raise ValueError("an answer that applies a cap must cite pack, revision, and clause")
        return self


def load_guideline_pack_registry(path: str | Path) -> GuidelinePackRegistry:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("guideline pack registry must be a mapping")
    return GuidelinePackRegistry.model_validate(payload)


def _in_window(pack: GuidelinePackEnvelope, anchor: date) -> bool:
    start, end = parse_iso_date(pack.effective_from), parse_iso_date(pack.effective_to)
    if start and anchor < start:
        return False
    return not (end and anchor > end)


def _anchor_date(pack: GuidelinePackEnvelope, context: MatterGuidelineContext) -> date | None:
    """The matter date this pack keys on, only if human-confirmed and well-formed."""

    fact = context.dates.get(pack.anchor_date_kind, MatterFact())
    return parse_iso_date(fact.value) if fact.confirmed else None


class _LayerResult:
    def __init__(self) -> None:
        self.stack: list[tuple[GuidelinePackEnvelope, str, str]] = []  # (pack, role, anchor)
        self.excluded: list[ExcludedPack] = []
        self.review: list[GuidelineReviewItem] = []


def _exclude(result: _LayerResult, pack: GuidelinePackEnvelope, reason: str) -> None:
    result.excluded.append(
        ExcludedPack(pack_id=pack.pack_id, layer=pack.layer, revision=pack.revision, reason=reason)
    )


def _resolve_layer(
    layer: str,
    packs: list[GuidelinePackEnvelope],
    context: MatterGuidelineContext,
    *,
    required: bool,
    payer_label: str,
) -> _LayerResult:
    """Pick the controlling pack(s) for one layer, or explain exactly why not."""

    result = _LayerResult()

    def hold(
        code: str, detail: str, question: str, candidates: list[GuidelinePackEnvelope]
    ) -> _LayerResult:
        result.stack = []
        result.review.append(
            GuidelineReviewItem(
                code=code,
                blocking=True,
                layer=layer,  # type: ignore[arg-type]
                detail=detail,
                question_for_reviewer=question,
                candidate_pack_ids=sorted(pack.pack_id for pack in candidates),
            )
        )
        return result

    if not packs:
        if required:
            return hold(
                "no_guideline_on_file",
                f"No guideline pack is on file for {payer_label}.",
                f"Obtain and compile the guideline for {payer_label}, or confirm none exists.",
                [],
            )
        return result

    # 1. Rejected packs were reviewed and set aside. Everything else stays in play:
    #    a pending pack cannot control, but it can block (step 4).
    live = []
    for pack in sorted(packs, key=lambda item: item.pack_id):
        if pack.approval_status == "rejected":
            _exclude(result, pack, "rule_set_rejected")
        else:
            live.append(pack)

    # 2. Scope facts. If any pack is limited by line of business or jurisdiction, the
    #    matter's value must be confirmed before it can include or exclude that pack.
    if any(pack.line_of_business for pack in live) and not context.line_of_business.confirmed:
        return hold(
            "line_of_business_not_confirmed",
            f"{payer_label} has guidelines limited by line of business and this matter's is "
            f"{context.line_of_business.status}.",
            "What is the confirmed line of business for this matter?",
            live,
        )
    if any(pack.jurisdictions for pack in live) and not context.jurisdiction.confirmed:
        return hold(
            "jurisdiction_not_confirmed",
            f"{payer_label} has jurisdiction-specific guidelines and this matter's jurisdiction "
            f"is {context.jurisdiction.status} (stated value: {context.jurisdiction.value!r}).",
            "What is the confirmed jurisdiction for this matter?",
            live,
        )
    matter_jurisdiction = _norm_jurisdiction(context.jurisdiction.value)
    scoped = []
    for pack in live:
        if pack.line_of_business and context.line_of_business.value != pack.line_of_business:
            _exclude(result, pack, "line_of_business_mismatch")
        elif pack.jurisdictions and matter_jurisdiction not in {
            _norm_jurisdiction(item) for item in pack.jurisdictions
        }:
            _exclude(result, pack, "jurisdiction_mismatch")
        else:
            scoped.append(pack)

    # 3. Program. If any pack is program-specific, the matter's program must be confirmed.
    if any(pack.program for pack in scoped):
        if not context.program.confirmed:
            return hold(
                "program_not_confirmed",
                f"{payer_label} has program-specific guidelines and this matter's program is "
                f"{context.program.status} (stated value: {context.program.value!r}).",
                "Which program was this matter assigned under? Confirm from the assignment "
                "letter or the payer.",
                scoped,
            )
        in_program = []
        for pack in scoped:
            if pack.program and pack.program != context.program.value:
                _exclude(result, pack, "program_mismatch")
            else:
                in_program.append(pack)
        scoped = in_program

    # 4. An unapproved pack that may be in force for this matter blocks selection. It could
    #    be a newer revision, a client guideline, or a matter instruction nobody has checked
    #    yet; pricing past it would be a confident number on an unreviewed rule set.
    def date_hold(pack: GuidelinePackEnvelope) -> _LayerResult:
        fact = context.dates.get(pack.anchor_date_kind, MatterFact())
        return hold(
            "matter_anchor_date_not_verified",
            f"Revision selection for {payer_label} depends on the matter's "
            f"{pack.anchor_date_kind}, which is {fact.status} (stated value: {fact.value!r}). "
            "A usable date is human-confirmed and written YYYY-MM-DD.",
            f"What is the verified {pack.anchor_date_kind.replace('_', ' ')} for this matter?",
            scoped,
        )

    approved = []
    blocking_pending = []
    for pack in scoped:
        if pack.approval_status == "human_approved":
            approved.append(pack)
            continue
        anchor = _anchor_date(pack, context)
        if pack.effective_date_status == "verified" and anchor is None:
            return date_hold(pack)
        if pack.effective_date_status == "verified" and anchor and not _in_window(pack, anchor):
            _exclude(result, pack, "rule_set_not_human_approved")
        else:
            blocking_pending.append(pack)
    if blocking_pending:
        return hold(
            "pending_pack_in_scope",
            "A guideline pack that may apply to this matter has not been approved: "
            + ", ".join(f"{pack.pack_id} rev {pack.revision}" for pack in blocking_pending)
            + ".",
            "Approve or reject this compiled rule set before a guideline is selected.",
            blocking_pending,
        )

    # 5. Dates. Both sides must be verified: the pack's effective date and the matter's
    #    anchor date. Either one unverified could flip the answer, so it is a hold.
    unverified_packs = [pack for pack in approved if pack.effective_date_status != "verified"]
    if unverified_packs:
        return hold(
            "pack_effective_date_not_verified",
            "A guideline that may apply has no verified effective date: "
            + ", ".join(f"{pack.pack_id} rev {pack.revision}" for pack in unverified_packs)
            + ".",
            "Confirm the effective date of this guideline revision from the payer.",
            approved,
        )
    in_force: list[tuple[GuidelinePackEnvelope, str]] = []
    for pack in approved:
        anchor = _anchor_date(pack, context)
        if anchor is None:
            return date_hold(pack)
        if _in_window(pack, anchor):
            in_force.append((pack, anchor.isoformat()))
        else:
            _exclude(result, pack, "not_in_force_on_anchor_date")

    # 6. Declared supersession removes older revisions that are still inside their window.
    superseded = {ref for pack, _ in in_force for ref in pack.supersedes}
    remaining = []
    for pack, anchor_text in in_force:
        if pack.pack_id in superseded:
            _exclude(result, pack, "superseded_by_in_force_pack")
        else:
            remaining.append((pack, anchor_text))

    bases = [(p, a) for p, a in remaining if not p.supplements]
    supplements = [(p, a) for p, a in remaining if p.supplements]

    if not remaining:
        if required or approved:
            return hold(
                "no_pack_in_force",
                f"No approved guideline for {payer_label} is in force for this matter's "
                "program, jurisdiction, and dates.",
                "Confirm which guideline revision the payer applied, or that none applies.",
                approved,
            )
        return result
    if len(bases) > 1:
        return hold(
            "blocked_overlap",
            "More than one guideline is in force with no declared supersedes or supplements "
            "relationship: "
            + ", ".join(f"{pack.pack_id} rev {pack.revision}" for pack, _ in bases)
            + ".",
            "Which of these controls, or does one supplement the other? Record the relationship.",
            [pack for pack, _ in bases],
        )
    # 7. A supplement only modifies its declared parent. If the parent is not the
    #    controlling base (expired, unapproved, out of scope, superseded), the supplement
    #    has nothing to modify and must not be promoted to stand alone.
    base_id = bases[0][0].pack_id if bases else None
    orphans = [pack for pack, _ in supplements if pack.supplements != base_id]
    if orphans:
        return hold(
            "supplement_without_controlling_parent",
            "A supplement is in force but the guideline it supplements is not the controlling "
            "pack: "
            + ", ".join(f"{p.pack_id} (supplements {p.supplements})" for p in orphans)
            + ".",
            "Which base guideline does this supplement modify for this matter?",
            orphans,
        )
    base_pack, base_anchor = bases[0]
    for pack, anchor_text in supplements:
        result.stack.append((pack, "supplement", anchor_text))
    result.stack.append((base_pack, "base", base_anchor))
    return result


def resolve_controlling_guidelines(
    registry: GuidelinePackRegistry, context: MatterGuidelineContext
) -> ControllingGuidelineDecision:
    """Select every controlling pack for a matter and resolve each rule to one clause."""

    excluded: list[ExcludedPack] = []
    review: list[GuidelineReviewItem] = []
    stack: list[tuple[GuidelinePackEnvelope, str, str]] = []

    def packs_for(layer: str, payer_id: str | None) -> list[GuidelinePackEnvelope]:
        return [p for p in registry.packs if p.layer == layer and p.payer_id == payer_id]

    def blocked_fact(layer: str, label: str, fact: MatterFact) -> None:
        review.append(
            GuidelineReviewItem(
                code="payer_not_confirmed",
                blocking=True,
                layer=layer,  # type: ignore[arg-type]
                detail=f"The matter's {label} is {fact.status} (stated value: {fact.value!r}).",
                question_for_reviewer=f"Who is the confirmed {label} on this matter?",
            )
        )

    plans: list[tuple[str, list[GuidelinePackEnvelope], bool, str]] = []
    plans.append(
        (
            "matter_instruction",
            packs_for("matter_instruction", context.matter_id),
            False,
            "this matter",
        )
    )
    if context.client.value or context.client.status != "unknown":
        if context.client.confirmed:
            client_packs = packs_for("client_ocg", context.client.value)
            if not client_packs:
                review.append(
                    GuidelineReviewItem(
                        code="no_client_ocg_on_file",
                        blocking=False,
                        layer="client_ocg",
                        detail=f"No outside-counsel guideline is on file for client "
                        f"{context.client.value}.",
                        question_for_reviewer="Confirm this client has no outside-counsel guidelines.",
                    )
                )
            plans.append(("client_ocg", client_packs, False, f"client {context.client.value}"))
        else:
            blocked_fact("client_ocg", "client", context.client)
    if context.carrier.confirmed:
        plans.append(
            (
                "carrier_guideline",
                packs_for("carrier_guideline", context.carrier.value),
                True,
                f"carrier {context.carrier.value}",
            )
        )
    else:
        blocked_fact("carrier_guideline", "carrier", context.carrier)
    plans.append(
        ("firm_default", packs_for("firm_default", FIRM_PAYER_ID), False, "the firm default")
    )

    for layer, packs, required, label in plans:
        layer_result = _resolve_layer(layer, packs, context, required=required, payer_label=label)
        excluded.extend(layer_result.excluded)
        review.extend(layer_result.review)
        stack.extend(layer_result.stack)

    common: dict[str, Any] = {
        "matter_id": context.matter_id,
        "registry_id": registry.registry_id,
        "registry_content_hash": digest_json(registry.model_dump(mode="json")),
        "excluded_packs": excluded,
    }
    if any(item.blocking for item in review):
        return ControllingGuidelineDecision(status=HOLD, review_items=review, **common)

    refs = [
        ControllingPackRef(
            precedence_rank=rank,
            pack_id=pack.pack_id,
            layer=pack.layer,
            role_in_layer=role,  # type: ignore[arg-type]
            payer_id=pack.payer_id,
            program=pack.program,
            revision=pack.revision,
            effective_from=pack.effective_from,
            effective_to=pack.effective_to,
            anchor_date_kind=pack.anchor_date_kind,
            anchor_date=anchor,
            content_hash=pack.content_hash(),
            source_document_ref=pack.source_document_ref,
        )
        for rank, (pack, role, anchor) in enumerate(stack)
    ]

    # Per-rule resolution: the highest pack in the stack that states a rule supplies it.
    # Two supplements of the same base sit at the same rank; if they disagree, the rule
    # is withheld and sent to review rather than settled by file order.
    def tier(pack: GuidelinePackEnvelope, role: str) -> tuple[int, int]:
        return (LAYER_PRECEDENCE.index(pack.layer), 0 if role == "supplement" else 1)

    by_key: dict[str, list[tuple[tuple[int, int], GuidelinePackEnvelope, GuidelinePackRule]]] = {}
    for pack, role, _ in stack:
        for rule in pack.rules:
            by_key.setdefault(rule.rule_key, []).append((tier(pack, role), pack, rule))

    resolved: list[ResolvedRule] = []
    for rule_key in sorted(by_key):
        entries = sorted(by_key[rule_key], key=lambda entry: (entry[0], entry[1].pack_id))
        top_tier = entries[0][0]
        top = [entry for entry in entries if entry[0] == top_tier]
        if len({entry[2].value for entry in top}) > 1:
            review.append(
                GuidelineReviewItem(
                    code="rule_conflict_unresolved",
                    blocking=False,
                    layer=top[0][1].layer,
                    rule_key=rule_key,
                    detail="Equal-precedence packs state different values for this rule; the rule "
                    "is withheld.",
                    question_for_reviewer="Which value controls for this rule?",
                    candidate_pack_ids=sorted(entry[1].pack_id for entry in top),
                )
            )
            continue
        _, pack, rule = top[0]
        lower = [entry for entry in entries if entry[1].pack_id != pack.pack_id]
        resolved.append(
            ResolvedRule(
                rule_key=rule_key,
                rule_type=rule.rule_type,
                value=rule.value,
                unit=rule.unit,
                pack_id=pack.pack_id,
                layer=pack.layer,
                revision=pack.revision,
                clause=rule.clause,
                overridden=[
                    OverriddenRule(
                        pack_id=other_pack.pack_id,
                        layer=other_pack.layer,
                        revision=other_pack.revision,
                        value=other_rule.value,
                        clause=other_rule.clause,
                    )
                    for _, other_pack, other_rule in lower
                ],
            )
        )
        is_cap = rule.rule_type.endswith("_cap")
        stricter = [(p, r) for _, p, r in lower if is_cap and r.value < rule.value]
        if stricter:
            review.append(
                GuidelineReviewItem(
                    code="lower_layer_stricter",
                    blocking=False,
                    layer=pack.layer,
                    rule_key=rule_key,
                    detail=f"{pack.pack_id} controls at {rule.value:g} {rule.unit}, but a "
                    "lower-precedence guideline is stricter: "
                    + ", ".join(f"{p.pack_id} at {r.value:g}" for p, r in stricter)
                    + ".",
                    question_for_reviewer="Confirm the higher-precedence value is what the payer "
                    "will actually reimburse.",
                    candidate_pack_ids=sorted(p.pack_id for p, _ in stricter),
                )
            )

    return ControllingGuidelineDecision(
        status="selected",
        controlling_stack=refs,
        resolved_rules=resolved,
        review_items=review,
        **common,
    )


def task_role_hour_cap_key(task_id: str, role: str) -> str:
    """Canonical rule key. Rejects ids that are not task codes or role names, so a typo
    cannot quietly miss the cap and come back as "no cap stated"."""

    key = f"{HOUR_CAP_RULE_TYPE}:{task_id.strip().upper()}:{role.strip().lower().replace(' ', '_')}"
    if not _HOUR_CAP_KEY.fullmatch(key):
        raise ValueError(f"not a recognisable task code and role: {task_id!r}, {role!r}")
    return key


def answer_allowed_hours(
    decision: ControllingGuidelineDecision, *, task_id: str, role: str, planned_hours: float
) -> AllowedHoursAnswer:
    """Apply the controlling hour cap, if any. Arithmetic only; selection is already done."""

    base = {
        "matter_id": decision.matter_id,
        "task_id": task_id,
        "role": role,
        "planned_hours": planned_hours,
    }
    rule_key = task_role_hour_cap_key(task_id, role)
    if not math.isfinite(planned_hours) or planned_hours < 0:
        raise ValueError("planned_hours must be a finite number >= 0")
    if decision.status == HOLD:
        return AllowedHoursAnswer(status=HOLD, review_items=decision.review_items, **base)
    withheld = [
        item
        for item in decision.review_items
        if item.code == "rule_conflict_unresolved" and item.rule_key == rule_key
    ]
    if withheld:
        blocking = [item.model_copy(update={"blocking": True}) for item in withheld]
        return AllowedHoursAnswer(status=HOLD, review_items=blocking, **base)
    notes = [item for item in decision.review_items if item.rule_key in (None, rule_key)]
    rule = next((item for item in decision.resolved_rules if item.rule_key == rule_key), None)
    if rule is None:
        return AllowedHoursAnswer(
            status="answered_no_cap_stated",
            allowed_hours=planned_hours,
            excess_hours=0.0,
            review_items=notes,
            **base,
        )
    allowed = min(planned_hours, rule.value)
    return AllowedHoursAnswer(
        status="answered",
        allowed_hours=allowed,
        excess_hours=planned_hours - allowed,
        cap_hours=rule.value,
        pack_id=rule.pack_id,
        revision=rule.revision,
        clause=rule.clause,
        review_items=notes,
        **base,
    )

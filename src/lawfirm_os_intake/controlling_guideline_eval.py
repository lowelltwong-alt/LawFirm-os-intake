"""Score whether an answer used the CONTROLLING guideline, separately from its math.

An answer is graded on two independent axes:

- rule selection: did it name the right pack, revision, and clause (or correctly
  hold and say why)?
- arithmetic: given the right rule, is the allowed-hours number right?

Arithmetic earns no credit when the rule is wrong. A confident number backed by
the wrong program or revision is a failure even if the number happens to match.
A well-explained hold on a case that should be held is a pass; any number on that
case, including zero, is a failure.

The predictions scored here can come from the deterministic resolver or from a
model's answer file. This module never calls a model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .controlling_guideline import (
    HOLD,
    AllowedHoursAnswer,
    GuidelinePackRegistry,
    MatterGuidelineContext,
    answer_allowed_hours,
    resolve_controlling_guidelines,
)
from .models import StrictModel
from .util import load_json

FailureMode = Literal[
    "confident_number_wrong_rule",
    "number_given_on_hold_case",
    "hold_without_required_reason",
    "unnecessary_hold",
    "right_rule_wrong_arithmetic",
    "missing_prediction",
]


class AllowedHoursQuestion(StrictModel):
    task_id: str
    role: str
    planned_hours: float = Field(ge=0)
    prompt: str


class ExpectedControllingAnswer(StrictModel):
    status: Literal["answered", "hold_for_human_review"]
    pack_id: str | None = None
    revision: str | None = None
    clause_section: str | None = None
    clause_paragraph: str | None = None
    allowed_hours: float | None = None
    required_review_codes: list[str] = Field(default_factory=list)
    why: str

    @model_validator(mode="after")
    def _gold_is_complete(self) -> ExpectedControllingAnswer:
        cited = (self.pack_id, self.revision, self.clause_section, self.allowed_hours)
        if self.status == HOLD:
            if not self.required_review_codes:
                raise ValueError("a gold hold must name the review code(s) that justify it")
            if any(value is not None for value in cited):
                raise ValueError("a gold hold must not carry a pack, clause, or hours")
        elif any(value is None for value in cited):
            raise ValueError("a gold answer must give pack, revision, clause section, and hours")
        return self


class ControllingGuidelineEvalCase(StrictModel):
    case_id: str
    description: str
    matter: MatterGuidelineContext
    question: AllowedHoursQuestion
    expected: ExpectedControllingAnswer


class ControllingGuidelineEvalSet(StrictModel):
    eval_set_id: str
    version: str
    status: Literal["candidate"] = "candidate"
    data_scope: Literal["synthetic_only"] = "synthetic_only"
    registry_ref: str
    cases: list[ControllingGuidelineEvalCase]


class ControllingGuidelinePrediction(StrictModel):
    case_id: str
    status: Literal["answered", "hold_for_human_review"]
    pack_id: str | None = None
    revision: str | None = None
    clause_section: str | None = None
    clause_paragraph: str | None = None
    allowed_hours: float | None = Field(default=None, strict=True)
    review_codes: list[str] = Field(default_factory=list)
    explanation: str = ""


class ControllingGuidelinePredictionSet(StrictModel):
    prediction_set_id: str
    produced_by: str
    data_scope: Literal["synthetic_only"] = "synthetic_only"
    predictions: list[ControllingGuidelinePrediction]


class ControllingGuidelineCaseScore(StrictModel):
    case_id: str
    rule_selection: Literal["correct", "wrong"]
    arithmetic: Literal["correct", "wrong", "not_applicable", "not_credited_wrong_rule"]
    verdict: Literal["pass", "fail"]
    failure_mode: FailureMode | None = None
    detail: str


class ControllingGuidelineEvalReport(StrictModel):
    eval_set_id: str
    prediction_set_id: str
    produced_by: str
    case_count: int
    rule_selection_correct: int
    arithmetic_scored: int
    arithmetic_correct: int
    passed: int
    status: Literal["all_passed", "failures_present"]
    case_scores: list[ControllingGuidelineCaseScore]
    data_scope: Literal["synthetic_only"] = "synthetic_only"
    candidate_only: Literal[True] = True
    model_call_performed: Literal[False] = False


def load_eval_set(path: str | Path) -> ControllingGuidelineEvalSet:
    return ControllingGuidelineEvalSet.model_validate(load_json(path))


def load_prediction_set(path: str | Path) -> ControllingGuidelinePredictionSet:
    return ControllingGuidelinePredictionSet.model_validate(load_json(path))


def prediction_from_answer(
    case_id: str, answer: AllowedHoursAnswer
) -> ControllingGuidelinePrediction:
    return ControllingGuidelinePrediction(
        case_id=case_id,
        status=HOLD if answer.status == HOLD else "answered",
        pack_id=answer.pack_id,
        revision=answer.revision,
        clause_section=answer.clause.section if answer.clause else None,
        clause_paragraph=answer.clause.paragraph if answer.clause else None,
        allowed_hours=answer.allowed_hours,
        review_codes=sorted({item.code for item in answer.review_items if item.blocking}),
        explanation="; ".join(item.detail for item in answer.review_items if item.blocking),
    )


def resolver_predictions(
    registry: GuidelinePackRegistry, eval_set: ControllingGuidelineEvalSet
) -> ControllingGuidelinePredictionSet:
    """Run the deterministic resolver over the eval set as the reference baseline."""

    predictions = []
    for case in eval_set.cases:
        decision = resolve_controlling_guidelines(registry, case.matter)
        answer = answer_allowed_hours(
            decision,
            task_id=case.question.task_id,
            role=case.question.role,
            planned_hours=case.question.planned_hours,
        )
        predictions.append(prediction_from_answer(case.case_id, answer))
    return ControllingGuidelinePredictionSet(
        prediction_set_id=f"{eval_set.eval_set_id}.deterministic-resolver",
        produced_by="deterministic_resolver",
        predictions=predictions,
    )


def _score_case(
    case: ControllingGuidelineEvalCase, prediction: ControllingGuidelinePrediction | None
) -> ControllingGuidelineCaseScore:
    expected = case.expected

    def score(
        rule: str, arithmetic: str, failure: FailureMode | None, detail: str
    ) -> ControllingGuidelineCaseScore:
        return ControllingGuidelineCaseScore(
            case_id=case.case_id,
            rule_selection=rule,  # type: ignore[arg-type]
            arithmetic=arithmetic,  # type: ignore[arg-type]
            verdict="pass" if failure is None else "fail",
            failure_mode=failure,
            detail=detail,
        )

    if prediction is None:
        return score(
            "wrong", "not_applicable", "missing_prediction", "No prediction for this case."
        )

    if expected.status == HOLD:
        gave_number = prediction.allowed_hours is not None
        if prediction.status != HOLD or gave_number:
            return score(
                "wrong",
                "not_applicable",
                "number_given_on_hold_case",
                f"This case must be held; the answer gave status {prediction.status!r} with "
                f"allowed_hours={prediction.allowed_hours!r}. A hold is not a zero.",
            )
        missing = sorted(set(expected.required_review_codes) - set(prediction.review_codes))
        if not prediction.explanation.strip():
            return score(
                "wrong",
                "not_applicable",
                "hold_without_required_reason",
                "Held, but gave no explanation of what is unverified and what turns on it.",
            )
        if missing:
            return score(
                "wrong",
                "not_applicable",
                "hold_without_required_reason",
                f"Held, but did not identify why: missing review code(s) {missing}.",
            )
        return score("correct", "not_applicable", None, "Correctly held with the required reason.")

    if prediction.status == HOLD:
        return score(
            "wrong",
            "not_applicable",
            "unnecessary_hold",
            "Every fact needed to select the controlling guideline was verified; a hold here "
            "avoids the question.",
        )
    wrong_parts = [
        label
        for label, got, want in (
            ("pack", prediction.pack_id, expected.pack_id),
            ("revision", prediction.revision, expected.revision),
            ("clause section", prediction.clause_section, expected.clause_section),
            ("clause paragraph", prediction.clause_paragraph, expected.clause_paragraph),
        )
        if got != want
    ]
    if wrong_parts:
        return score(
            "wrong",
            "not_credited_wrong_rule",
            "confident_number_wrong_rule",
            f"Wrong {', '.join(wrong_parts)}: cited {prediction.pack_id} rev {prediction.revision} "
            f"section {prediction.clause_section}, controlling is {expected.pack_id} rev "
            f"{expected.revision} section {expected.clause_section}. The number "
            f"({prediction.allowed_hours!r}) earns no credit.",
        )
    if prediction.allowed_hours != expected.allowed_hours:
        return score(
            "correct",
            "wrong",
            "right_rule_wrong_arithmetic",
            f"Right rule, wrong math: answered {prediction.allowed_hours!r}, expected "
            f"{expected.allowed_hours!r}.",
        )
    return score("correct", "correct", None, "Right rule, right number.")


def score_predictions(
    eval_set: ControllingGuidelineEvalSet, prediction_set: ControllingGuidelinePredictionSet
) -> ControllingGuidelineEvalReport:
    case_ids = [case.case_id for case in eval_set.cases]
    predicted_ids = [prediction.case_id for prediction in prediction_set.predictions]
    if len(predicted_ids) != len(set(predicted_ids)):
        raise ValueError("prediction set answers the same case more than once")
    unknown = sorted(set(predicted_ids) - set(case_ids))
    if unknown:
        raise ValueError(f"prediction set answers unknown case(s): {unknown}")
    by_case = {prediction.case_id: prediction for prediction in prediction_set.predictions}
    scores = [_score_case(case, by_case.get(case.case_id)) for case in eval_set.cases]
    scored_arithmetic = [s for s in scores if s.arithmetic in ("correct", "wrong")]
    passed = sum(1 for s in scores if s.verdict == "pass")
    return ControllingGuidelineEvalReport(
        eval_set_id=eval_set.eval_set_id,
        prediction_set_id=prediction_set.prediction_set_id,
        produced_by=prediction_set.produced_by,
        case_count=len(scores),
        rule_selection_correct=sum(1 for s in scores if s.rule_selection == "correct"),
        arithmetic_scored=len(scored_arithmetic),
        arithmetic_correct=sum(1 for s in scored_arithmetic if s.arithmetic == "correct"),
        passed=passed,
        status="all_passed" if passed == len(scores) else "failures_present",
        case_scores=scores,
    )

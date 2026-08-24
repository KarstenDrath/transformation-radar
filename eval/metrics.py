"""Deterministic, model-independent classification metrics."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Literal

SplitName = Literal["development", "holdout"]


class EvalDataError(ValueError):
    """Raised when an evaluation dataset is incomplete or inconsistent."""


@dataclass(frozen=True, slots=True)
class CaseLabel:
    """A stable case ID and its human-provided ground truth."""

    case_id: str
    expected_label: str | None
    accepted: bool | None = None


@dataclass(frozen=True, slots=True)
class Prediction:
    """A prediction produced outside this offline evaluator."""

    case_id: str
    predicted_label: str
    score: float | None = None
    cost_usd: float | None = None


def stable_split(
    case_id: str,
    expected_label: str,
    *,
    seed: str,
    holdout_fraction: float,
) -> SplitName:
    """Assign a case independently and reproducibly within its label stratum.

    The assignment only depends on the seed, expected label and stable case ID. It
    therefore does not change when rows are reordered or unrelated cases are added.
    Applying the same threshold separately to every expected label preserves the
    class distribution in expectation without moving existing cases.
    """

    if not case_id.strip():
        raise EvalDataError("case_id must not be empty")
    if not expected_label.strip():
        raise EvalDataError("expected_label must not be empty")
    if not 0.0 < holdout_fraction < 1.0:
        raise EvalDataError("holdout_fraction must be greater than 0 and less than 1")

    material = f"{seed}\0{expected_label}\0{case_id}".encode()
    bucket = int.from_bytes(hashlib.sha256(material).digest()[:8], "big")
    threshold = int(holdout_fraction * (1 << 64))
    return "holdout" if bucket < threshold else "development"


def _divide(numerator: int | float, denominator: int | float) -> float:
    return numerator / denominator if denominator else 0.0


def _f1(precision: float, recall: float) -> float:
    return 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0


def _wilson_interval(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    if total == 0:
        return None
    proportion = successes / total
    denominator = 1.0 + z**2 / total
    centre = (proportion + z**2 / (2.0 * total)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1.0 - proportion) / total + z**2 / (4.0 * total**2))
        / denominator
    )
    return [max(0.0, centre - margin), min(1.0, centre + margin)]


def _evaluate_split(
    pairs: list[tuple[CaseLabel, Prediction]],
    *,
    positive_label: str,
    k: int,
) -> dict[str, object]:
    labels = sorted(
        {case.expected_label for case, _ in pairs if case.expected_label is not None}
        | {prediction.predicted_label for _, prediction in pairs}
    )
    confusion = {expected: {predicted: 0 for predicted in labels} for expected in labels}
    for case, prediction in pairs:
        assert case.expected_label is not None
        confusion[case.expected_label][prediction.predicted_label] += 1

    by_label: dict[str, dict[str, int | float]] = {}
    for label in labels:
        true_positive = confusion[label][label]
        false_positive = sum(confusion[expected][label] for expected in labels if expected != label)
        false_negative = sum(
            confusion[label][predicted] for predicted in labels if predicted != label
        )
        support = sum(confusion[label].values())
        precision = _divide(true_positive, true_positive + false_positive)
        recall = _divide(true_positive, true_positive + false_negative)
        by_label[label] = {
            "support": support,
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "precision": precision,
            "recall": recall,
            "f1": _f1(precision, recall),
        }

    sample_size = len(pairs)
    correct = sum(case.expected_label == prediction.predicted_label for case, prediction in pairs)
    macro_precision = _divide(
        sum(float(values["precision"]) for values in by_label.values()), len(labels)
    )
    macro_recall = _divide(
        sum(float(values["recall"]) for values in by_label.values()), len(labels)
    )
    macro_f1 = _divide(sum(float(values["f1"]) for values in by_label.values()), len(labels))

    precision_at_k: dict[str, object]
    if pairs and all(prediction.score is not None for _, prediction in pairs):
        ranked = sorted(
            pairs,
            key=lambda pair: (-(pair[1].score or 0.0), pair[0].case_id),
        )
        effective_k = min(k, len(ranked))
        positive_count = sum(
            case.expected_label == positive_label for case, _ in ranked[:effective_k]
        )
        precision_at_k = {
            "available": True,
            "k_requested": k,
            "k_effective": effective_k,
            "positive_count": positive_count,
            "value": _divide(positive_count, effective_k),
            "wilson_95": _wilson_interval(positive_count, effective_k),
            "pilot_value": effective_k < 50,
        }
    else:
        precision_at_k = {
            "available": False,
            "reason": "A score is required for every evaluated prediction.",
            "k_requested": k,
        }

    cost_per_accepted: dict[str, object]
    if pairs and all(
        case.accepted is not None and prediction.cost_usd is not None for case, prediction in pairs
    ):
        total_cost = sum(prediction.cost_usd or 0.0 for _, prediction in pairs)
        accepted_count = sum(bool(case.accepted) for case, _ in pairs)
        cost_per_accepted = {
            "available": accepted_count > 0,
            "currency": "USD",
            "total_cost": total_cost,
            "accepted_count": accepted_count,
            "value": total_cost / accepted_count if accepted_count else None,
            "reason": None if accepted_count else "No accepted candidate in this split.",
        }
    else:
        cost_per_accepted = {
            "available": False,
            "reason": "accepted and cost_usd are required for every evaluated case.",
        }

    return {
        "sample_size": sample_size,
        "pilot_value": sample_size < 50,
        "accuracy": _divide(correct, sample_size),
        "macro": {
            "precision": macro_precision,
            "recall": macro_recall,
            "f1": macro_f1,
        },
        "by_label": by_label,
        "confusion_matrix": {
            "labels": labels,
            "rows_are_expected": True,
            "matrix": [[confusion[row][column] for column in labels] for row in labels],
        },
        "precision_at_k": precision_at_k,
        "cost_per_accepted_candidate": cost_per_accepted,
    }


def evaluate_dataset(
    cases: list[CaseLabel],
    predictions: list[Prediction],
    *,
    positive_label: str = "ANBAHNUNG",
    k: int = 10,
    seed: str = "transformation-scanner-v1",
    holdout_fraction: float = 0.2,
) -> dict[str, object]:
    """Evaluate predictions for all labelled cases and deterministic splits."""

    if k < 1:
        raise EvalDataError("k must be at least 1")
    if not cases:
        raise EvalDataError("at least one case is required")

    cases_by_id: dict[str, CaseLabel] = {}
    for case in cases:
        if not case.case_id.strip():
            raise EvalDataError("case_id must not be empty")
        if case.case_id in cases_by_id:
            raise EvalDataError(f"duplicate case_id in cases: {case.case_id}")
        cases_by_id[case.case_id] = case

    predictions_by_id: dict[str, Prediction] = {}
    for prediction in predictions:
        if not prediction.case_id.strip():
            raise EvalDataError("case_id must not be empty")
        if not prediction.predicted_label.strip():
            raise EvalDataError(f"predicted_label must not be empty: {prediction.case_id}")
        if prediction.score is not None and not math.isfinite(prediction.score):
            raise EvalDataError(f"score must be finite: {prediction.case_id}")
        if prediction.cost_usd is not None and not math.isfinite(prediction.cost_usd):
            raise EvalDataError(f"cost_usd must be finite: {prediction.case_id}")
        if prediction.cost_usd is not None and prediction.cost_usd < 0:
            raise EvalDataError(f"cost_usd must not be negative: {prediction.case_id}")
        if prediction.case_id in predictions_by_id:
            raise EvalDataError(f"duplicate case_id in predictions: {prediction.case_id}")
        if prediction.case_id not in cases_by_id:
            raise EvalDataError(f"prediction references unknown case_id: {prediction.case_id}")
        predictions_by_id[prediction.case_id] = prediction

    labelled_cases = [case for case in cases if case.expected_label]
    missing = sorted(
        case.case_id for case in labelled_cases if case.case_id not in predictions_by_id
    )
    if missing:
        raise EvalDataError("missing predictions for labelled cases: " + ", ".join(missing))

    assignments: dict[str, SplitName] = {
        case.case_id: stable_split(
            case.case_id,
            str(case.expected_label),
            seed=seed,
            holdout_fraction=holdout_fraction,
        )
        for case in labelled_cases
    }
    pairs = [(case, predictions_by_id[case.case_id]) for case in labelled_cases]
    development = [pair for pair in pairs if assignments[pair[0].case_id] == "development"]
    holdout = [pair for pair in pairs if assignments[pair[0].case_id] == "holdout"]

    return {
        "schema_version": 1,
        "configuration": {
            "positive_label": positive_label,
            "k": k,
            "seed": seed,
            "holdout_fraction": holdout_fraction,
        },
        "review": {
            "case_count": len(cases),
            "labelled_count": len(labelled_cases),
            "unlabelled_count": len(cases) - len(labelled_cases),
            "progress": _divide(len(labelled_cases), len(cases)),
        },
        "split_assignments": dict(sorted(assignments.items())),
        "metrics": {
            "all": _evaluate_split(pairs, positive_label=positive_label, k=k),
            "development": _evaluate_split(development, positive_label=positive_label, k=k),
            "holdout": _evaluate_split(holdout, positive_label=positive_label, k=k),
        },
    }

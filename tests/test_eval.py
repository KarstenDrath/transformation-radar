from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

metrics = import_module("eval.metrics")
run_eval = import_module("eval.run_eval")
CaseLabel = metrics.CaseLabel
EvalDataError = metrics.EvalDataError
Prediction = metrics.Prediction
evaluate_dataset = metrics.evaluate_dataset
stable_split = metrics.stable_split
load_cases = run_eval.load_cases
load_predictions = run_eval.load_predictions
main = run_eval.main


def _synthetic_data() -> tuple[list[CaseLabel], list[Prediction]]:
    cases = [
        CaseLabel("synthetic-001", "ANBAHNUNG", True),
        CaseLabel("synthetic-002", "ANBAHNUNG", False),
        CaseLabel("synthetic-003", "KEIN_ZIELSIGNAL", False),
        CaseLabel("synthetic-004", "KEIN_ZIELSIGNAL", False),
    ]
    predictions = [
        Prediction("synthetic-001", "ANBAHNUNG", 0.9, 0.10),
        Prediction("synthetic-002", "KEIN_ZIELSIGNAL", 0.8, 0.10),
        Prediction("synthetic-003", "ANBAHNUNG", 0.7, 0.10),
        Prediction("synthetic-004", "KEIN_ZIELSIGNAL", 0.6, 0.10),
    ]
    return cases, predictions


def test_expected_metrics_confusion_precision_at_k_and_cost() -> None:
    cases, predictions = _synthetic_data()

    result = evaluate_dataset(cases, predictions, k=2, holdout_fraction=0.25)
    metrics = result["metrics"]["all"]

    assert metrics["sample_size"] == 4
    assert metrics["accuracy"] == 0.5
    assert metrics["macro"] == {"precision": 0.5, "recall": 0.5, "f1": 0.5}
    assert metrics["by_label"]["ANBAHNUNG"]["precision"] == 0.5
    assert metrics["by_label"]["ANBAHNUNG"]["recall"] == 0.5
    assert metrics["by_label"]["ANBAHNUNG"]["f1"] == 0.5
    assert metrics["confusion_matrix"] == {
        "labels": ["ANBAHNUNG", "KEIN_ZIELSIGNAL"],
        "rows_are_expected": True,
        "matrix": [[1, 1], [1, 1]],
    }
    assert metrics["precision_at_k"]["value"] == 1.0
    assert metrics["precision_at_k"]["positive_count"] == 2
    assert metrics["precision_at_k"]["pilot_value"] is True
    assert metrics["cost_per_accepted_candidate"] == {
        "available": True,
        "currency": "USD",
        "total_cost": 0.4,
        "accepted_count": 1,
        "value": 0.4,
        "reason": None,
    }


def test_split_is_stable_by_case_id_and_independent_of_input_order() -> None:
    cases, predictions = _synthetic_data()
    first = evaluate_dataset(
        cases,
        predictions,
        seed="fixed-seed",
        holdout_fraction=0.4,
    )
    second = evaluate_dataset(
        list(reversed(cases)),
        list(reversed(predictions)),
        seed="fixed-seed",
        holdout_fraction=0.4,
    )

    assert first["split_assignments"] == second["split_assignments"]
    assert stable_split(
        "synthetic-001",
        "ANBAHNUNG",
        seed="fixed-seed",
        holdout_fraction=0.4,
    ) == stable_split(
        "synthetic-001",
        "ANBAHNUNG",
        seed="fixed-seed",
        holdout_fraction=0.4,
    )


def test_review_progress_excludes_unlabelled_case_from_metrics() -> None:
    cases, predictions = _synthetic_data()
    cases.append(CaseLabel("synthetic-pending", None, None))

    result = evaluate_dataset(cases, predictions)

    assert result["review"] == {
        "case_count": 5,
        "labelled_count": 4,
        "unlabelled_count": 1,
        "progress": 0.8,
    }
    assert result["metrics"]["all"]["sample_size"] == 4


def test_missing_prediction_is_a_hard_error() -> None:
    cases, predictions = _synthetic_data()

    with pytest.raises(EvalDataError, match="synthetic-004"):
        evaluate_dataset(cases, predictions[:-1])


def test_csv_and_jsonl_import_and_deterministic_cli_output(tmp_path: Path) -> None:
    cases_path = tmp_path / "cases.csv"
    predictions_path = tmp_path / "predictions.jsonl"
    first_output = tmp_path / "first.json"
    second_output = tmp_path / "second.json"
    cases_path.write_text(
        "case_id,expected_label,accepted\n"
        "synthetic-001,ANBAHNUNG,true\n"
        "synthetic-002,KEIN_ZIELSIGNAL,false\n",
        encoding="utf-8",
    )
    predictions_path.write_text(
        '{"case_id":"synthetic-001","predicted_label":"ANBAHNUNG",'
        '"score":0.9,"cost_usd":0.1}\n'
        '{"case_id":"synthetic-002","predicted_label":"KEIN_ZIELSIGNAL",'
        '"score":0.2,"cost_usd":0.1}\n',
        encoding="utf-8",
    )

    assert len(load_cases(cases_path)) == 2
    assert len(load_predictions(predictions_path)) == 2
    common_args = [
        "--cases",
        str(cases_path),
        "--predictions",
        str(predictions_path),
        "--seed",
        "fixed-seed",
        "--run-name",
        "synthetic-run",
    ]
    assert main([*common_args, "--output", str(first_output)]) == 0
    assert main([*common_args, "--output", str(second_output)]) == 0

    assert first_output.read_bytes() == second_output.read_bytes()
    output = json.loads(first_output.read_text(encoding="utf-8"))
    assert output["run_metadata"] == {"run_name": "synthetic-run"}
    assert output["metrics"]["all"]["accuracy"] == 1.0


def test_partial_optional_cost_data_is_not_reported_as_complete() -> None:
    cases, predictions = _synthetic_data()
    predictions[0] = Prediction("synthetic-001", "ANBAHNUNG", 0.9, None)

    result = evaluate_dataset(cases, predictions)

    assert result["metrics"]["all"]["cost_per_accepted_candidate"] == {
        "available": False,
        "reason": "accepted and cost_usd are required for every evaluated case.",
    }


def test_non_finite_scores_and_costs_are_rejected() -> None:
    cases, predictions = _synthetic_data()
    predictions[0] = Prediction("synthetic-001", "ANBAHNUNG", float("nan"), 0.1)
    with pytest.raises(EvalDataError, match="score must be finite"):
        evaluate_dataset(cases, predictions)

    predictions[0] = Prediction("synthetic-001", "ANBAHNUNG", 0.9, float("inf"))
    with pytest.raises(EvalDataError, match="cost_usd must be finite"):
        evaluate_dataset(cases, predictions)

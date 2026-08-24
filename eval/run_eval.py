#!/usr/bin/env python3
"""Load labelled cases and offline predictions, then emit deterministic metrics."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.metrics import CaseLabel, EvalDataError, Prediction, evaluate_dataset  # noqa: E402


def _load_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise EvalDataError(f"Datei nicht gefunden: {path}")
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return [dict(row) for row in csv.DictReader(handle)]
    if path.suffix.lower() == ".jsonl":
        rows: list[dict[str, Any]] = []
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise EvalDataError(
                        f"Ungültiges JSON in {path}, Zeile {line_number}: {exc.msg}"
                    ) from exc
                if not isinstance(row, dict):
                    raise EvalDataError(f"Objekt erwartet in {path}, Zeile {line_number}")
                rows.append(row)
        return rows
    raise EvalDataError("Nur .csv und .jsonl werden unterstützt.")


def _required_text(row: dict[str, Any], field: str, source: str) -> str:
    value = row.get(field)
    if value is None or not str(value).strip():
        raise EvalDataError(f"Pflichtfeld {field!r} fehlt in {source}.")
    return str(value).strip()


def _optional_text(row: dict[str, Any], field: str) -> str | None:
    value = row.get(field)
    return str(value).strip() if value is not None and str(value).strip() else None


def _optional_float(row: dict[str, Any], field: str, source: str) -> float | None:
    value = row.get(field)
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise EvalDataError(f"{field!r} ist keine Zahl in {source}.") from exc


def _optional_bool(row: dict[str, Any], field: str, source: str) -> bool | None:
    value = row.get(field)
    if value is None or str(value).strip() == "":
        return None
    normalised = str(value).strip().lower()
    if normalised in {"1", "true", "yes", "ja"}:
        return True
    if normalised in {"0", "false", "no", "nein"}:
        return False
    raise EvalDataError(f"{field!r} muss true/false sein in {source}.")


def load_cases(path: Path) -> list[CaseLabel]:
    cases: list[CaseLabel] = []
    for index, row in enumerate(_load_rows(path), start=1):
        source = f"{path}, Datensatz {index}"
        cases.append(
            CaseLabel(
                case_id=_required_text(row, "case_id", source),
                expected_label=_optional_text(row, "expected_label"),
                accepted=_optional_bool(row, "accepted", source),
            )
        )
    return cases


def load_predictions(path: Path) -> list[Prediction]:
    predictions: list[Prediction] = []
    for index, row in enumerate(_load_rows(path), start=1):
        source = f"{path}, Datensatz {index}"
        predictions.append(
            Prediction(
                case_id=_required_text(row, "case_id", source),
                predicted_label=_required_text(row, "predicted_label", source),
                score=_optional_float(row, "score", source),
                cost_usd=_optional_float(row, "cost_usd", source),
            )
        )
    return predictions


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Misst vorhandene Vorhersagen offline gegen menschliche Labels."
    )
    parser.add_argument("--cases", type=Path, required=True, help="Labels als CSV oder JSONL")
    parser.add_argument(
        "--predictions", type=Path, required=True, help="Vorhersagen als CSV oder JSONL"
    )
    parser.add_argument("--output", type=Path, help="JSON-Datei; sonst Ausgabe auf stdout")
    parser.add_argument("--positive-label", default="ANBAHNUNG")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--seed", default="transformation-scanner-v1")
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--run-name", help="Optionale externe Laufkennung")
    parser.add_argument("--prompt-version", help="Optionale Prompt-Prüfsumme")
    parser.add_argument("--model-id", help="Optionale Modellkennung")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = evaluate_dataset(
            load_cases(args.cases),
            load_predictions(args.predictions),
            positive_label=args.positive_label,
            k=args.k,
            seed=args.seed,
            holdout_fraction=args.holdout_fraction,
        )
    except EvalDataError as exc:
        parser.error(str(exc))

    metadata = {
        key: value
        for key, value in {
            "run_name": args.run_name,
            "prompt_version": args.prompt_version,
            "model_id": args.model_id,
        }.items()
        if value is not None
    }
    if metadata:
        result["run_metadata"] = metadata

    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

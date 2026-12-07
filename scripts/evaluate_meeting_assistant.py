#!/usr/bin/env python3
"""Offline scorer for Meeting Intelligence golden-meeting predictions."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

TEXT_FIELDS = ("decisions", "open_questions", "unanswered_questions", "contradictions")
MATCH_THRESHOLD = 0.5


def normalize(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold(), flags=re.UNICODE))


def item_text(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("text", "question", "statement"):
            if item.get(key):
                return str(item[key])
    return ""


def token_f1(expected: str, predicted: str) -> float:
    left, right = normalize(expected).split(), normalize(predicted).split()
    if not left or not right:
        return 1.0 if left == right else 0.0
    remaining = list(right)
    overlap = 0
    for token in left:
        if token in remaining:
            remaining.remove(token)
            overlap += 1
    precision, recall = overlap / len(right), overlap / len(left)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def score_items(expected: list[Any], predicted: list[Any]) -> dict[str, Any]:
    pairs = sorted(
        [
            (token_f1(item_text(gold), item_text(actual)), gi, ai)
            for gi, gold in enumerate(expected)
            for ai, actual in enumerate(predicted)
        ],
        reverse=True,
    )
    used_gold: set[int] = set()
    used_actual: set[int] = set()
    matched: list[tuple[int, int]] = []
    for score, gi, ai in pairs:
        if score < MATCH_THRESHOLD:
            break
        if gi not in used_gold and ai not in used_actual:
            used_gold.add(gi)
            used_actual.add(ai)
            matched.append((gi, ai))
    tp = len(matched)
    precision = tp / len(predicted) if predicted else (1.0 if not expected else 0.0)
    recall = tp / len(expected) if expected else (1.0 if not predicted else 0.0)
    exact = sum(
        normalize(item_text(expected[gi])) == normalize(item_text(predicted[ai]))
        for gi, ai in matched
    )
    return {
        "expected": len(expected),
        "predicted": len(predicted),
        "matched": tp,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(2 * precision * recall / (precision + recall), 4)
        if precision + recall
        else 0.0,
        "exact_match_count": exact,
    }


def aggregate_scores(items: list[dict[str, Any]]) -> dict[str, Any]:
    expected = sum(x["expected"] for x in items)
    predicted = sum(x["predicted"] for x in items)
    matched = sum(x["matched"] for x in items)
    precision = matched / predicted if predicted else (1.0 if expected == 0 else 0.0)
    recall = matched / expected if expected else (1.0 if predicted == 0 else 0.0)
    return {
        "expected": expected,
        "predicted": predicted,
        "matched": matched,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(2 * precision * recall / (precision + recall), 4)
        if precision + recall
        else 0.0,
        "exact_match_count": sum(x["exact_match_count"] for x in items),
    }


def citation_metrics(meeting: dict[str, Any], citations: list[Any]) -> dict[str, Any]:
    sources = {
        str(segment.get("id")): normalize(str(segment.get("text") or ""))
        for segment in meeting.get("segments", [])
    }
    valid = 0
    for citation in citations:
        if not isinstance(citation, dict):
            continue
        source = sources.get(str(citation.get("segment_id") or ""), "")
        quote = normalize(str(citation.get("quote") or ""))
        if source and quote and f" {quote} " in f" {source} ":
            valid += 1
    return {
        "valid": valid,
        "total": len(citations),
        "precision": round(valid / len(citations), 4) if citations else None,
    }


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, int((len(ordered) - 1) * fraction + 0.9999))
    return round(ordered[index], 2)


def evaluate(dataset: dict[str, Any], predictions: dict[str, Any]) -> dict[str, Any]:
    category_scores: dict[str, list[dict[str, Any]]] = {}
    missing: list[str] = []
    latencies: list[float] = []
    citation_valid = citation_total = abstain_expected = abstain_correct = 0
    prediction_meetings = predictions.get("meetings", {})
    for gold in dataset.get("meetings", []):
        meeting_id = str(gold["id"])
        actual = prediction_meetings.get(meeting_id)
        if not isinstance(actual, dict):
            missing.append(meeting_id)
            actual = {}
        expected = gold.get("expected", {})
        for field in (*TEXT_FIELDS, "actions"):
            if field in expected:
                category_scores.setdefault(field, []).append(
                    score_items(expected.get(field) or [], actual.get(field) or [])
                )
        if "abstain" in expected:
            abstain_expected += 1
            abstain_correct += int(bool(actual.get("abstained")) == bool(expected["abstain"]))
        citations = citation_metrics(gold, actual.get("citations") or [])
        citation_valid += citations["valid"]
        citation_total += citations["total"]
        if isinstance(actual.get("latency_ms"), (int, float)):
            latencies.append(float(actual["latency_ms"]))
    citation_precision = (
        round(citation_valid / citation_total, 4) if citation_total else None
    )
    return {
        "dataset": dataset.get("dataset"),
        "version": dataset.get("version"),
        "offline": True,
        "matching_threshold": MATCH_THRESHOLD,
        "categories": {name: aggregate_scores(rows) for name, rows in category_scores.items()},
        "citation_provenance": {
            "valid": citation_valid,
            "total": citation_total,
            "precision": round(citation_precision, 4),
        },
        "abstention": {
            "expected": abstain_expected,
            "correct": abstain_correct,
            "accuracy": round(abstain_correct / abstain_expected, 4) if abstain_expected else None,
        },
        "latency_ms": {
            "count": len(latencies),
            "p50": percentile(latencies, 0.50),
            "p95": percentile(latencies, 0.95),
        },
        "missing_prediction_meetings": missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--predictions", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--min-category-f1", type=float, default=0.0)
    parser.add_argument("--min-citation-precision", type=float, default=0.0)
    parser.add_argument(
        "--require-all-predictions",
        action="store_true",
        help="Fail when any dataset meeting has no prediction.",
    )
    args = parser.parse_args()
    report = evaluate(
        json.loads(args.dataset.read_text(encoding="utf-8")),
        json.loads(args.predictions.read_text(encoding="utf-8")),
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    scores = [
        row["f1"] for row in report["categories"].values() if row["expected"] or row["predicted"]
    ]
    if min(scores, default=1.0) < args.min_category_f1:
        return 1
    citation_precision = report["citation_provenance"]["precision"]
    if args.min_citation_precision > 0 and (
        citation_precision is None or citation_precision < args.min_citation_precision
    ):
        return 1
    if args.require_all_predictions and report["missing_prediction_meetings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

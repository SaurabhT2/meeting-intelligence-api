from scripts.evaluate_meeting_assistant import citation_metrics, evaluate, score_items, token_f1


def test_token_f1_ignores_case_and_punctuation():
    assert token_f1("Release date: Friday!", "release date Friday") == 1.0


def test_score_items_counts_false_positives_and_false_negatives():
    result = score_items(
        ["Will iOS ship in wave one?", "Who owns the rollout?"],
        ["Will iOS ship in wave one?", "What is the weather?"],
    )
    assert result["matched"] == 1
    assert result["precision"] == 0.5
    assert result["recall"] == 0.5
    assert result["f1"] == 0.5


def test_citation_provenance_requires_quote_from_the_cited_segment():
    meeting = {"segments": [{"id": "S1", "text": "Cloud inference remains disabled for beta."}]}
    result = citation_metrics(
        meeting,
        [
            {"segment_id": "S1", "quote": "inference remains disabled"},
            {"segment_id": "S2", "quote": "Cloud inference remains disabled"},
            {"segment_id": "S1", "quote": "cloud inference is enabled"},
        ],
    )
    assert result == {
        "valid": 1,
        "total": 3,
        "precision": 0.3333,
        "expected": None,
        "matched_expected": None,
        "recall": None,
    }


def test_evaluation_reports_category_citations_abstention_and_latency():
    dataset = {
        "dataset": "synthetic-test",
        "version": 1,
        "meetings": [
            {
                "id": "M1",
                "segments": [{"id": "S1", "text": "We ship Friday."}],
                "expected": {
                    "decisions": ["We ship Friday."],
                    "open_questions": [],
                    "abstain": False,
                },
            }
        ],
    }
    predictions = {
        "meetings": {
            "M1": {
                "decisions": ["We ship Friday"],
                "open_questions": [],
                "abstained": False,
                "citations": [{"segment_id": "S1", "quote": "ship Friday"}],
                "latency_ms": 1200,
            }
        }
    }
    result = evaluate(dataset, predictions)
    assert result["categories"]["decisions"]["f1"] == 1.0
    assert result["citation_provenance"]["precision"] == 1.0
    assert result["abstention"]["accuracy"] == 1.0
    assert result["latency_ms"]["p50"] == 1200.0


def test_missing_prediction_is_reported():
    result = evaluate(
        {"meetings": [{"id": "M1", "segments": [], "expected": {"contradictions": []}}]},
        {"meetings": {}},
    )
    assert result["missing_prediction_meetings"] == ["M1"]
    assert result["categories"]["contradictions"]["f1"] == 1.0


def test_citation_provenance_requires_token_boundaries():
    meeting = {"segments": [{"id": "S1", "text": "The shipment is scheduled."}]}
    result = citation_metrics(
        meeting,
        [
            {"segment_id": "S1", "quote": "ship"},
            {"segment_id": "S1", "quote": "shipment is scheduled"},
        ],
    )
    assert result == {
        "valid": 1,
        "total": 2,
        "precision": 0.5,
        "expected": None,
        "matched_expected": None,
        "recall": None,
    }


def test_empty_citations_are_not_reported_as_perfect_provenance():
    result = citation_metrics({"segments": []}, [])
    assert result == {
        "valid": 0,
        "total": 0,
        "precision": None,
        "expected": None,
        "matched_expected": None,
        "recall": None,
    }


def test_cli_can_fail_when_predictions_are_missing(tmp_path, monkeypatch):
    import json
    import sys

    from scripts.evaluate_meeting_assistant import main

    dataset = tmp_path / "dataset.json"
    predictions = tmp_path / "predictions.json"
    dataset.write_text(
        json.dumps({"dataset": "synthetic", "version": 1, "meetings": [{"id": "M1"}]}),
        encoding="utf-8",
    )
    predictions.write_text(json.dumps({"meetings": {}}), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluate_meeting_assistant.py",
            "--dataset",
            str(dataset),
            "--predictions",
            str(predictions),
            "--require-all-predictions",
        ],
    )

    assert main() == 1


def test_evaluation_reports_undefined_precision_when_no_citations_exist():
    result = evaluate(
        {
            "meetings": [
                {
                    "id": "M1",
                    "segments": [],
                    "expected": {},
                }
            ]
        },
        {"meetings": {"M1": {"citations": []}}},
    )
    assert result["citation_provenance"] == {
        "valid": 0,
        "total": 0,
        "precision": None,
        "expected": None,
        "matched_expected": None,
        "recall": None,
    }


def test_citation_recall_matches_expected_segment_and_quote():
    meeting = {"segments": [{"id": "S1", "text": "We will launch on Friday."}]}
    result = citation_metrics(
        meeting,
        [{"segment_id": "S1", "quote": "launch on Friday"}],
        [
            {"segment_id": "S1", "quote": "We will launch on Friday."},
            {"segment_id": "S2", "quote": "No source"},
        ],
    )
    assert result["precision"] == 1.0
    assert result["expected"] == 2
    assert result["matched_expected"] == 1
    assert result["recall"] == 0.5


def test_contradiction_evidence_pair_metrics_require_both_expected_segments():
    from scripts.evaluate_meeting_assistant import evidence_pair_metrics

    result = evidence_pair_metrics(
        [{"text": "Conflicting dates", "evidence_segment_ids": ["S1", "S2"]}],
        [
            {"text": "Conflicting dates", "evidence_segment_ids": ["S2", "S1"]},
            {"text": "Unsupported pair", "evidence_segment_ids": ["S3", "S4"]},
        ],
    )
    assert result == {
        "expected": 1,
        "predicted": 2,
        "matched": 1,
        "precision": 0.5,
        "recall": 1.0,
        "f1": 0.6667,
    }


def test_evaluation_includes_contradiction_evidence_pair_scores():
    result = evaluate(
        {
            "meetings": [
                {
                    "id": "M1",
                    "segments": [],
                    "expected": {
                        "contradictions": [
                            {"text": "Two dates conflict", "evidence_segment_ids": ["S1", "S2"]}
                        ]
                    },
                }
            ]
        },
        {
            "meetings": {
                "M1": {
                    "contradictions": [
                        {"text": "Dates conflict", "evidence_segment_ids": ["S1", "S2"]}
                    ]
                }
            }
        },
    )
    assert result["contradiction_evidence_pairs"]["f1"] == 1.0

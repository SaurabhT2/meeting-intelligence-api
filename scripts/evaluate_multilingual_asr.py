#!/usr/bin/env python3
"""Offline multilingual ASR benchmark; uses only the configured local Faster-Whisper model."""

from __future__ import annotations

import argparse
import csv
import json
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from src.device_utils import resolve_device
from src.environment_check import run_environment_check
from src.transcription_engine import TranscriptionEngine

REQUIRED_COLUMNS = {"audio_path", "expected_language", "reference_text"}


def tokens(text: str) -> list[str]:
    words: list[str] = []
    current: list[str] = []
    for character in text.casefold():
        category = unicodedata.category(character)
        if character.isalnum() or category.startswith("M"):
            current.append(character)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def word_error_rate(reference: str, hypothesis: str) -> float:
    expected = tokens(reference)
    actual = tokens(hypothesis)
    if not expected:
        return 0.0 if not actual else 1.0
    previous = list(range(len(actual) + 1))
    for row_index, expected_token in enumerate(expected, start=1):
        current = [row_index]
        for column_index, actual_token in enumerate(actual, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[column_index] + 1,
                    previous[column_index - 1] + (expected_token != actual_token),
                )
            )
        previous = current
    return previous[-1] / len(expected)


def read_manifest(manifest: Path) -> list[dict[str, str]]:
    """Load and validate a CSV manifest before model initialization."""
    if not manifest.is_file():
        raise FileNotFoundError(f"Benchmark manifest not found: {manifest}")
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - columns
        if missing:
            raise ValueError(f"Manifest is missing required columns: {', '.join(sorted(missing))}")
        rows: list[dict[str, str]] = []
        sample_ids: set[str] = set()
        for index, raw in enumerate(reader, start=2):
            row = {key: (value or "").strip() for key, value in raw.items() if key}
            sample_id = row.get("sample_id") or f"row-{index}"
            if sample_id in sample_ids:
                raise ValueError(f"Manifest row {index}: duplicate sample_id '{sample_id}'")
            sample_ids.add(sample_id)
            if not row.get("audio_path"):
                raise ValueError(f"Manifest row {index}: audio_path is required")
            if not row.get("reference_text"):
                raise ValueError(f"Manifest row {index}: reference_text is required")
            languages = list(
                dict.fromkeys(
                    item.strip().lower()
                    for item in row.get("expected_language", "").split("|")
                )
            )
            languages = [item for item in languages if item]
            if not languages:
                raise ValueError(f"Manifest row {index}: expected_language is required")
            audio_path = Path(row["audio_path"])
            if not audio_path.is_absolute():
                audio_path = manifest.parent / audio_path
            if not audio_path.is_file():
                raise FileNotFoundError(f"Manifest row {index}: audio file not found: {audio_path}")
            row["sample_id"] = sample_id
            row["resolved_audio_path"] = str(audio_path.resolve())
            row["expected_languages"] = "|".join(languages)
            rows.append(row)
    if not rows:
        raise ValueError("The benchmark manifest contains no audio samples.")
    return rows


def evaluate_manifest(
    manifest: Path,
    model_size: str,
    device: str,
    compute_type: str,
) -> dict[str, Any]:
    # Validate all inputs before loading the ASR model, so a bad manifest fails fast.
    manifest_rows = read_manifest(manifest)
    report = run_environment_check(device)
    if report.is_fatal:
        raise RuntimeError("Local inference environment validation failed.")
    device_info = resolve_device(device, compute_type, report)
    engine = TranscriptionEngine(model_size, device_info)
    rows: list[dict[str, Any]] = []
    for row in manifest_rows:
        audio_path = Path(row["resolved_audio_path"])
        expected_languages = set(row["expected_languages"].split("|"))
        segments, info = engine.transcribe_stream(
            audio_path,
            language=None,
            beam_size=5,
            use_vad=True,
            initial_prompt=None,
            word_timestamps=False,
        )
        transcript = " ".join(segment.text for segment in segments).strip()
        detected_language = info.detected_language.lower()
        rows.append(
            {
                "sample_id": row["sample_id"],
                "audio_path": str(audio_path),
                "expected_language": sorted(expected_languages),
                "detected_language": detected_language,
                "language_match": detected_language in expected_languages,
                "language_confidence": float(info.language_confidence),
                "wer": word_error_rate(row["reference_text"], transcript),
                "reference_words": len(tokens(row["reference_text"])),
                "hypothesis_words": len(tokens(transcript)),
            }
        )

    by_language: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in rows:
        for language in result["expected_language"]:
            by_language[language].append(result)
    language_metrics = {
        language: {
            "sample_count": len(samples),
            "language_accuracy": sum(item["language_match"] for item in samples) / len(samples),
            "mean_language_confidence": sum(item["language_confidence"] for item in samples)
            / len(samples),
            "mean_wer": sum(item["wer"] for item in samples) / len(samples),
        }
        for language, samples in sorted(by_language.items())
    }
    return {
        "model": model_size,
        "device": device_info.device,
        "compute_type": device_info.compute_type,
        "sample_count": len(rows),
        "language_accuracy": sum(row["language_match"] for row in rows) / len(rows),
        "mean_language_confidence": sum(row["language_confidence"] for row in rows) / len(rows),
        "mean_wer": sum(row["wer"] for row in rows) / len(rows),
        "per_language": language_metrics,
        "per_sample": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--model-size", default="medium")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--output", type=Path, default=Path("multilingual-asr-results.json"))
    args = parser.parse_args()
    result = evaluate_manifest(args.manifest, args.model_size, args.device, args.compute_type)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {key: value for key, value in result.items() if key != "per_sample"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

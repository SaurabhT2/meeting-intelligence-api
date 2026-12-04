#!/usr/bin/env python3
"""Evaluate pyannote diarization against human-annotated RTTM reference files."""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
from typing import Any


def read_rttm(path: Path) -> list[tuple[str, float, float, str]]:
    turns: list[tuple[str, float, float, str]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            fields = line.split()
            if not fields or fields[0] != "SPEAKER" or len(fields) < 8:
                continue
            start = float(fields[3])
            end = start + float(fields[4])
            if end > start:
                turns.append((fields[1], start, end, fields[7]))
    return turns


def evaluate_manifest(manifest: Path, model_name: str) -> dict[str, Any]:
    token = os.environ.get("HF_TOKEN")
    if not token:
        raise RuntimeError(
            "Set HF_TOKEN in the local environment; do not commit or share it."
        )
    from pyannote.audio import Pipeline
    from pyannote.core import Annotation, Segment
    from pyannote.metrics.diarization import DiarizationErrorRate

    pipeline = Pipeline.from_pretrained(model_name, use_auth_token=token)
    results: list[dict[str, Any]] = []
    with manifest.open(encoding="utf-8-sig", newline="") as handle:
        for index, row in enumerate(csv.DictReader(handle), start=1):
            audio_path = Path(row["audio_path"])
            reference_path = Path(row["reference_rttm"])
            if not audio_path.is_absolute():
                audio_path = manifest.parent / audio_path
            if not reference_path.is_absolute():
                reference_path = manifest.parent / reference_path
            if not audio_path.is_file() or not reference_path.is_file():
                raise FileNotFoundError(
                    f"Manifest row {index}: audio or RTTM reference is missing."
                )
            uri = row.get("uri") or audio_path.stem
            reference = Annotation(uri=uri)
            matching_turns = [turn for turn in read_rttm(reference_path) if turn[0] == uri]
            for turn_index, (_, start, end, speaker) in enumerate(matching_turns):
                reference[Segment(start, end), f"reference-{turn_index}"] = speaker
            if not matching_turns:
                raise ValueError(
                    f"Manifest row {index}: no RTTM turns found for URI {uri}."
                )
            hypothesis = pipeline(str(audio_path))
            der = float(
                DiarizationErrorRate(collar=0.25, skip_overlap=False)(
                    reference, hypothesis
                )
            )
            results.append(
                {
                    "audio_path": str(audio_path),
                    "uri": uri,
                    "der": der,
                    "reference_turns": len(matching_turns),
                }
            )
    if not results:
        raise ValueError("The diarization manifest contains no recordings.")
    return {
        "model": model_name,
        "sample_count": len(results),
        "mean_der": sum(row["der"] for row in results) / len(results),
        "per_sample": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--model", default="pyannote/speaker-diarization-3.1")
    parser.add_argument("--output", type=Path, default=Path("diarization-results.json"))
    args = parser.parse_args()
    result = evaluate_manifest(args.manifest, args.model)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {key: value for key, value in result.items() if key != "per_sample"},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Validate the versioned golden-meeting dataset contract before scoring it."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def validate_dataset(dataset: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(dataset, dict):
        return ["dataset root must be an object"]

    required_fields = (
        "dataset",
        "version",
        "synthetic",
        "audio_included",
        "languages_provisional",
        "meetings",
    )
    for field in required_fields:
        if field not in dataset:
            errors.append(f"missing required root field: {field}")
    if not isinstance(dataset.get("dataset"), str) or not dataset.get("dataset", "").strip():
        errors.append("dataset must be a non-empty string")
    if not isinstance(dataset.get("version"), int) or dataset.get("version", 0) < 1:
        errors.append("version must be a positive integer")
    for field in ("synthetic", "audio_included"):
        if not isinstance(dataset.get(field), bool):
            errors.append(f"{field} must be a boolean")
    languages = dataset.get("languages_provisional")
    if (
        not isinstance(languages, list)
        or not languages
        or any(not isinstance(code, str) or not code.strip() for code in languages)
    ):
        errors.append("languages_provisional must be a non-empty list of language codes")

    meetings = dataset.get("meetings")
    if not isinstance(meetings, list) or not meetings:
        errors.append("meetings must be a non-empty list")
        return errors

    seen_ids: set[str] = set()
    for index, meeting in enumerate(meetings):
        prefix = f"meetings[{index}]"
        if not isinstance(meeting, dict):
            errors.append(f"{prefix} must be an object")
            continue
        meeting_id = meeting.get("id")
        if not isinstance(meeting_id, str) or not meeting_id.strip():
            errors.append(f"{prefix}.id must be a non-empty string")
        elif meeting_id in seen_ids:
            errors.append(f"{prefix}.id duplicates {meeting_id}")
        else:
            seen_ids.add(meeting_id)

        for field in ("language", "title"):
            if not isinstance(meeting.get(field), str) or not meeting[field].strip():
                errors.append(f"{prefix}.{field} must be a non-empty string")

        transcript = meeting.get("transcript")
        speakers: set[str] = set()
        previous_start = -1.0
        if not isinstance(transcript, list) or not transcript:
            errors.append(f"{prefix}.transcript must be a non-empty list")
        else:
            for segment_index, segment in enumerate(transcript):
                segment_prefix = f"{prefix}.transcript[{segment_index}]"
                if not isinstance(segment, dict):
                    errors.append(f"{segment_prefix} must be an object")
                    continue
                speaker = segment.get("speaker")
                if not isinstance(speaker, str) or not speaker.strip():
                    errors.append(f"{segment_prefix}.speaker must be a non-empty string")
                else:
                    speakers.add(speaker)
                start = segment.get("start_seconds")
                if not isinstance(start, (int, float)) or isinstance(start, bool) or start < 0:
                    errors.append(f"{segment_prefix}.start_seconds must be a non-negative number")
                elif start < previous_start:
                    errors.append(f"{segment_prefix}.start_seconds must be monotonic")
                else:
                    previous_start = float(start)
                if not isinstance(segment.get("text"), str) or not segment["text"].strip():
                    errors.append(f"{segment_prefix}.text must be a non-empty string")

        expected = meeting.get("expected")
        if not isinstance(expected, dict):
            errors.append(f"{prefix}.expected must be an object")
            continue
        for field in ("decisions", "actions", "open_questions"):
            values = expected.get(field)
            if not isinstance(values, list):
                errors.append(f"{prefix}.expected.{field} must be a list")
                continue
            for item_index, item in enumerate(values):
                item_prefix = f"{prefix}.expected.{field}[{item_index}]"
                if field == "actions":
                    if not isinstance(item, dict):
                        errors.append(f"{item_prefix} must be an object")
                        continue
                    if not isinstance(item.get("text"), str) or not item["text"].strip():
                        errors.append(f"{item_prefix}.text must be a non-empty string")
                    owner = item.get("owner")
                    if owner is not None and (not isinstance(owner, str) or owner not in speakers):
                        errors.append(
                            f"{item_prefix}.owner must be null or a speaker in the transcript"
                        )
                    due_date = item.get("due_date")
                    if due_date is not None and (
                        not isinstance(due_date, str) or not due_date.strip()
                    ):
                        errors.append(f"{item_prefix}.due_date must be null or a non-empty string")
                elif not isinstance(item, str) or not item.strip():
                    errors.append(f"{item_prefix} must be a non-empty string")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    args = parser.parse_args()
    try:
        dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(json.dumps({"valid": False, "errors": [str(error)]}, indent=2))
        return 1

    errors = validate_dataset(dataset)
    meeting_count = len(dataset.get("meetings", [])) if isinstance(dataset, dict) else 0
    print(
        json.dumps(
            {"valid": not errors, "meeting_count": meeting_count, "errors": errors},
            indent=2,
        )
    )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

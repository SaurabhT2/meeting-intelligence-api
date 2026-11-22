"""Writes local transcription outputs; cloud jobs persist to Supabase instead."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.transcription_engine import Segment

logger = logging.getLogger("transcribe")


def transcript_filename(input_stem: str) -> str:
    return f"{input_stem}.transcript.txt"


def metadata_filename(input_stem: str) -> str:
    return f"{input_stem}.metadata.json"


def write_transcript(segments: Sequence[Segment], output_dir: Path, input_stem: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    transcript_path = output_dir / transcript_filename(input_stem)
    lines = [
        f"[{_format_ts(seg.start)} --> {_format_ts(seg.end)}] {seg.text}"
        for seg in segments
    ]
    try:
        transcript_path.write_text(
            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
        )
    except OSError as exc:
        raise RuntimeError(
            f"Failed to write transcript to {transcript_path}: {exc}"
        ) from exc
    logger.debug("Transcript written to %s (%d segments)", transcript_path, len(segments))
    return transcript_path


def write_metadata(metadata: dict[str, Any], output_dir: Path, input_stem: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = output_dir / metadata_filename(input_stem)
    try:
        metadata_path.write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        raise RuntimeError(f"Failed to write metadata to {metadata_path}: {exc}") from exc
    logger.debug("Metadata written to %s", metadata_path)
    return metadata_path


def _format_ts(seconds: float) -> str:
    ms = int(round((seconds - int(seconds)) * 1000))
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"

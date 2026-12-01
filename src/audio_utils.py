"""Media file validation and inspection utilities.

faster-whisper decodes audio internally (via the bundled `av` library, which
wraps ffmpeg's libraries), so no manual pre-conversion of mp3/wav/m4a/mp4/mkv/
mov files is required before transcription. This module validates input files
and probes media duration for metadata and sanity checks.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

logger = logging.getLogger("transcribe")

SUPPORTED_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".mp4", ".mkv", ".mov"}


class UnsupportedFileError(Exception):
    """Raised when the input file extension is not supported."""


class MediaProbeError(Exception):
    """Raised when ffprobe fails to inspect the media file."""


def validate_input_file(path: Path) -> None:
    """Validate that the input file exists and has a supported extension."""
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")

    if not path.is_file():
        raise UnsupportedFileError(f"Input path is not a file: {path}")

    if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise UnsupportedFileError(
            f"Unsupported file extension '{path.suffix}'. Supported: {supported}"
        )


def probe_duration_seconds(path: Path) -> float:
    """Return media duration using ffprobe; return 0 when metadata is unavailable."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except FileNotFoundError as exc:
        raise MediaProbeError(
            "ffprobe was not found. Ensure FFmpeg is installed and on PATH."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaProbeError(f"ffprobe timed out while probing {path}") from exc
    except subprocess.CalledProcessError as exc:
        logger.warning("ffprobe failed for %s: %s", path, exc.stderr.strip())
        return 0.0

    try:
        payload = json.loads(result.stdout)
        return float(payload["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("Could not parse duration for %s: %s", path, exc)
        return 0.0


def get_file_size_bytes(path: Path) -> int:
    """Return file size in bytes, or zero if it cannot be determined."""
    try:
        return path.stat().st_size
    except OSError as exc:
        logger.warning("Could not determine file size for %s: %s", path, exc)
        return 0


def format_bytes(num_bytes: int) -> str:
    """Format a byte count as a human-readable value."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def format_duration(seconds: float) -> str:
    """Format seconds as HH:MM:SS."""
    total_seconds = int(round(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"

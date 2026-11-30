#!/usr/bin/env python3
"""Exercise the authenticated live-chunk Storage -> GPU worker -> Postgres path.

Requires a running local GPU worker configured for the existing test Supabase
project, plus a user access token for an account that can upload live chunks.
No service-role key is read by this script.
"""

from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from uuid import UUID

import httpx


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} in the shell before running this acceptance script.")
    return value


def probe_duration(audio: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(audio),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError("ffprobe did not return a valid audio duration.") from exc
    if not math.isfinite(duration) or duration < 1.0:
        raise RuntimeError("Acceptance audio must be at least one second long.")
    return duration


def chunk_windows(duration: float, chunk_seconds: int) -> list[tuple[float, float]]:
    """Split audio without silently dropping a sub-second trailing fragment."""
    count = max(1, math.ceil(duration / chunk_seconds))
    final_duration = duration - ((count - 1) * chunk_seconds)
    if count > 1 and final_duration < 1.0:
        count -= 1
    return [
        (
            index * chunk_seconds,
            duration - (index * chunk_seconds)
            if index == count - 1
            else float(chunk_seconds),
        )
        for index in range(count)
    ]


def encode_chunk(audio: Path, destination: Path, start: float, duration: float) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-i",
            str(audio),
            "-t",
            f"{duration:.3f}",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "aac",
            "-profile:a",
            "aac_low",
            "-b:a",
            "64k",
            "-f",
            "adts",
            str(destination),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    if not destination.is_file() or destination.stat().st_size <= 7:
        raise RuntimeError(f"FFmpeg produced an empty AAC chunk at {destination.name}.")


def require_http_status(response: httpx.Response, allowed: set[int], operation: str) -> None:
    if response.status_code not in allowed:
        raise RuntimeError(
            f"{operation} returned unexpected HTTP {response.status_code}; "
            f"expected one of {sorted(allowed)}."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path, help="Consent-cleared speech audio file")
    parser.add_argument("--language", default="en", help="Whisper language code; default: en")
    parser.add_argument("--chunk-seconds", type=int, default=30)
    parser.add_argument("--timeout-seconds", type=int, default=600)
    parser.add_argument("--bucket", default="meeting-audio")
    args = parser.parse_args()

    audio = args.audio.expanduser().resolve()
    if not audio.is_file():
        raise SystemExit(f"Audio file not found: {audio}")
    if args.chunk_seconds < 5 or args.timeout_seconds < 30:
        raise SystemExit("Use chunk-seconds >= 5 and timeout-seconds >= 30.")

    base_url = required_env("SUPABASE_URL").rstrip("/")
    publishable_key = required_env("SUPABASE_PUBLISHABLE_KEY")
    access_token = required_env("SUPABASE_ACCESS_TOKEN")
    headers = {
        "apikey": publishable_key,
        "Authorization": f"Bearer {access_token}",
    }
    duration = probe_duration(audio)
    windows = chunk_windows(duration, args.chunk_seconds)
    chunk_count = len(windows)

    with httpx.Client(base_url=base_url, headers=headers, timeout=60.0) as client:
        user_response = client.get("/auth/v1/user")
        user_response.raise_for_status()
        owner_id = user_response.json().get("id")
        if not owner_id:
            raise RuntimeError("Supabase Auth did not return a user ID.")
        UUID(owner_id)

        session_response = client.post(
            "/rest/v1/live_sessions",
            json={"language": args.language or None},
            headers={"Prefer": "return=representation"},
        )
        session_response.raise_for_status()
        session_id = session_response.json()[0]["id"]
        UUID(session_id)
        uploaded = 0
        closed = False

        try:
            with tempfile.TemporaryDirectory(prefix="phase0-live-e2e-") as temp_dir:
                temp = Path(temp_dir)
                for index, (start, chunk_duration) in enumerate(windows):
                    chunk_file = temp / f"{index:05d}.aac"
                    encode_chunk(audio, chunk_file, start, chunk_duration)
                    object_path = f"live/{owner_id}/{session_id}/{index}.aac"
                    storage_path = quote(object_path, safe="/")
                    upload = client.post(
                        f"/storage/v1/object/{quote(args.bucket, safe='')}/{storage_path}",
                        content=chunk_file.read_bytes(),
                        headers={"Content-Type": "audio/aac", "x-upsert": "false"},
                    )
                    require_http_status(upload, {200, 201}, "Storage chunk upload")
                    row = {
                        "session_id": session_id,
                        "chunk_index": index,
                        "audio_object_path": object_path,
                        "start_seconds": start,
                        "duration_seconds": chunk_duration,
                    }
                    inserted = client.post(
                        "/rest/v1/live_chunks",
                        json=row,
                        headers={"Prefer": "resolution=ignore-duplicates,return=minimal"},
                    )
                    require_http_status(inserted, {200, 201, 204}, "Live chunk row insert")
                    uploaded += 1

            closed_response = client.patch(
                f"/rest/v1/live_sessions?id=eq.{session_id}",
                json={"status": "closed", "closed_at": datetime.now(UTC).isoformat()},
                headers={"Prefer": "return=minimal"},
            )
            closed_response.raise_for_status()
            closed = True

            deadline = time.monotonic() + args.timeout_seconds
            rows: list[dict[str, object]] = []
            while time.monotonic() < deadline:
                response = client.get(
                    "/rest/v1/live_chunks",
                    params={
                        "select": "chunk_index,status,text",
                        "session_id": f"eq.{session_id}",
                        "order": "chunk_index.asc",
                    },
                )
                response.raise_for_status()
                rows = response.json()
                if len(rows) >= uploaded and all(
                    row["status"] in {"succeeded", "failed"} for row in rows
                ):
                    break
                time.sleep(3)

            terminal = [row for row in rows if row["status"] in {"succeeded", "failed"}]
            observed_indexes = sorted(int(row["chunk_index"]) for row in rows)
            expected_indexes = list(range(uploaded))
            succeeded = [row for row in terminal if row["status"] == "succeeded"]
            failed = [row for row in terminal if row["status"] == "failed"]
            transcript = " ".join(str(row.get("text") or "").strip() for row in succeeded).strip()
            session_state = client.get(
                "/rest/v1/live_sessions",
                params={
                    "select": "status,detected_language",
                    "id": f"eq.{session_id}",
                },
            )
            session_state.raise_for_status()
            session_rows = session_state.json()
            if len(session_rows) != 1:
                raise RuntimeError("The uploaded live session is not readable by its owner.")
            final_session = session_rows[0]
            detected_language = final_session.get("detected_language")
            missing_chunk_text = [
                row["chunk_index"] for row in succeeded if not str(row.get("text") or "").strip()
            ]
            print(f"owner_id={owner_id}")
            print(f"session_id={session_id}")
            print(f"session_status={final_session.get('status')}")
            print(f"detected_language={detected_language}")
            print(f"chunks_uploaded={uploaded}")
            print(f"chunks_terminal={len(terminal)}")
            print(f"chunks_succeeded={len(succeeded)}")
            print(f"chunks_failed={len(failed)}")
            print(f"chunks_without_text={len(missing_chunk_text)}")
            print(f"transcript_chars={len(transcript)}")
            for row in terminal:
                print(
                    f"chunk={row['chunk_index']} status={row['status']} "
                    f"text={(str(row.get('text') or '').strip())[:180]!r}"
                )
            if (
                final_session.get("status") != "closed"
                or not detected_language
                or len(terminal) != uploaded
                or observed_indexes != expected_indexes
                or failed
                or missing_chunk_text
                or not transcript
            ):
                print(
                    "Acceptance FAILED: session closure, detected language and "
                    "non-empty transcript text are required for every uploaded chunk.",
                    file=sys.stderr,
                )
                return 1
            print("Acceptance PASSED: authenticated Storage upload -> GPU worker -> DB transcript.")
            return 0
        finally:
            if not closed:
                try:
                    client.patch(
                        f"/rest/v1/live_sessions?id=eq.{session_id}",
                        json={"status": "closed", "closed_at": datetime.now(UTC).isoformat()},
                        headers={"Prefer": "return=minimal"},
                    ).raise_for_status()
                except Exception:
                    print(
                        f"WARNING: could not close test session {session_id}; "
                        "inspect it before retrying.",
                        file=sys.stderr,
                    )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (httpx.HTTPError, OSError, subprocess.CalledProcessError, RuntimeError) as error:
        raise SystemExit(f"Live-chunk acceptance failed: {error}") from error

#!/usr/bin/env python3
"""Run Meeting Intelligence Phase 0-5 acceptance checks.

Run from the API repository root:
    python scripts/acceptance/run_phase0_4.py

Optional integrations:
    SUPABASE_DB_URL  Local or dedicated non-production Supabase PostgreSQL connection string.
    SUPABASE_TEST_OWNER_ID / SUPABASE_TEST_OTHER_OWNER_ID  Synthetic auth.users UUIDs.
    SUPABASE_TEST_PROJECT_REF  Required for hosted non-production DBs; must match the DB hostname.
    SUPABASE_ALLOW_LOCAL_DB=true  Allows loopback DB URLs for ephemeral local CI only.
    ANDROID_REPO     Android checkout; defaults to a sibling checkout.
    WEB_REPO         Web checkout; defaults to a sibling checkout.

The runner never deploys or prints credentials. SQL fixtures are rolled back.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
SQL_SUITES = [
    ROOT / "tests" / "acceptance" / "phase0_4_supabase.sql",
    ROOT / "tests" / "acceptance" / "phase5_workflow_control_plane.sql",
]


def result(name: str, status: str, detail: str, duration: float = 0) -> dict[str, Any]:
    return {
        "name": name,
        "status": status,
        "detail": detail,
        "duration_seconds": round(duration, 2),
    }


def run_check(
    name: str,
    command: list[str],
    cwd: Path,
    timeout: int = 1800,
    show_command: bool = True,
) -> dict[str, Any]:
    started = time.monotonic()
    print(f"\n=== {name} ===", flush=True)
    if show_command:
        print("$ " + " ".join(command), flush=True)
    try:
        completed = subprocess.run(command, cwd=cwd, text=True, check=False, timeout=timeout)
        status = "passed" if completed.returncode == 0 else "failed"
        detail = f"exit_code={completed.returncode}"
    except subprocess.TimeoutExpired:
        status, detail = "failed", f"timed out after {timeout}s"
    except FileNotFoundError as exc:
        status, detail = "blocked", str(exc)
    elapsed = time.monotonic() - started
    print(f"--- {name}: {status} ({elapsed:.1f}s) ---", flush=True)
    return result(name, status, detail, elapsed)


def run_database_check(required: bool) -> dict[str, Any]:
    db_url = os.environ.get("SUPABASE_DB_URL", "").strip()
    owner_value = os.environ.get("SUPABASE_TEST_OWNER_ID", "").strip()
    other_value = os.environ.get("SUPABASE_TEST_OTHER_OWNER_ID", "").strip()
    project_ref = os.environ.get("SUPABASE_TEST_PROJECT_REF", "").strip()
    allow_local = os.environ.get("SUPABASE_ALLOW_LOCAL_DB", "").lower() == "true"
    psql = shutil.which("psql")

    if not db_url or not psql or not owner_value or not other_value:
        status = "failed" if required else "blocked"
        return result(
            "Supabase P0-P5 database acceptance",
            status,
            "Requires SUPABASE_DB_URL, psql, and two explicit synthetic test-user UUIDs.",
        )
    try:
        owner_id = str(UUID(owner_value))
        other_id = str(UUID(other_value))
    except ValueError:
        return result(
            "Supabase P0-P5 database acceptance",
            "failed",
            "Test-user IDs must be valid UUIDs.",
        )
    if owner_id == other_id:
        return result(
            "Supabase P0-P5 database acceptance",
            "failed",
            "Test-user IDs must be distinct.",
        )

    hostname = (urlparse(db_url).hostname or "").lower()
    if allow_local:
        if hostname not in {"localhost", "127.0.0.1", "::1"}:
            return result(
                "Supabase P0-P5 database acceptance",
                "failed",
                "Local-only mode accepts loopback DB hosts only.",
            )
    elif not project_ref or project_ref.lower() not in hostname:
        return result(
            "Supabase P0-P5 database acceptance",
            "failed",
            "Hosted DB URL must contain SUPABASE_TEST_PROJECT_REF; "
            "use a dedicated non-production project.",
        )

    command = [
        psql,
        db_url,
        "-X",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        f"owner_id={owner_id}",
        "-v",
        f"other_owner_id={other_id}",
    ]
    for suite in SQL_SUITES:
        if not suite.is_file():
            return result(
                "Supabase P0-P5 database acceptance",
                "failed",
                f"Missing SQL suite: {suite.name}",
            )
        command.extend(["-f", str(suite)])
    return run_check(
        "Supabase P0-P5 database acceptance",
        command,
        ROOT,
        timeout=900,
        show_command=False,
    )


def run_android_checks(required: bool) -> list[dict[str, Any]]:
    repo_value = os.environ.get(
        "ANDROID_REPO", str(ROOT.parent / "voice-transcriber-android")
    ).strip()
    repo = Path(repo_value).resolve()
    wrapper = repo / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if not wrapper.is_file():
        status = "failed" if required else "blocked"
        return [
            result(
                "Android tests",
                status,
                "Android checkout or Gradle wrapper missing.",
            )
        ]

    checks = [run_check("Android unit tests", [str(wrapper), "testDebugUnitTest"], repo, 2400)]
    adb = shutil.which("adb")
    devices = ""
    if adb:
        probe = subprocess.run([adb, "devices"], text=True, capture_output=True, check=False)
        devices = probe.stdout
    emulator_ready = bool(adb) and any(
        line.rstrip().endswith("\tdevice") for line in devices.splitlines()[1:]
    )
    if emulator_ready:
        checks.append(
            run_check(
                "Android emulator instrumentation",
                [str(wrapper), "connectedDebugAndroidTest", "-PwhisperAbis=arm64-v8a,x86_64"],
                repo,
                3600,
            )
        )
    else:
        status = "failed" if required else "blocked"
        checks.append(
            result(
                "Android emulator instrumentation",
                status,
                "No booted ADB emulator/device is available to this runner.",
            )
        )
    return checks


def run_web_checks(required: bool) -> dict[str, Any]:
    repo_value = os.environ.get("WEB_REPO", str(ROOT.parent / "whisper-platform-web")).strip()
    repo = Path(repo_value).resolve()
    package_file = repo / "package.json"
    if not package_file.is_file():
        status = "failed" if required else "blocked"
        return result("Web browser E2E", status, "Web checkout or package.json missing.")

    package = json.loads(package_file.read_text(encoding="utf-8"))
    if "test:e2e" not in package.get("scripts", {}):
        status = "failed" if required else "blocked"
        return result("Web browser E2E", status, "Web test:e2e script is not configured.")
    npm = shutil.which("npm")
    if not npm:
        return result("Web browser E2E", "failed", "npm is unavailable.")
    return run_check("Web browser E2E", [npm, "run", "test:e2e"], repo, 3600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-api", action="store_true")
    parser.add_argument(
        "--database-only",
        action="store_true",
        help="Run only the required Supabase P0-P5 database acceptance suites.",
    )
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--require-db", action="store_true")
    parser.add_argument("--require-android", action="store_true")
    parser.add_argument("--require-web", action="store_true")
    parser.add_argument("--report", default="artifacts/phase0-5-acceptance.json")
    args = parser.parse_args()

    checks: list[dict[str, Any]] = []
    if args.database_only:
        if args.skip_db:
            parser.error("--database-only cannot be combined with --skip-db")
        checks.append(run_database_check(required=True))
    else:
        if not args.skip_api:
            checks.append(
                run_check(
                    "API functional and regression tests",
                    [sys.executable, "-m", "pytest", "-q"],
                    ROOT,
                )
            )
        if not args.skip_db:
            checks.append(run_database_check(args.require_db))
        checks.extend(run_android_checks(args.require_android))
        checks.append(run_web_checks(args.require_web))

    summary = {
        state: sum(item["status"] == state for item in checks)
        for state in ("passed", "failed", "blocked")
    }
    report = {
        "suite": "Meeting Intelligence Phase 0-5",
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": summary,
        "checks": checks,
    }
    report_path = (ROOT / args.report).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("\n=== Acceptance summary ===")
    print(json.dumps(summary, indent=2))
    print(f"Report: {report_path}")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

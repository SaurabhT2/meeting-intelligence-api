#!/usr/bin/env python3
"""Run Meeting Intelligence Phase 0-4 acceptance checks.

Run from the API repository root:
    python scripts/acceptance/run_phase0_4.py

Optional integrations:
    SUPABASE_DB_URL  Non-production Supabase PostgreSQL connection string.
    ANDROID_REPO     Android checkout; runs unit and connected instrumentation tests.
    WEB_REPO         Web checkout; runs its test:e2e script when present.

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

ROOT = Path(__file__).resolve().parents[2]
SQL_SUITE = ROOT / "tests" / "acceptance" / "phase0_4_supabase.sql"


def result(
    name: str,
    status: str,
    detail: str,
    duration: float = 0,
) -> dict[str, Any]:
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
    if show_command:\n        print("$ " + " ".join(command), flush=True)
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            check=False,
            timeout=timeout,
        )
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
    psql = shutil.which("psql")
    if not db_url or not psql:
        detail = "Requires SUPABASE_DB_URL and the psql client."
        status = "failed" if required else "blocked"
        return result("Supabase P0-P4 database acceptance", status, detail)
    return run_check(
        "Supabase P0-P4 database acceptance",
        [psql, db_url, "-X", "-v", "ON_ERROR_STOP=1", "-f", str(SQL_SUITE)],
        ROOT,
        timeout=300,
    )


def run_android_checks(required: bool) -> list[dict[str, Any]]:
    repo_value = os.environ.get(\n        "ANDROID_REPO", str(ROOT.parent / "voice-transcriber-android")\n    ).strip()
    if not repo_value:
        status = "failed" if required else "blocked"
        return [
            result(
                "Android emulator instrumentation",
                status,
                "ANDROID_REPO is not configured.",
            )
        ]

    repo = Path(repo_value).resolve()
    wrapper = repo / ("gradlew.bat" if os.name == "nt" else "gradlew")
    if not wrapper.is_file():
        return [result("Android tests", "failed", f"Gradle wrapper not found in {repo}.")]

    checks = [
        run_check("Android unit tests", [str(wrapper), "testDebugUnitTest"], repo, 2400)
    ]
    adb = shutil.which("adb")
    devices = ""
    if adb:
        probe = subprocess.run(
            [adb, "devices"],
            text=True,
            capture_output=True,
            check=False,
        )
        devices = probe.stdout
    emulator_ready = adb and any(
        line.rstrip().endswith("\tdevice")
        for line in devices.splitlines()[1:]
    )
    if emulator_ready:
        checks.append(
            run_check(
                "Android emulator instrumentation",
                [str(wrapper), "connectedDebugAndroidTest"],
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
    repo_value = os.environ.get(\n        "WEB_REPO", str(ROOT.parent / "whisper-platform-web")\n    ).strip()
    if not repo_value:
        status = "failed" if required else "blocked"
        return result("Web browser E2E", status, "WEB_REPO is not configured.")

    repo = Path(repo_value).resolve()
    package_file = repo / "package.json"
    if not package_file.is_file():
        return result("Web browser E2E", "failed", "Web package.json was not found.")

    package = json.loads(package_file.read_text(encoding="utf-8"))
    if "test:e2e" not in package.get("scripts", {}):
        status = "failed" if required else "blocked"
        return result(
            "Web browser E2E",
            status,
            "The Web repository does not yet define a test:e2e script.",
        )
    npm = shutil.which("npm")
    if not npm:
        return result("Web browser E2E", "failed", "npm is unavailable.")
    return run_check("Web browser E2E", [npm, "run", "test:e2e"], repo, 3600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-api", action="store_true")
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--require-db", action="store_true")
    parser.add_argument("--require-android", action="store_true")
    parser.add_argument("--require-web", action="store_true")
    parser.add_argument("--report", default="artifacts/phase0-4-acceptance.json")
    args = parser.parse_args()

    checks: list[dict[str, Any]] = []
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
        "suite": "Meeting Intelligence Phase 0-4",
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

#!/usr/bin/env python3
"""Phase 0-4 functional acceptance runner for Meeting Intelligence.

Run from the API repository:
  python scripts/acceptance/run_phase0_4.py

Required for the full suite:
  SUPABASE_DB_URL   PostgreSQL connection string for the non-production Supabase project.

Optional cross-client checks:
  ANDROID_REPO      Path to voice-transcriber-android checkout (runs unit + connected UI tests)
  WEB_REPO          Path to whisper-platform-web checkout (runs npm test:e2e when configured)

The runner never deploys, mutates schema, or prints credentials. The SQL acceptance
fixture runs in a transaction and rolls back all test data.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SQL_SUITE = ROOT / "tests" / "acceptance" / "phase0_4_supabase.sql"


def run_check(name: str, command: list[str], cwd: Path, timeout: int = 1800) -> dict[str, Any]:
    started = time.monotonic()
    print(f"\n=== {name} ===", flush=True)
    print("$ " + " ".join(command), flush=True)
    try:
        result = subprocess.run(command, cwd=cwd, text=True, check=False, timeout=timeout)
        status = "passed" if result.returncode == 0 else "failed"
        detail = f"exit_code={result.returncode}"
    except subprocess.TimeoutExpired:
        status, detail = "failed", f"timed out after {timeout}s"
    except FileNotFoundError as exc:
        status, detail = "blocked", str(exc)
    elapsed = round(time.monotonic() - started, 2)
    print(f"--- {name}: {status} ({elapsed}s; {detail}) ---", flush=True)
    return {"name": name, "status": status, "duration_seconds": elapsed, "detail": detail}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-api", action="store_true", help="Skip Python API tests")
    parser.add_argument("--skip-db", action="store_true", help="Skip Supabase SQL acceptance")
    parser.add_argument("--require-android", action="store_true", help="Fail if Android emulator tests cannot run")
    parser.add_argument("--require-web", action="store_true", help="Fail if Web E2E tests are not configured")
    parser.add_argument("--report", default="artifacts/phase0-4-acceptance.json")
    args = parser.parse_args()

    results: list[dict[str, Any]] = []
    if not args.skip_api:
        results.append(run_check("API functional and regression tests", [sys.executable, "-m", "pytest", "-q"], ROOT))

    if not args.skip_db:
        db_url = os.environ.get("SUPABASE_DB_URL", "").strip()
        psql = shutil.which("psql")
        if not db_url or not psql:
            detail = "Set SUPABASE_DB_URL and install PostgreSQL client (psql); value is never printed."
            status = "failed" if not args.skip_db else "blocked"
            print(f"\n=== Supabase P0-P4 acceptance: {status} ===\n{detail}", flush=True)
            results.append({"name": "Supabase P0-P4 database acceptance", "status": status, "duration_seconds": 0, "detail": detail})
        else:
            results.append(run_check(
                "Supabase P0-P4 database acceptance",
                [psql, db_url, "-X", "-v", "ON_ERROR_STOP=1", "-f", str(SQL_SUITE)],
                ROOT,
                timeout=300,
            ))

    android_repo = os.environ.get("ANDROID_REPO", "").strip()
    if android_repo:
        android = Path(android_repo).resolve()
        gradlew = android / ("gradlew.bat" if os.name == "nt" else "gradlew")
        if gradlew.exists():
            results.append(run_check("Android unit tests", [str(gradlew), "testDebugUnitTest"], android, 2400))
            adb = shutil.which("adb")
            devices = subprocess.run([adb, "devices"], text=True, capture_output=True).stdout if adb else ""
            if adb and any(line.rstrip().endswith("\tdevice") for line in devices.splitlines()[1:]):
                results.append(run_check("Android emulator instrumentation tests", [str(gradlew), "connectedDebugAndroidTest"], android, 3600))
            else:
                detail = "No booted ADB emulator/device. Start the existing CI/self-hosted emulator runner."
                status = "failed" if args.require_android else "blocked"
                results.append({"name": "Android emulator instrumentation tests", "status": status, "duration_seconds": 0, "detail": detail})
        else:
            results.append({"name": "Android test suite", "status": "failed", "duration_seconds": 0, "detail": f"Gradle wrapper missing under {android}"})
    elif args.require_android:
        results.append({"name": "Android emulator instrumentation tests", "status": "failed", "duration_seconds": 0, "detail": "ANDROID_REPO is required when --require-android is set."})
    else:
        results.append({"name": "Android emulator instrumentation tests", "status": "blocked", "duration_seconds": 0, "detail": "ANDROID_REPO not configured; no emulator test was claimed."})

    web_repo = os.environ.get("WEB_REPO", "").strip()
    if web_repo:
        web = Path(web_repo).resolve()
        package = web / "package.json"
        if package.exists():
            package_data = json.loads(package.read_text(encoding="utf-8"))
            scripts = package_data.get("scripts", {})
            if "test:e2e" in scripts:
                npm = shutil.which("npm")
                if npm:
                    results.append(run_check("Web browser E2E tests", [npm, "run", "test:e2e"], web, 3600))
                else:
                    results.append({"name": "Web browser E2E tests", "status": "failed", "duration_seconds": 0, "detail": "npm is unavailable."})
            else:
                detail = "Web repo has no test:e2e script yet; UI E2E is not represented by build/lint."
                status = "failed" if args.require_web else "blocked"
                results.append({"name": "Web browser E2E tests", "status": status, "duration_seconds": 0, "detail": detail})
        else:
            results.append({"name": "Web browser E2E tests", "status": "failed", "duration_seconds": 0, "detail": f"package.json missing under {web}"})
    elif args.require_web:
        results.append({"name": "Web browser E2E tests", "status": "failed", "duration_seconds": 0, "detail": "WEB_REPO is required when --require-web is set."})
    else:
        results.append({"name": "Web browser E2E tests", "status": "blocked", "duration_seconds": 0, "detail": "WEB_REPO not configured; no browser E2E test was claimed."})

    report = {
        "suite": "Meeting Intelligence Phase 0-4",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "results": results,
        "summary": {
            "passed": sum(item["status"] == "passed" for item in results),
            "failed": sum(item["status"] == "failed" for item in results),
            "blocked": sum(item["status"] == "blocked" for item in results),
        },
    }
    report_path = (ROOT / args.report).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("\n=== Acceptance summary ===")
    print(json.dumps(report["summary"], indent=2))
    print(f"Report: {report_path}")
    return 1 if report["summary"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

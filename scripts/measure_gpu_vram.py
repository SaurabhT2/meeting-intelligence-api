#!/usr/bin/env python3
"""Sample NVIDIA GPU memory while the local Whisper and Ollama models are loaded."""

from __future__ import annotations

import argparse
import csv
import math
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path


def query(command: list[str]) -> str:
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=10)
    return result.stdout.strip()


def parse_gpu_metrics(output: str) -> tuple[int, int, int, float]:
    fields = [value.strip() for value in output.split(",")]
    if len(fields) != 4:
        raise ValueError("nvidia-smi returned an unexpected GPU metrics row.")
    try:
        total, used, free = (int(value) for value in fields[:3])
        utilization = float(fields[3])
    except ValueError as exc:
        raise ValueError("nvidia-smi returned non-numeric GPU metrics.") from exc
    if total <= 0 or min(used, free) < 0 or used > total:
        raise ValueError("nvidia-smi returned out-of-range GPU memory values.")
    if not math.isfinite(utilization) or not 0 <= utilization <= 100:
        raise ValueError("nvidia-smi returned out-of-range GPU utilization.")
    return total, used, free, utilization


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-seconds", type=int, default=120)
    parser.add_argument("--interval-seconds", type=float, default=1.0)
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--output", type=Path, default=Path("gpu-vram-measurement.csv"))
    parser.add_argument(
        "--require-ollama-model",
        help="Require this model name to appear in ollama ps before sampling.",
    )
    args = parser.parse_args()

    if (
        args.duration_seconds < 1
        or args.gpu_index < 0
        or not math.isfinite(args.interval_seconds)
        or args.interval_seconds <= 0
    ):
        parser.error(
            "duration and GPU index must be non-negative/positive; "
            "interval must be finite and positive"
        )
    if not shutil.which("nvidia-smi"):
        print(
            "nvidia-smi was not found; run this script on the Windows/WSL GPU host.",
            file=sys.stderr,
        )
        return 2

    if args.require_ollama_model:
        if not shutil.which("ollama"):
            print(
                "ollama CLI was not found; load the requested model before measuring.",
                file=sys.stderr,
            )
            return 2
        try:
            loaded_models = query(["ollama", "ps"])
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"Unable to query Ollama: {exc}", file=sys.stderr)
            return 2
        if args.require_ollama_model.lower() not in loaded_models.lower():
            print(
                f"Required Ollama model '{args.require_ollama_model}' is not loaded. "
                "Run a notes/Q&A request first, then retry.",
                file=sys.stderr,
            )
            return 2

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "sampled_at_utc",
                "gpu_index",
                "memory_total_mib",
                "memory_used_mib",
                "memory_free_mib",
                "gpu_utilization_percent",
                "compute_processes",
            ],
        )
        writer.writeheader()
        deadline = time.monotonic() + args.duration_seconds
        while time.monotonic() < deadline:
            try:
                gpu = query(
                    [
                        "nvidia-smi",
                        f"--id={args.gpu_index}",
                        "--query-gpu=memory.total,memory.used,memory.free,utilization.gpu",
                        "--format=csv,noheader,nounits",
                    ]
                ).splitlines()[0]
                process_list = query(
                    [
                        "nvidia-smi",
                        f"--id={args.gpu_index}",
                        "--query-compute-apps=pid,process_name,used_memory",
                        "--format=csv,noheader,nounits",
                    ]
                )
            except (subprocess.SubprocessError, OSError, IndexError) as exc:
                print(f"GPU sampling failed: {exc}", file=sys.stderr)
                return 1

            try:
                total, used, free, utilization = parse_gpu_metrics(gpu)
            except ValueError as exc:
                print(f"GPU metrics parsing failed: {exc}", file=sys.stderr)
                return 1
            writer.writerow(
                {
                    "sampled_at_utc": datetime.now(UTC).isoformat(),
                    "gpu_index": args.gpu_index,
                    "memory_total_mib": total,
                    "memory_used_mib": used,
                    "memory_free_mib": free,
                    "gpu_utilization_percent": utilization,
                    "compute_processes": process_list.replace("\n", " | "),
                }
            )
            output.flush()
            time.sleep(args.interval_seconds)

    print(f"GPU memory samples written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

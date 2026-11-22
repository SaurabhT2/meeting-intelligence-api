"""Startup environment validation for Faster-Whisper and CTranslate2."""

from __future__ import annotations

import platform
import shutil
import subprocess
from dataclasses import dataclass, field


@dataclass
class EnvironmentReport:
    """Snapshot of the runtime environment, gathered once at startup."""

    python_version: str
    ffmpeg_found: bool
    ffprobe_found: bool
    cuda_detected: bool
    gpu_name: str | None
    vram_mb: int | None
    faster_whisper_version: str | None
    ctranslate2_version: str | None
    warnings: list[str] = field(default_factory=list)
    fatal_errors: list[str] = field(default_factory=list)

    @property
    def is_fatal(self) -> bool:
        """Whether any non-recoverable problem was found."""
        return len(self.fatal_errors) > 0


def _check_ffmpeg() -> tuple[bool, bool]:
    return shutil.which("ffmpeg") is not None, shutil.which("ffprobe") is not None


def _check_backend_libs() -> tuple[str | None, str | None, list[str]]:
    fatal: list[str] = []
    fw_version = None
    ct2_version = None

    try:
        import faster_whisper

        fw_version = getattr(faster_whisper, "__version__", "unknown")
    except ImportError:
        fatal.append("faster-whisper is not installed.")

    try:
        import ctranslate2

        ct2_version = getattr(ctranslate2, "__version__", "unknown")
    except ImportError:
        fatal.append("ctranslate2 is not installed.")

    return fw_version, ct2_version, fatal


def _check_cuda() -> tuple[bool, str | None, int | None, list[str]]:
    warnings: list[str] = []
    cuda_detected = False
    gpu_name = None
    vram_mb = None

    try:
        import ctranslate2

        cuda_detected = ctranslate2.get_cuda_device_count() > 0
    except Exception as exc:
        warnings.append(f"Could not query CUDA devices via CTranslate2: {exc}")

    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        line = result.stdout.strip().splitlines()[0]
        name_part, vram_part = (part.strip() for part in line.split(","))
        gpu_name = name_part
        vram_mb = int(float(vram_part))
    except Exception as exc:
        if cuda_detected:
            warnings.append(f"nvidia-smi query failed despite CUDA being detected: {exc}")

    return cuda_detected, gpu_name, vram_mb, warnings


def run_environment_check(requested_device: str) -> EnvironmentReport:
    """Gather startup diagnostics; explicit CUDA requests fail closed."""
    python_version = platform.python_version()
    ffmpeg_found, ffprobe_found = _check_ffmpeg()
    fw_version, ct2_version, backend_fatal = _check_backend_libs()
    cuda_detected, gpu_name, vram_mb, cuda_warnings = _check_cuda()

    warnings = list(cuda_warnings)
    fatal_errors = list(backend_fatal)
    if not ffmpeg_found or not ffprobe_found:
        warnings.append(
            "FFmpeg/ffprobe not found on PATH; duration metadata may be unavailable."
        )
    if requested_device == "cuda" and not cuda_detected and not backend_fatal:
        fatal_errors.append(
            "CUDA was explicitly requested but no CUDA-capable GPU was detected. "
            "Check nvidia-smi, the NVIDIA WSL driver and CUDA 12/cuDNN 9 libraries."
        )

    return EnvironmentReport(
        python_version=python_version,
        ffmpeg_found=ffmpeg_found,
        ffprobe_found=ffprobe_found,
        cuda_detected=cuda_detected,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
        faster_whisper_version=fw_version,
        ctranslate2_version=ct2_version,
        warnings=warnings,
        fatal_errors=fatal_errors,
    )


def print_environment_summary(
    report: EnvironmentReport,
    model: str,
    device_used: str,
) -> None:
    print("=" * 50)
    print("Interview Transcriber")
    print("=" * 50)
    print("Backend      : Faster-Whisper")
    print(f"Model        : {model}")
    print(f"Device       : {device_used.upper()}")

    if device_used == "cuda":
        print(f"GPU          : {report.gpu_name or 'Unknown NVIDIA GPU'}")
        print("CUDA         : Detected")
        if report.vram_mb:
            print(f"VRAM         : {report.vram_mb} MB")
    else:
        print(f"CUDA         : {'Detected (not used)' if report.cuda_detected else 'Not detected'}")

    print(f"FFmpeg       : {'Found' if report.ffmpeg_found else 'Not found'}")
    print(f"Python       : {report.python_version}")
    print(f"faster-whisper: {report.faster_whisper_version or 'unknown'}")
    print(f"CTranslate2  : {report.ctranslate2_version or 'unknown'}")
    print("-" * 50)


def format_fatal_diagnostic(report: EnvironmentReport) -> str:
    lines = ["Environment validation failed — cannot proceed:", ""]
    lines.extend(f"  - {error}" for error in report.fatal_errors)
    return "\n".join(lines)

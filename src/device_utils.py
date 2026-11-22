"""Device/compute-type resolution built on the startup environment check."""

from __future__ import annotations

from dataclasses import dataclass

from src.environment_check import EnvironmentReport


@dataclass(frozen=True)
class DeviceInfo:
    """Resolved compute device configuration."""

    device: str
    compute_type: str
    gpu_name: str | None
    vram_mb: int | None
    was_auto_fallback: bool = False


def resolve_device(
    requested_device: str,
    requested_compute_type: str | None,
    report: EnvironmentReport,
) -> DeviceInfo:
    """Resolve device and compute type using the environment report."""
    if requested_device == "cpu":
        device = "cpu"
    elif requested_device == "cuda":
        device = "cuda"
    else:
        device = "cuda" if report.cuda_detected else "cpu"

    if device == "cuda":
        compute_type = requested_compute_type or "float16"
        gpu_name = report.gpu_name or "NVIDIA GPU (name unavailable)"
        vram_mb = report.vram_mb
    else:
        compute_type = requested_compute_type or "int8"
        gpu_name = None
        vram_mb = None

    return DeviceInfo(
        device=device,
        compute_type=compute_type,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
    )


def as_cpu_fallback(original: DeviceInfo, compute_type: str | None = None) -> DeviceInfo:
    """Build a CPU DeviceInfo after an explicit CUDA initialization failure."""
    return DeviceInfo(
        device="cpu",
        compute_type=compute_type or "int8",
        gpu_name=None,
        vram_mb=None,
        was_auto_fallback=True,
    )

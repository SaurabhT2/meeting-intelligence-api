from __future__ import annotations

from urllib.parse import quote

import httpx

from app.core.config import get_settings


def validate_configuration(settings: object) -> None:
    supabase_url = getattr(settings, "supabase_url", None)
    service_key = getattr(settings, "supabase_service_role_key", None)
    device = getattr(settings, "whisper_device", None)
    compute_type = getattr(settings, "whisper_compute_type", None)

    if not supabase_url or not service_key:
        raise RuntimeError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be configured for the GPU worker."
        )
    if device != "cuda":
        raise RuntimeError(
            "This startup profile expects WHISPER_DEVICE=cuda. "
            "Use the RTX 3070 worker profile rather than a CPU-only configuration."
        )
    if not compute_type:
        raise RuntimeError("WHISPER_COMPUTE_TYPE must be configured.")


def validate_cuda(compute_type: str) -> tuple[int, list[str]]:
    try:
        import ctranslate2
    except ImportError as exc:
        raise RuntimeError(
            "CTranslate2 is not installed. Install the API project with the [gpu] extra."
        ) from exc

    try:
        device_count = int(ctranslate2.get_cuda_device_count())
        if device_count < 1:
            raise RuntimeError(
                "CTranslate2 cannot see a CUDA GPU. Check NVIDIA driver/WSL2 GPU support "
                "and the CUDA 12/cuDNN 9 runtime libraries."
            )
        supported = sorted(ctranslate2.get_supported_compute_types("cuda"))
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(
            "CTranslate2 CUDA initialization failed. Check the CUDA 12/cuDNN 9 libraries."
        ) from exc

    if compute_type not in supported:
        raise RuntimeError(
            f"Compute type '{compute_type}' is not supported by this GPU runtime. "
            f"Supported types: {', '.join(supported)}."
        )
    return device_count, supported


def validate_supabase(supabase_url: str, service_key: str, bucket: str) -> None:
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    with httpx.Client(
        base_url=f"{supabase_url.rstrip('/')}/rest/v1",
        headers=headers,
        timeout=20.0,
    ) as client:
        response = client.get(
            "transcription_jobs",
            params={"select": "id", "limit": "1"},
        )
        response.raise_for_status()

    with httpx.Client(
        base_url=f"{supabase_url.rstrip('/')}/storage/v1",
        headers=headers,
        timeout=20.0,
    ) as client:
        response = client.get(f"bucket/{quote(bucket, safe='')}")
        response.raise_for_status()
        bucket_info = response.json()

    if bucket_info.get("public") is True:
        raise RuntimeError(f"Storage bucket '{bucket}' must remain private.")


def main() -> None:
    settings = get_settings()
    validate_configuration(settings)
    device_count, supported = validate_cuda(settings.whisper_compute_type)
    validate_supabase(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )
    print("Whisper GPU worker preflight passed.")
    print(f"CUDA devices visible to CTranslate2: {device_count}")
    print(f"Supported compute types: {', '.join(supported)}")
    print(f"Supabase project reachable; private bucket '{settings.audio_storage_bucket}' verified.")
    print("Secrets are not displayed.")


if __name__ == "__main__":
    main()

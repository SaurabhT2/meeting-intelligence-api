from types import SimpleNamespace

import pytest

from app.worker import preflight


def test_preflight_requires_server_side_supabase_credentials() -> None:
    settings = SimpleNamespace(
        supabase_url="https://project.supabase.co",
        supabase_service_role_key=None,
        whisper_device="cuda",
        whisper_compute_type="int8_float16",
    )

    with pytest.raises(RuntimeError, match="SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY"):
        preflight.validate_configuration(settings)


def test_preflight_requires_cuda_profile_for_rtx_worker() -> None:
    settings = SimpleNamespace(
        supabase_url="https://project.supabase.co",
        supabase_service_role_key="server-secret",
        whisper_device="cpu",
        whisper_compute_type="int8_float16",
    )

    with pytest.raises(RuntimeError, match="WHISPER_DEVICE=cuda"):
        preflight.validate_configuration(settings)


def test_preflight_rejects_unsupported_compute_type(monkeypatch) -> None:
    class FakeCTranslate2:
        @staticmethod
        def get_cuda_device_count() -> int:
            return 1

        @staticmethod
        def get_supported_compute_types(device: str) -> set[str]:
            assert device == "cuda"
            return {"float16", "int8"}

    monkeypatch.setitem(__import__("sys").modules, "ctranslate2", FakeCTranslate2)

    with pytest.raises(RuntimeError, match="not supported"):
        preflight.validate_cuda("int8_float16")

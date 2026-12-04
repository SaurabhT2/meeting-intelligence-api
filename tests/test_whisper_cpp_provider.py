import json
from pathlib import Path

import pytest

from app.providers import whisper_cpp
from app.providers.registry import ProviderRegistry
from app.providers.whisper_cpp import WhisperCppProvider
from app.worker.processor import ProcessingError


def test_whisper_cpp_provider_runs_locally_and_normalizes_json(monkeypatch, tmp_path):
    binary = tmp_path / "whisper-cli"
    model = tmp_path / "ggml-base.bin"
    audio = tmp_path / "meeting.wav"
    model.write_bytes(b"model")
    audio.write_bytes(b"audio")
    monkeypatch.setattr(whisper_cpp.shutil, "which", lambda _name: str(binary))
    calls = {}

    def fake_run(command, **kwargs):
        calls["command"] = command
        calls["kwargs"] = kwargs
        output_prefix = Path(command[command.index("-of") + 1])
        output_prefix.with_suffix(".json").write_text(
            json.dumps(
                {
                    "result": {"language": "hi", "language_probability": 0.91},
                    "transcription": [
                        {
                            "offsets": {"from": 250, "to": 1750},
                            "text": " नमस्ते दुनिया ",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    monkeypatch.setattr(whisper_cpp.subprocess, "run", fake_run)
    provider = WhisperCppProvider(str(binary), str(model), threads=2)
    registry = ProviderRegistry()
    registry.register(provider)

    result = registry.get(provider.provider_id).transcribe(audio)

    assert provider.capabilities.available is True
    assert provider.capabilities.execution_location == "local"
    assert calls["command"][0] == str(binary)
    assert "-l" not in calls["command"]
    assert result["language"] == "hi"
    assert result["language_probability"] == 0.91
    assert result["segments"] == [{"start": 0.25, "end": 1.75, "text": "नमस्ते दुनिया", "words": []}]
    assert result["text"] == "नमस्ते दुनिया"


def test_whisper_cpp_provider_passes_explicit_language_and_prompt(monkeypatch, tmp_path):
    binary = tmp_path / "whisper-cli"
    model = tmp_path / "ggml-base.bin"
    audio = tmp_path / "meeting.wav"
    model.write_bytes(b"model")
    audio.write_bytes(b"audio")
    monkeypatch.setattr(whisper_cpp.shutil, "which", lambda _name: str(binary))

    calls = {}

    def fake_run(command, **kwargs):
        calls["command"] = command
        output_prefix = Path(command[command.index("-of") + 1])
        output_prefix.with_suffix(".json").write_text(
            json.dumps({"transcription": [], "result": {"language": "mr"}}),
            encoding="utf-8",
        )

    monkeypatch.setattr(whisper_cpp.subprocess, "run", fake_run)
    provider = WhisperCppProvider(str(binary), str(model))
    provider.transcribe(audio, language="mr", initial_prompt="मराठी")

    # The command is passed as an argument vector; shell interpolation is never used.
    assert calls["command"][calls["command"].index("-l") + 1] == "mr"
    assert calls["command"][calls["command"].index("-p") + 1] == "मराठी"
    assert provider.capabilities.supports_transcription is True


def test_whisper_cpp_provider_rejects_missing_model(monkeypatch, tmp_path):
    binary = tmp_path / "whisper-cli"
    audio = tmp_path / "meeting.wav"
    audio.write_bytes(b"audio")
    monkeypatch.setattr(whisper_cpp.shutil, "which", lambda _name: str(binary))
    provider = WhisperCppProvider(str(binary), str(tmp_path / "missing.bin"))

    with pytest.raises(ProcessingError, match="WHISPER_CPP_MODEL_NOT_FOUND"):
        provider.transcribe(audio)

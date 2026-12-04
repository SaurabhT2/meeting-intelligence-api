from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.jobs.supabase_repository import ClaimedJob
from app.schemas.transcription import TranscriptionJob, TranscriptionSource, TranscriptionStatus
from app.worker import faster_whisper
from app.worker.processor import ProcessingError


class FakeStorage:
    def download(self, object_path: str, destination: Path) -> None:
        destination.write_bytes(b"fake media")


class FakeEngine:
    device_info = SimpleNamespace(
        device="cuda",
        compute_type="int8_float16",
        gpu_name="NVIDIA GeForce RTX 3070",
    )

    def transcribe_stream(
        self,
        audio_path,
        language,
        beam_size,
        use_vad,
        initial_prompt=None,
        word_timestamps=False,
    ):
        assert audio_path.suffix == ".mp4"
        assert language == "en"
        assert beam_size == 5
        assert use_vad is True
        assert initial_prompt == "Navkarbytes, Samanvay"
        assert word_timestamps is True
        segments = iter(
            [
                SimpleNamespace(
                    start=0.0,
                    end=2.5,
                    text="Existing engine",
                    words=[
                        SimpleNamespace(
                            start=0.0,
                            end=0.5,
                            word="Existing",
                            probability=0.99,
                        )
                    ],
                ),
                SimpleNamespace(start=2.5, end=4.0, text="is being reused.", words=[]),
            ]
        )
        info = SimpleNamespace(detected_language="en", language_confidence=0.98)
        return segments, info


def make_claimed(path: str = "owner/audio.mp4") -> ClaimedJob:
    now = datetime.now(UTC)
    job = TranscriptionJob(
        job_id="job-existing-engine",
        status=TranscriptionStatus.PROCESSING,
        source=TranscriptionSource.WEB_UPLOAD,
        created_at=now,
        updated_at=now,
        language="en",
        requested_model="medium",
        initial_prompt="Navkarbytes, Samanvay",
    )
    return ClaimedJob(
        job=job,
        owner_id="00000000-0000-0000-0000-000000000001",
        audio_object_path=path,
        attempt_count=1,
        max_attempts=3,
    )


def test_queue_processor_uses_existing_transcription_engine(monkeypatch):
    calls = {}

    def environment_check(device):
        calls["environment_device"] = device
        return SimpleNamespace(is_fatal=False, cuda_detected=True)

    def device_resolver(device, compute_type, report):
        calls["resolved"] = (device, compute_type, report)
        return FakeEngine.device_info

    def engine_factory(model_size, device_info):
        calls["engine"] = (model_size, device_info)
        return FakeEngine()

    monkeypatch.setattr(faster_whisper, "run_environment_check", environment_check)
    monkeypatch.setattr(faster_whisper, "resolve_device", device_resolver)
    monkeypatch.setattr(faster_whisper, "TranscriptionEngine", engine_factory)
    monkeypatch.setattr(faster_whisper, "probe_duration_seconds", lambda path: 4.0)
    monkeypatch.setattr(faster_whisper, "get_backend_versions", lambda: ("1.2.0", "4.5.0"))

    processor = faster_whisper.FasterWhisperProcessor(
        storage=FakeStorage(),
        model_size="medium",
        device="cuda",
        compute_type="int8_float16",
    )
    result = processor.process(make_claimed())

    assert calls["environment_device"] == "cuda"
    assert calls["engine"][0] == "medium"
    assert result["text"] == "Existing engine is being reused."
    assert result["language"] == "en"
    assert result["language_probability"] == 0.98
    assert result["duration_seconds"] == 4.0
    assert result["device"] == "cuda"
    assert result["gpu_name"] == "NVIDIA GeForce RTX 3070"
    assert result["faster_whisper_version"] == "1.2.0"
    assert result["segments"][0]["start"] == 0.0
    assert result["segments"][0]["words"][0]["word"] == "Existing"
    assert result["segments"][0]["words"][0]["probability"] == 0.99


def test_queue_processor_rejects_unsupported_media_extension():
    processor = faster_whisper.FasterWhisperProcessor(
        storage=FakeStorage(),
        model_size="medium",
        device="cuda",
        compute_type="int8_float16",
    )
    with pytest.raises(ProcessingError, match="UNSUPPORTED_AUDIO_FILE"):
        processor.process(make_claimed("owner/audio.exe"))


@pytest.mark.parametrize("detected_language", ["hi", "mr", "en"])
def test_unset_language_uses_engine_auto_detection(monkeypatch, detected_language):
    calls = {}

    class AutoDetectEngine:
        device_info = FakeEngine.device_info

        def transcribe_stream(
            self,
            audio_path,
            language,
            beam_size,
            use_vad,
            initial_prompt=None,
            word_timestamps=False,
        ):
            calls["language"] = language
            assert language is None
            return iter([SimpleNamespace(start=0.0, end=1.0, text="sample", words=[])]), (
                SimpleNamespace(detected_language=detected_language, language_confidence=0.93)
            )

    monkeypatch.setattr(
        faster_whisper,
        "run_environment_check",
        lambda _device: SimpleNamespace(is_fatal=False, cuda_detected=True),
    )
    monkeypatch.setattr(faster_whisper, "resolve_device", lambda *_args: FakeEngine.device_info)
    monkeypatch.setattr(faster_whisper, "TranscriptionEngine", lambda *_args: AutoDetectEngine())
    monkeypatch.setattr(faster_whisper, "probe_duration_seconds", lambda _path: 1.0)
    monkeypatch.setattr(faster_whisper, "get_backend_versions", lambda: ("test", "test"))
    claimed = make_claimed()
    claimed = ClaimedJob(
        job=claimed.job.model_copy(update={"language": None}),
        owner_id=claimed.owner_id,
        audio_object_path=claimed.audio_object_path,
        attempt_count=claimed.attempt_count,
        max_attempts=claimed.max_attempts,
    )
    processor = faster_whisper.FasterWhisperProcessor(
        storage=FakeStorage(),
        model_size="medium",
        device="cuda",
        compute_type="int8_float16",
        default_language=None,
    )

    result = processor.process(claimed)

    assert calls["language"] is None
    assert result["language"] == detected_language
    assert result["language_probability"] == 0.93

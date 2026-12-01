from app.api import v1
from app.core.config import Settings


def test_feature_flags_disable_optional_workers_without_inference_endpoint(monkeypatch):
    monkeypatch.setattr(
        v1,
        "get_settings",
        lambda: Settings(
            meeting_notes_base_url=None,
            feature_live_transcription_enabled=False,
            feature_shared_gpu_transcription_enabled=True,
            feature_meeting_notes_enabled=True,
            feature_meeting_assistant_enabled=True,
            feature_cloud_inference_enabled=False,
        ),
    )

    response = v1.feature_flags()

    assert response.live_transcription is False
    assert response.shared_gpu_transcription is True
    assert response.meeting_notes is False
    assert response.meeting_assistant is False
    assert response.cloud_inference is False


def test_feature_flags_require_explicit_cloud_enablement_and_assistant_owner(monkeypatch):
    monkeypatch.setattr(
        v1,
        "get_settings",
        lambda: Settings(
            meeting_notes_base_url="http://127.0.0.1:11434",
            meeting_assistant_owner_id="00000000-0000-0000-0000-000000000001",
            feature_meeting_assistant_enabled=True,
            feature_cloud_inference_enabled=False,
        ),
    )

    response = v1.feature_flags()

    assert response.meeting_notes is True
    assert response.meeting_assistant is True
    assert response.cloud_inference is False



def test_feature_flags_default_to_disabled(monkeypatch):
    monkeypatch.setattr(v1, "get_settings", lambda: Settings())

    response = v1.feature_flags()

    assert response.live_transcription is False
    assert response.shared_gpu_transcription is False
    assert response.meeting_notes is False
    assert response.meeting_assistant is False
    assert response.cloud_inference is False

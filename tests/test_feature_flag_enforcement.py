from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app.api.dependencies as api_dependencies
from app.api.dependencies import get_current_account, require_feature_enabled
from app.core.config import Settings
from app.main import app
from app.schemas.account import AuthenticatedAccount


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    settings = Settings(
        _env_file=None,
        feature_shared_gpu_transcription_enabled=False,
        feature_meeting_notes_enabled=False,
        feature_meeting_assistant_enabled=False,
    )
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id="feature-flag-owner",
        role="authenticated",
        email="feature-flag-owner@example.test",
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def _assert_feature_disabled(response) -> None:
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


def _transcription_payload() -> dict[str, str]:
    return {
        "filename": "meeting.wav",
        "content_type": "audio/wav",
        "source": "web_upload",
        "language": "en",
        "model": "large-v3",
    }


def test_disabled_shared_gpu_flag_blocks_new_upload_session(client: TestClient) -> None:
    response = client.post(
        "/api/v1/transcriptions/upload",
        json=_transcription_payload(),
    )

    _assert_feature_disabled(response)


def test_disabled_shared_gpu_flag_blocks_direct_transcription_job(client: TestClient) -> None:
    response = client.post(
        "/api/v1/transcriptions",
        json=_transcription_payload(),
    )

    _assert_feature_disabled(response)


def test_disabled_meeting_notes_flag_blocks_generation(client: TestClient) -> None:
    response = client.post(
        "/api/v1/meetings/11111111-1111-4111-8111-111111111111/notes",
        json={"regenerate": True},
    )

    _assert_feature_disabled(response)


def test_removed_sync_meeting_assistant_route_is_not_registered(client: TestClient) -> None:
    response = client.post(
        "/api/v1/assistant/meetings/11111111-1111-4111-8111-111111111111/ask",
        json={"question": "What decision was made?"},
    )

    assert response.status_code == 404


def test_disabled_meeting_assistant_flag_blocks_async_job(client: TestClient) -> None:
    response = client.post(
        "/api/v1/assistant/jobs",
        json={
            "question": "What decision was made?",
            "meeting_id": "11111111-1111-4111-8111-111111111111",
        },
    )

    _assert_feature_disabled(response)


def test_enabled_flags_require_their_inference_dependencies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        feature_shared_gpu_transcription_enabled=True,
        feature_meeting_notes_enabled=True,
        feature_meeting_assistant_enabled=True,
        meeting_notes_base_url="http://127.0.0.1:11434",
    )
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)

    require_feature_enabled("shared_gpu_transcription")
    require_feature_enabled("meeting_notes")
    require_feature_enabled("meeting_assistant")


def test_meeting_assistant_is_enabled_without_direct_model_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        feature_meeting_assistant_enabled=True,
        meeting_notes_base_url=None,
    )
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)

    require_feature_enabled("meeting_assistant")


def test_meeting_notes_fail_closed_without_local_model_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        feature_meeting_notes_enabled=True,
        feature_meeting_assistant_enabled=True,
        meeting_notes_base_url=None,
    )
    monkeypatch.setattr(api_dependencies, "get_settings", lambda: settings)

    with pytest.raises(HTTPException) as error:
        require_feature_enabled("meeting_notes")

    assert error.value.status_code == 403
    assert error.value.detail["code"] == "FEATURE_DISABLED"

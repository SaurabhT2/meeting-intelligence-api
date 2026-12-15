import pytest
from pydantic import ValidationError

from app.meeting_capture.contracts import (
    ArtifactType,
    ExternalMeetingIdentity,
    MeetingCaptureProvider,
    NormalizedMeetingArtifact,
    canonical_meeting_key,
)
from app.meeting_capture.registry import MeetingCaptureRegistry


def _identity(**overrides) -> ExternalMeetingIdentity:
    values = {
        "owner_id": "owner-1",
        "provider": MeetingCaptureProvider.GOOGLE_MEET,
        "provider_account_id": "google-account-1",
        "provider_meeting_id": "conference-123",
        "provider_occurrence_id": "occurrence-1",
    }
    values.update(overrides)
    return ExternalMeetingIdentity(**values)


def test_canonical_key_is_stable_for_same_provider_identity() -> None:
    assert canonical_meeting_key(_identity()) == canonical_meeting_key(_identity())


def test_canonical_key_is_owner_scoped() -> None:
    assert canonical_meeting_key(_identity(owner_id="owner-1")) != canonical_meeting_key(
        _identity(owner_id="owner-2")
    )


def test_canonical_key_separates_provider_accounts_and_occurrences() -> None:
    base = canonical_meeting_key(_identity())
    assert base != canonical_meeting_key(_identity(provider_account_id="google-account-2"))
    assert base != canonical_meeting_key(_identity(provider_occurrence_id="occurrence-2"))
    assert base != canonical_meeting_key(_identity(provider=MeetingCaptureProvider.MICROSOFT_TEAMS))


def test_artifact_rejects_invalid_content_hash() -> None:
    with pytest.raises(ValidationError):
        NormalizedMeetingArtifact(
            identity=_identity(),
            artifact_type=ArtifactType.TRANSCRIPT,
            provider_artifact_id="transcript-1",
            content_sha256="not-a-sha256",
        )


def test_registry_lists_all_capture_platforms_as_not_configured() -> None:
    registry = MeetingCaptureRegistry()
    capabilities = registry.capabilities()
    assert {item.provider for item in capabilities} == set(MeetingCaptureProvider)
    assert all(item.readiness.value == "not_configured" for item in capabilities)
    assert all(not item.zero_cost_path_verified for item in capabilities)


def test_capture_registry_is_separate_from_inference_registry() -> None:
    from app.providers.registry import ProviderRegistry

    assert not isinstance(MeetingCaptureRegistry(), ProviderRegistry)



def test_google_meet_registry_advertises_transcripts_only_when_oauth_is_configured() -> None:
    registry = MeetingCaptureRegistry(google_meet_oauth_configured=True)
    capabilities = {
        item.provider: item for item in registry.capabilities()
    }
    google_meet = capabilities[MeetingCaptureProvider.GOOGLE_MEET]

    assert google_meet.readiness.value == "artifacts_available"
    assert google_meet.available_artifacts == (ArtifactType.TRANSCRIPT,)
    assert google_meet.zero_cost_path_verified is False

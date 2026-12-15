from app.meeting_capture.contracts import (
    ArtifactType,
    CaptureMode,
    MeetingCaptureCapabilities,
    MeetingCaptureProvider,
    ProviderReadiness,
)


class MeetingCaptureRegistry:
    """Registry for external meeting-platform adapters; separate from inference providers."""

    def __init__(self, *, google_meet_oauth_configured: bool = False) -> None:
        google_meet_readiness = (
            ProviderReadiness.ARTIFACTS_AVAILABLE
            if google_meet_oauth_configured
            else ProviderReadiness.NOT_CONFIGURED
        )
        self._capabilities: dict[MeetingCaptureProvider, MeetingCaptureCapabilities] = {
            MeetingCaptureProvider.GOOGLE_MEET: MeetingCaptureCapabilities(
                provider=MeetingCaptureProvider.GOOGLE_MEET,
                display_name="Google Meet",
                readiness=google_meet_readiness,
                supported_modes=(CaptureMode.POST_MEETING_ARTIFACTS,),
                available_artifacts=(
                    (ArtifactType.TRANSCRIPT,) if google_meet_oauth_configured else ()
                ),
                oauth_required=True,
                admin_consent_may_be_required=True,
                notes=(
                    "Organizer-only coverage: Google Meet conferenceRecords.list returns "
                    "conferences where the authenticated user was the meeting organizer, "
                    "not every conference they attended. Structured transcript entries "
                    "are available for 30 days after a conference ends. OAuth app "
                    "configuration is required before connecting an account. Drive "
                    "recording downloads and live media remain disabled."
                ),
            ),
            MeetingCaptureProvider.MICROSOFT_TEAMS: MeetingCaptureCapabilities(
                provider=MeetingCaptureProvider.MICROSOFT_TEAMS,
                display_name="Microsoft Teams",
                readiness=ProviderReadiness.NOT_CONFIGURED,
                supported_modes=(CaptureMode.POST_MEETING_ARTIFACTS,),
                oauth_required=True,
                admin_consent_may_be_required=True,
                notes=(
                    "Graph meeting artifact adapter is not implemented. "
                    "Availability depends on tenant policy and permissions."
                ),
            ),
            MeetingCaptureProvider.ZOOM: MeetingCaptureCapabilities(
                provider=MeetingCaptureProvider.ZOOM,
                display_name="Zoom",
                readiness=ProviderReadiness.NOT_CONFIGURED,
                supported_modes=(CaptureMode.POST_MEETING_ARTIFACTS,),
                oauth_required=True,
                admin_consent_may_be_required=False,
                notes=(
                    "Zoom artifact adapter is not implemented. "
                    "Live media is not enabled or represented as available."
                ),
            ),
        }

    def capabilities(self) -> list[MeetingCaptureCapabilities]:
        return list(self._capabilities.values())

    def get(self, provider: MeetingCaptureProvider) -> MeetingCaptureCapabilities | None:
        return self._capabilities.get(provider)

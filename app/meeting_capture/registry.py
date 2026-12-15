from app.meeting_capture.contracts import (
    CaptureMode,
    MeetingCaptureCapabilities,
    MeetingCaptureProvider,
    ProviderReadiness,
)


class MeetingCaptureRegistry:
    """Registry for external meeting-platform adapters; separate from inference providers."""

    def __init__(self) -> None:
        self._capabilities: dict[MeetingCaptureProvider, MeetingCaptureCapabilities] = {
            MeetingCaptureProvider.GOOGLE_MEET: MeetingCaptureCapabilities(
                provider=MeetingCaptureProvider.GOOGLE_MEET,
                display_name="Google Meet",
                readiness=ProviderReadiness.NOT_CONFIGURED,
                supported_modes=(CaptureMode.POST_MEETING_ARTIFACTS,),
                oauth_required=True,
                admin_consent_may_be_required=True,
                notes=(
                    "Meet REST adapter and OAuth verification are not implemented. "
                    "Restricted Drive artifact access is a separate approval gate. "
                    "Live media is not advertised."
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

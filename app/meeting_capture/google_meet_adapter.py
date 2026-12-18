import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.meeting_capture.contracts import (
    ArtifactType,
    CaptureMode,
    ExternalMeetingIdentity,
    MeetingCaptureCapabilities,
    MeetingCaptureProvider,
    NormalizedMeetingArtifact,
    ProviderReadiness,
)

MEET_API_BASE_URL = "https://meet.googleapis.com/v2"
_MEET_CODE_PATTERN = re.compile(r"^[A-Za-z0-9-]{3,128}$")


def _rfc3339(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Google Meet time filters must be timezone-aware.")
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GoogleMeetAdapter:
    """Read-only Google Meet REST adapter; MI persistence remains outside this class."""

    def __init__(
        self,
        *,
        owner_id: str,
        provider_account_id: str,
        access_token: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not owner_id or not provider_account_id or not access_token:
            raise ValueError("Owner, Google account and access token are required.")
        self.owner_id = owner_id
        self.provider_account_id = provider_account_id
        self._client = client or httpx.AsyncClient(
            base_url=MEET_API_BASE_URL,
            timeout=30.0,
        )
        self._client.headers.update({"Authorization": f"Bearer {access_token}"})

    @property
    def capabilities(self) -> MeetingCaptureCapabilities:
        return MeetingCaptureCapabilities(
            provider=MeetingCaptureProvider.GOOGLE_MEET,
            display_name="Google Meet",
            readiness=ProviderReadiness.ARTIFACTS_AVAILABLE,
            supported_modes=(CaptureMode.POST_MEETING_ARTIFACTS,),
            available_artifacts=(ArtifactType.TRANSCRIPT,),
            oauth_required=True,
            user_action_required=True,
            zero_cost_path_verified=False,
            notes=(
                "Organizer-only conference discovery; this API does not list every "
                "meeting the user attended. Structured transcript entries are available "
                "for 30 days after a conference ends. Recording downloads and live media "
                "are not enabled."
            ),
        )

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.get(path, params=params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Google Meet returned an invalid response.")
        return payload

    async def get_space_by_meeting_code(self, meeting_code: str) -> dict[str, Any]:
        """Resolve a Calendar Meet link alias to its canonical server space resource.

        The meeting code is an alias and must not be persisted as the durable identity.
        """
        if not _MEET_CODE_PATTERN.fullmatch(meeting_code):
            raise ValueError("Invalid Google Meet meeting code.")
        payload = await self._get(f"spaces/{quote(meeting_code, safe='')}", {})
        resource_name = payload.get("name")
        if not isinstance(resource_name, str) or not re.fullmatch(
            r"spaces/[A-Za-z0-9_-]+", resource_name
        ):
            raise ValueError("Google Meet did not return a canonical space resource.")
        return payload

    async def list_meetings(
        self,
        *,
        provider_account_id: str,
        time_min: datetime,
        time_max: datetime,
        page_token: str | None = None,
    ) -> tuple[list[ExternalMeetingIdentity], str | None]:
        if provider_account_id != self.provider_account_id:
            raise PermissionError("Google Meet account does not match this adapter.")
        if time_min >= time_max:
            raise ValueError("time_min must be earlier than time_max.")

        filter_value = f'start_time>="{_rfc3339(time_min)}" AND start_time<="{_rfc3339(time_max)}"'
        params: dict[str, Any] = {"filter": filter_value, "pageSize": 100}
        if page_token:
            params["pageToken"] = page_token

        payload = await self._get("conferenceRecords", params)
        identities = []
        for record in payload.get("conferenceRecords", []):
            resource_name = record.get("name")
            if not isinstance(resource_name, str) or not resource_name.startswith(
                "conferenceRecords/"
            ):
                continue
            identities.append(
                ExternalMeetingIdentity(
                    owner_id=self.owner_id,
                    provider=MeetingCaptureProvider.GOOGLE_MEET,
                    provider_account_id=self.provider_account_id,
                    provider_meeting_id=resource_name,
                    started_at=_parse_datetime(record.get("startTime")),
                    ended_at=_parse_datetime(record.get("endTime")),
                    provider_timezone="UTC",
                )
            )
        return identities, payload.get("nextPageToken")

    async def get_signed_in_user_id(self, *, conference_record_name: str) -> str:
        """Resolve the authenticated Google user from a Meet conference participant."""
        if not conference_record_name.startswith("conferenceRecords/"):
            raise ValueError("Invalid Google Meet conference record resource.")
        resource_path = quote(conference_record_name, safe="/")
        page_token: str | None = None
        page_count = 0
        while True:
            page_count += 1
            if page_count > 100:
                raise RuntimeError("Google Meet participant listing exceeded the safe page limit.")
            params: dict[str, Any] = {"pageSize": 250}
            if page_token:
                params["pageToken"] = page_token
            payload = await self._get(f"{resource_path}/participants", params)
            for participant in payload.get("participants", []):
                signed_in = participant.get("signedinUser")
                user = signed_in.get("user") if isinstance(signed_in, dict) else None
                if isinstance(user, str) and re.fullmatch(r"users/[0-9]+", user):
                    return user.removeprefix("users/")
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        raise LookupError(
            "No signed-in Google Meet participant was available to identify the account."
        )

    async def list_artifacts(
        self,
        *,
        identity: ExternalMeetingIdentity,
    ) -> list[NormalizedMeetingArtifact]:
        self._validate_identity(identity)
        conference_path = quote(identity.provider_meeting_id, safe="/")
        artifacts: list[NormalizedMeetingArtifact] = []
        page_token: str | None = None

        page_count = 0
        while True:
            page_count += 1
            if page_count > 500:
                raise RuntimeError("Google Meet transcript listing exceeded the safe page limit.")
            params: dict[str, Any] = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            payload = await self._get(f"{conference_path}/transcripts", params)
            for transcript in payload.get("transcripts", []):
                resource_name = transcript.get("name")
                if not isinstance(resource_name, str) or not resource_name.startswith(
                    f"{identity.provider_meeting_id}/transcripts/"
                ):
                    continue
                artifacts.append(
                    NormalizedMeetingArtifact(
                        identity=identity,
                        artifact_type=ArtifactType.TRANSCRIPT,
                        provider_artifact_id=resource_name,
                        source_uri=f"{MEET_API_BASE_URL}/{quote(resource_name, safe='/')}/entries",
                        captured_at=_parse_datetime(transcript.get("startTime")),
                        provenance={"provider_resource": resource_name},
                    )
                )
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        return artifacts

    async def fetch_transcript_entries(
        self,
        *,
        identity: ExternalMeetingIdentity,
        transcript_resource_name: str,
    ) -> list[dict[str, Any]]:
        self._validate_identity(identity)
        expected_prefix = f"{identity.provider_meeting_id}/transcripts/"
        if not transcript_resource_name.startswith(expected_prefix):
            raise ValueError("Transcript resource does not belong to this meeting.")

        resource_path = quote(transcript_resource_name, safe="/")
        entries: list[dict[str, Any]] = []
        page_token: str | None = None
        page_count = 0
        while True:
            page_count += 1
            if page_count > 500:
                raise RuntimeError("Google Meet transcript exceeded the safe page limit.")
            params: dict[str, Any] = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            payload = await self._get(f"{resource_path}/entries", params)
            for entry in payload.get("transcriptEntries", []):
                entries.append(
                    {
                        "text": entry.get("text", ""),
                        "start_time": _parse_datetime(entry.get("startTime")),
                        "end_time": _parse_datetime(entry.get("endTime")),
                        "participant": entry.get("participant"),
                    }
                )
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        return entries

    def _validate_identity(self, identity: ExternalMeetingIdentity) -> None:
        if (
            identity.owner_id != self.owner_id
            or identity.provider != MeetingCaptureProvider.GOOGLE_MEET
            or identity.provider_account_id != self.provider_account_id
        ):
            raise PermissionError("Meeting identity does not belong to this adapter.")
        if not identity.provider_meeting_id.startswith("conferenceRecords/"):
            raise ValueError("Invalid Google Meet conference record resource.")

import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from app.meeting_capture.contracts import (
    ArtifactType,
    ExternalMeetingIdentity,
    MeetingCaptureProvider,
)
from app.meeting_capture.google_meet_adapter import GoogleMeetAdapter


def _identity() -> ExternalMeetingIdentity:
    return ExternalMeetingIdentity(
        owner_id="owner-1",
        provider=MeetingCaptureProvider.GOOGLE_MEET,
        provider_account_id="google-sub-1",
        provider_meeting_id="conferenceRecords/conf-1",
    )


def test_google_meet_adapter_lists_conferences_and_structured_transcripts() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/conferenceRecords"):
            return httpx.Response(
                200,
                json={
                    "conferenceRecords": [{"name": "conferenceRecords/conf-1"}],
                    "nextPageToken": "next-conference",
                },
            )
        if request.url.path.endswith("/transcripts"):
            return httpx.Response(
                200,
                json={
                    "transcripts": [
                        {
                            "name": "conferenceRecords/conf-1/transcripts/transcript-1",
                            "startTime": "2026-12-15T09:00:00Z",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/entries"):
            return httpx.Response(
                200,
                json={
                    "transcriptEntries": [
                        {
                            "text": "Agenda confirmed.",
                            "startTime": "2026-12-15T09:00:01Z",
                            "endTime": "2026-12-15T09:00:03Z",
                            "participant": "conferenceRecords/conf-1/participants/p1",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(handler),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        start = datetime(2026, 12, 15, tzinfo=UTC)
        end = datetime(2026, 12, 16, tzinfo=UTC)

        meetings, next_page = await adapter.list_meetings(
            provider_account_id="google-sub-1",
            time_min=start,
            time_max=end,
        )
        artifacts = await adapter.list_artifacts(identity=_identity())
        entries = await adapter.fetch_transcript_entries(
            identity=_identity(),
            transcript_resource_name=artifacts[0].provider_artifact_id,
        )

        assert meetings[0].provider_meeting_id == "conferenceRecords/conf-1"
        assert meetings[0].provider_title is None
        assert next_page == "next-conference"
        assert artifacts[0].artifact_type == ArtifactType.TRANSCRIPT
        assert entries[0]["text"] == "Agenda confirmed."
        assert requests[0].url.params["pageSize"] == "100"
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_resolves_meeting_code_to_canonical_space() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "name": "spaces/canonical-space-id",
                "meetingCode": "abc-mnop-xyz",
                "meetingUri": "https://meet.google.com/abc-mnop-xyz",
            },
        )

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(handler),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        space = await adapter.get_space_by_meeting_code("abc-mnop-xyz")
        assert space["name"] == "spaces/canonical-space-id"
        assert requests[0].url.path == "/v2/spaces/abc-mnop-xyz"
        assert requests[0].headers["Authorization"] == "Bearer test-access-token"
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_rejects_invalid_meeting_code_before_request() -> None:
    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        with pytest.raises(ValueError, match="Invalid Google Meet meeting code"):
            await adapter.get_space_by_meeting_code("https://evil.example/path")
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_rejects_cross_account_and_cross_owner_access() -> None:
    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        with pytest.raises(PermissionError):
            await adapter.list_meetings(
                provider_account_id="google-sub-2",
                time_min=datetime(2026, 12, 15, tzinfo=UTC),
                time_max=datetime(2026, 12, 16, tzinfo=UTC),
            )
        other_owner = _identity().model_copy(update={"owner_id": "owner-2"})
        with pytest.raises(PermissionError):
            await adapter.list_artifacts(identity=other_owner)
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_treats_no_conferences_as_successful_empty_result() -> None:
    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"conferenceRecords": []})
            ),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        meetings, next_page = await adapter.list_meetings(
            provider_account_id="google-sub-1",
            time_min=datetime(2026, 12, 15, tzinfo=UTC),
            time_max=datetime(2026, 12, 16, tzinfo=UTC),
        )
        assert meetings == []
        assert next_page is None
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_resolves_signed_in_user_across_participant_pages() -> None:
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("pageToken") == "next":
            return httpx.Response(
                200,
                json={
                    "participants": [
                        {"signedinUser": {"user": "users/123456789"}}
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "participants": [{"name": "conferenceRecords/conf-1/participants/p1"}],
                "nextPageToken": "next",
            },
        )

    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(handler),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        user_id = await adapter.get_signed_in_user_id(
            conference_record_name="conferenceRecords/conf-1"
        )
        assert user_id == "123456789"
        assert len(requests) == 2
        assert requests[0].url.path == "/v2/conferenceRecords/conf-1/participants"
        assert requests[1].url.params["pageToken"] == "next"
        await client.aclose()

    asyncio.run(run())


def test_google_meet_adapter_rejects_invalid_conference_resource_for_user_lookup() -> None:
    async def run() -> None:
        client = httpx.AsyncClient(
            base_url="https://meet.googleapis.com/v2",
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        )
        adapter = GoogleMeetAdapter(
            owner_id="owner-1",
            provider_account_id="google-sub-1",
            access_token="test-access-token",
            client=client,
        )
        with pytest.raises(ValueError, match="conference record"):
            await adapter.get_signed_in_user_id(conference_record_name="spaces/not-a-conference")
        await client.aclose()

    asyncio.run(run())

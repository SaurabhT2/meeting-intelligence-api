from types import SimpleNamespace

from starlette.responses import Response

from app.api import meeting_assistant
from app.schemas.meeting_qa import MeetingQuestionRequest


def test_legacy_cross_meeting_ask_delegates_to_canonical_job_pipeline(monkeypatch):
    calls = {}

    def enqueue(
        payload,
        account,
        job_repository,
        assistant_repository,
        inference_repository,
        library_repository,
    ):
        calls["payload"] = payload
        calls["account"] = account
        calls["repositories"] = (
            job_repository,
            assistant_repository,
            inference_repository,
            library_repository,
        )
        return {"job_id": "job-1", "status": "waiting_inference"}

    monkeypatch.setattr(meeting_assistant, "enqueue_meeting_assistant_job", enqueue)
    account = SimpleNamespace(user_id="owner-1")
    repositories = (object(), object(), object(), object())
    response = Response()

    result = meeting_assistant.ask_across_meetings(
        MeetingQuestionRequest(question="What did we decide about the launch?"),
        account,
        repositories[0],
        repositories[1],
        repositories[2],
        repositories[3],
        SimpleNamespace(url=SimpleNamespace(path="/api/v1/assistant/ask")),
        response,
    )

    assert calls["payload"].question == "What did we decide about the launch?"
    assert calls["payload"].model is None
    assert calls["account"] is account
    assert calls["repositories"] == (
        repositories[1],
        repositories[2],
        repositories[3],
        repositories[0],
    )
    assert result["job_id"] == "job-1"
    assert result["polling_endpoint"] == "/api/v1/assistant/jobs/job-1"
    assert result["poll_interval_ms"] == 1500
    assert response.status_code == 202


def test_legacy_cross_meeting_ask_keeps_immediate_metadata_response(monkeypatch):
    def enqueue(*_args):
        return {
            "job_id": "job-2",
            "status": "succeeded",
            "result": {"answer": "There were 2 meetings recorded today."},
        }

    monkeypatch.setattr(meeting_assistant, "enqueue_meeting_assistant_job", enqueue)
    response = Response()

    result = meeting_assistant.ask_across_meetings(
        MeetingQuestionRequest(question="How many meetings did I have today?"),
        SimpleNamespace(user_id="owner-1"),
        object(),
        object(),
        object(),
        object(),
        SimpleNamespace(url=SimpleNamespace(path="/api/v1/assistant/ask")),
        response,
    )

    assert result["status"] == "succeeded"
    assert result["result"]["answer"].startswith("There were 2 meetings")
    assert response.status_code == 200


def test_legacy_per_meeting_ask_uses_the_same_pipeline_with_meeting_scope(monkeypatch):
    captured = {}

    def enqueue(
        payload,
        account,
        job_repository,
        assistant_repository,
        inference_repository,
        library_repository,
    ):
        captured["payload"] = payload
        return {"job_id": "job-3", "status": "waiting_inference"}

    monkeypatch.setattr(meeting_assistant, "enqueue_meeting_assistant_job", enqueue)
    response = Response()
    meeting_id = "33333333-3333-4333-8333-333333333333"

    request = SimpleNamespace(
        url=SimpleNamespace(path=f"/api/v1/assistant/meetings/{meeting_id}/ask")
    )
    result = meeting_assistant.ask_about_meeting(
        meeting_id,
        MeetingQuestionRequest(question="What was the agreed launch date?"),
        SimpleNamespace(user_id="owner-1"),
        object(),
        object(),
        object(),
        object(),
        request,
        response,
    )

    assert str(captured["payload"].meeting_id) == meeting_id
    assert captured["payload"].question == "What was the agreed launch date?"
    assert result["polling_endpoint"] == "/api/v1/assistant/jobs/job-3"
    assert response.status_code == 202

from types import SimpleNamespace
from typing import Any

from app.jobs.assistant_job_repository import ClaimedMeetingAssistantJob
from app.worker.meeting_assistant import MeetingAssistantWorker


class FakeQueue:
    def __init__(self, claimed):
        self.claimed = claimed
        self.completed = []
        self.failed = []

    def claim_next(self, owner_id: str, worker_id: str, lease_seconds: int):
        assert owner_id == "owner-1"
        return self.claimed

    def renew_lease(self, *args: Any):
        return None

    def complete(self, *args: Any):
        self.completed.append(args)

    def fail(self, *args: Any):
        self.failed.append(args)


class FakeMeetings:
    def get_meeting(self, owner_id: str, meeting_id: str):
        assert owner_id == "owner-1"
        assert meeting_id == "meeting-1"
        return {
            "meeting_id": meeting_id,
            "title": "Planning",
            "segments": [{"start": 5.0, "end": 9.0, "text": "We agreed to ship Friday."}],
        }


class FakeQAService:
    def answer(self, question, evidence, model_override=None):
        assert question == "When will we ship?"
        assert evidence[0]["text"] == "We agreed to ship Friday."
        return {
            "answer": "Friday.",
            "citations": [{"evidence_id": "M1-1", "quote": "ship Friday"}],
            "confidence": "high",
            "abstained": False,
        }


def test_assistant_worker_uses_owner_scoped_meeting_evidence(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
        ),
    )
    queue = FakeQueue(
        ClaimedMeetingAssistantJob(
            job_id="job-1",
            owner_id="owner-1",
            meeting_ids=["meeting-1"],
            question="When will we ship?",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
        )
    )
    worker = MeetingAssistantWorker(
        queue, FakeMeetings(), FakeQAService(), owner_id="owner-1", worker_id="worker-1"
    )
    assert worker.run_once() is True
    assert queue.completed[0][0:2] == ("job-1", "worker-1")
    assert queue.completed[0][2]["answer"] == "Friday."
    assert queue.failed == []


def test_assistant_worker_does_not_expose_inference_exception_details(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
        ),
    )

    class FailingQAService:
        def answer(self, question, evidence, model_override=None):
            raise RuntimeError("internal endpoint contained secret-bearing detail")

    queue = FakeQueue(
        ClaimedMeetingAssistantJob(
            job_id="job-2",
            owner_id="owner-1",
            meeting_ids=["meeting-1"],
            question="When will we ship?",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
        )
    )
    worker = MeetingAssistantWorker(
        queue, FakeMeetings(), FailingQAService(), owner_id="owner-1", worker_id="worker-2"
    )

    assert worker.run_once() is True
    assert queue.failed[0][2] == "MEETING_ASSISTANT_INFERENCE_FAILED"
    assert "secret-bearing" not in queue.failed[0][2]


def test_assistant_worker_retries_model_validation_errors(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
        ),
    )

    class InvalidModelResponse:
        def answer(self, question, evidence, model_override=None):
            raise ValueError("Model returned malformed JSON")

    queue = FakeQueue(
        ClaimedMeetingAssistantJob(
            job_id="job-invalid-response",
            owner_id="owner-1",
            meeting_ids=["meeting-1"],
            question="When will we ship?",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
        )
    )
    worker = MeetingAssistantWorker(
        queue,
        FakeMeetings(),
        InvalidModelResponse(),
        owner_id="owner-1",
        worker_id="worker-invalid-response",
    )

    assert worker.run_once() is True
    assert queue.failed[0][2] == "MEETING_ASSISTANT_INFERENCE_FAILED"
    assert queue.failed[0][3] is True

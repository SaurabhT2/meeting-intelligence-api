import hashlib
import json
from types import SimpleNamespace
from uuid import UUID

from app.jobs.meeting_intelligence_workflow_executor import MeetingIntelligenceWorkflowExecutor


class FakeWorkflowRepository:
    def __init__(self):
        self.state = {}
        self.stage = "load_source"
        self.completed = False
        self.events = []
        self.failed = None

    def claim_next(self, worker_id, lease_seconds):
        if self.completed:
            return None
        return SimpleNamespace(
            workflow_id="workflow-1",
            notes_job_id="notes-1",
            owner_id="owner-1",
            meeting_id="meeting-1",
            stage=self.stage,
            state=self.state,
            current_inference_job_id=None,
            attempt_count=1,
            max_attempts=5,
        )

    def wait_for_inference(self, workflow_id, worker_id, inference_job_id, stage, state):
        self.events.append("wait")
        self.stage = stage
        self.state = state
        return {}

    def complete(self, workflow_id, worker_id, state):
        self.completed = True
        self.state = state
        return {}

    def fail(self, *args, **kwargs):
        self.failed = (args, kwargs)
        return {}


class FakeNotesRepository:
    def __init__(self):
        self.saved = None
        self.completed = None
        self.released = []
        self.events = []
        self.claimable = True
        self.failures = []
        self.fingerprints = []

    def _request(self, method, path, **kwargs):
        if path == "/meeting_notes_jobs":
            return [
                {
                    "id": "notes-1",
                    "requested_model": None,
                    "template_id": None,
                    "tone": "professional",
                    "output_language": "auto",
                    "status": "queued",
                }
            ]
        if path == "/rpc/claim_meeting_notes_job_for_workflow":
            return [{"id": "notes-1"}] if self.claimable else []
        raise AssertionError(path)

    def release_workflow_lease(self, job_id, worker_id):
        self.released.append((job_id, worker_id))
        self.events.append("release")

    def get_human_notes(self, owner_id, meeting_id):
        return []

    def get_template(self, owner_id, template_id):
        return None

    def get_latest_intelligence(self, owner_id, meeting_id, source_fingerprint):
        self.fingerprints.append(source_fingerprint)
        return None

    def save_intelligence(self, **kwargs):
        self.saved = kwargs
        return {"id": "intelligence-1"}

    def complete(self, job_id, worker_id, notes, generated_by):
        self.completed = {
            "job_id": job_id,
            "notes": notes,
            "generated_by": generated_by,
        }
        return {"artifact_id": "artifact-1"}

    def fail(self, *args, **kwargs):
        self.failures.append((args, kwargs))
        return None


class FakeMeetingsRepository:
    def get_meeting(self, owner_id, meeting_id):
        return {
            "transcript": "We will launch the product next month.",
            "transcript_id": "transcript-1",
            "segments": [],
            "speakers": [],
        }


class FakeInferenceRepository:
    def __init__(self):
        self.enqueued = []
        self.result = None

    def enqueue(self, request, owner_id, operation, idempotency_key, priority):
        self.enqueued.append(
            {
                "request": request,
                "operation": operation,
                "idempotency_key": idempotency_key,
                "priority": priority,
            }
        )
        return "inference-1"

    def get(self, job_id):
        return self.result


def test_workflow_queues_inference_then_persists_canonical_and_notes():
    workflows = FakeWorkflowRepository()
    notes = FakeNotesRepository()
    notes.events = workflows.events
    inference = FakeInferenceRepository()
    executor = MeetingIntelligenceWorkflowExecutor(
        workflows,
        notes,
        FakeMeetingsRepository(),
        inference,
        model="qwen2.5:7b",
        chunk_chars=16000,
        max_chunks=40,
    )

    first = executor.run_once()
    assert first["status"] == "waiting_inference"
    assert len(inference.enqueued) == 1
    assert inference.enqueued[0]["operation"] == "chat_completions"
    assert inference.enqueued[0]["idempotency_key"] == "workflow-1:extract_chunk:0"
    response_format = inference.enqueued[0]["request"]["response_format"]
    assert response_format["type"] == "json_schema"
    schema_fields = response_format["json_schema"]["schema"]["properties"]
    assert {
        "key_points",
        "decisions",
        "action_items",
        "open_questions",
        "themes",
        "risks",
        "opportunities",
        "stakeholder_positions",
        "sentiment_observations",
        "recommendations",
        "suggested_actions",
    }.issubset(schema_fields)
    schema = response_format["json_schema"]["schema"]
    assert set(schema["required"]) == set(schema_fields)
    assert not {"sections", "generation_tone", "generation_language"} & set(schema_fields)
    for definition in schema.get("$defs", {}).values():
        if "properties" in definition:
            assert set(definition["required"]) == set(definition["properties"])
    assert notes.completed is None
    assert len(notes.released) == 1
    assert notes.released[0][0] == "notes-1"
    expected_fingerprint_source = json.dumps(
        {
            "transcript": "We will launch the product next month.",
            "segments": [],
            "speakers": [],
            "human_notes": [],
            "output_language": "auto",
            "tone": "professional",
            "requested_model": None,
            "effective_model": "qwen2.5:7b",
            "prompt_version": "5",
            "schema_version": "5",
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    expected_fingerprint = hashlib.sha256(expected_fingerprint_source.encode("utf-8")).hexdigest()
    assert notes.fingerprints == [expected_fingerprint]
    assert workflows.events[:2] == ["release", "wait"]

    inference.result = {"status": "processing"}
    waiting = executor.run_once()
    assert waiting["status"] == "waiting_inference"
    assert len(notes.released) == 2
    assert workflows.events[-2:] == ["release", "wait"]

    inference.result = {
        "status": "succeeded",
        "result": {
            "provider": "ollama",
            "operation": "chat_completions",
            "model": "qwen2.5:7b",
            "response": {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "title": "Product launch",
                                    "executive_summary": (
                                        "The product launch is planned for next month."
                                    ),
                                    "key_points": [
                                        {"text": "The product launch is planned for next month."}
                                    ],
                                }
                            )
                        }
                    }
                ]
            },
        },
    }

    second = executor.run_once()
    assert second == {"advanced": True, "status": "succeeded", "artifact_id": "artifact-1"}
    assert notes.saved is not None
    assert notes.saved["transcript_id"] == "transcript-1"
    assert notes.completed is not None
    assert notes.completed["notes"]["executive_summary"]
    assert workflows.completed is True


def test_latest_notes_status_poll_advances_one_api_workflow_transition(monkeypatch):
    from app.api import meetings as meetings_api

    advanced = []
    monkeypatch.setattr(
        meetings_api,
        "run_meeting_intelligence_workflow_once",
        lambda: advanced.append(True),
    )

    class NotesQueue:
        def get_latest(self, owner_id, meeting_id, template_id, tone, output_language):
            assert owner_id == "owner-1"
            assert meeting_id == str(UUID("00000000-0000-0000-0000-000000000001"))
            return {
                "id": "notes-job-1",
                "status": "processing",
                "template_id": template_id,
                "tone": tone,
                "output_language": output_language,
            }

    response = meetings_api.get_latest_meeting_notes_status(
        meeting_id=UUID("00000000-0000-0000-0000-000000000001"),
        account=SimpleNamespace(user_id="owner-1"),
        notes_queue=NotesQueue(),
    )

    assert response.status == "processing"
    assert response.job_id == "notes-job-1"
    assert advanced == [True]


def test_unclaimable_notes_job_retries_without_corrupting_its_active_lease():
    workflows = FakeWorkflowRepository()
    notes = FakeNotesRepository()
    notes.claimable = False
    executor = MeetingIntelligenceWorkflowExecutor(
        workflows,
        notes,
        FakeMeetingsRepository(),
        FakeInferenceRepository(),
        model="qwen2.5:7b",
        chunk_chars=16000,
        max_chunks=40,
    )

    result = executor.run_once()

    assert result == {"advanced": True, "status": "retry_scheduled"}
    assert workflows.failed is not None
    assert workflows.failed[0][2:] == ("MEETING_NOTES_JOB_NOT_CLAIMABLE", True, 120)
    assert notes.completed is None
    assert notes.released == []


def test_terminal_inference_failure_fails_notes_job_and_workflow():
    workflows = FakeWorkflowRepository()
    notes = FakeNotesRepository()
    inference = FakeInferenceRepository()
    executor = MeetingIntelligenceWorkflowExecutor(
        workflows,
        notes,
        FakeMeetingsRepository(),
        inference,
        model="qwen2.5:7b",
        chunk_chars=16000,
        max_chunks=40,
    )

    queued = executor.run_once()
    assert queued["status"] == "waiting_inference"

    inference.result = {
        "status": "failed",
        "error_code": "LOCAL_MODEL_TIMEOUT",
    }
    failed = executor.run_once()

    assert failed == {
        "advanced": True,
        "status": "failed",
        "error_code": "LOCAL_MODEL_TIMEOUT",
    }
    assert notes.failures
    assert notes.failures[0][0][2] == "LOCAL_MODEL_TIMEOUT"
    assert notes.failures[0][0][3] is False
    assert workflows.failed is not None
    assert workflows.failed[0][2] == "LOCAL_MODEL_TIMEOUT"
    assert workflows.failed[0][3] is False

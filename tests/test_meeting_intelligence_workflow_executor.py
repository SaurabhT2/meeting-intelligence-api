import json
from types import SimpleNamespace

from app.jobs.meeting_intelligence_workflow_executor import MeetingIntelligenceWorkflowExecutor


class FakeWorkflowRepository:
    def __init__(self):
        self.state = {}
        self.stage = "load_source"
        self.completed = False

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
        self.stage = stage
        self.state = state
        return {}

    def complete(self, workflow_id, worker_id, state):
        self.completed = True
        self.state = state
        return {}

    def fail(self, *args, **kwargs):
        raise AssertionError(f"Unexpected workflow failure: {args} {kwargs}")


class FakeNotesRepository:
    def __init__(self):
        self.saved = None
        self.completed = None

    def _request(self, method, path, **kwargs):
        if path == "/meeting_notes_jobs":
            return [{
                "id": "notes-1",
                "requested_model": None,
                "template_id": None,
                "tone": "professional",
                "output_language": "auto",
                "status": "queued",
            }]
        if path == "/rpc/claim_meeting_notes_job_for_workflow":
            return [{"id": "notes-1"}]
        raise AssertionError(path)

    def get_human_notes(self, owner_id, meeting_id):
        return []

    def get_template(self, owner_id, template_id):
        return None

    def get_latest_intelligence(self, owner_id, meeting_id, source_fingerprint):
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
        raise AssertionError(f"Unexpected notes failure: {args} {kwargs}")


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

    def enqueue(self, request, operation, idempotency_key, priority):
        self.enqueued.append({
            "request": request,
            "operation": operation,
            "idempotency_key": idempotency_key,
            "priority": priority,
        })
        return "inference-1"

    def get(self, job_id):
        return self.result


def test_workflow_queues_inference_then_persists_canonical_and_notes():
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

    first = executor.run_once()
    assert first["status"] == "waiting_inference"
    assert len(inference.enqueued) == 1
    assert inference.enqueued[0]["operation"] == "chat_completions"
    assert inference.enqueued[0]["idempotency_key"] == "workflow-1:extract_chunk:0"
    assert notes.completed is None

    inference.result = {
        "status": "succeeded",
        "result": {
            "provider": "ollama",
            "operation": "chat_completions",
            "model": "qwen2.5:7b",
            "response": {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "title": "Product launch",
                            "executive_summary": "The product launch is planned for next month.",
                            "key_points": [
                                {"text": "The product launch is planned for next month."}],
                        })
                    }
                }]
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

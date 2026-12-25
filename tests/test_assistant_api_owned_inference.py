import json
from datetime import timedelta

from fastapi.testclient import TestClient

from app.api import assistant_jobs, dependencies
from app.jobs.supabase_repository import SupabaseJobRepository
from app.main import app

OWNER = "00000000-0000-0000-0000-000000000001"
JOB_ID = "11111111-1111-4111-8111-111111111111"
INFERENCE_ID = "22222222-2222-4222-8222-222222222222"


class FakeDurableRepository(SupabaseJobRepository):
    def __init__(self):
        pass

    def get_meeting(self, owner_id, meeting_id):
        assert owner_id == OWNER
        return {
            "meeting_id": meeting_id,
            "title": "Pilot planning",
            "segments": [
                {
                    "start": 12.5,
                    "end": 18.0,
                    "text": "The pilot date is Friday.",
                }
            ],
            "transcript": "The pilot date is Friday.",
        }


class FakeLibraryRepository:
    def get_owner_timezone(self, owner_id):
        assert owner_id == OWNER
        return "Asia/Kolkata"

    def search(self, owner_id, question, limit):
        assert owner_id == OWNER
        assert question == "When is the pilot date?"
        assert limit == 12
        return [{"meeting_id": "33333333-3333-4333-8333-333333333333"}]


class FakeNoMatchLibraryRepository(FakeLibraryRepository):
    def search(self, owner_id, question, limit):
        assert owner_id == OWNER
        assert limit == 12
        return []

    def list_recent_meetings(self, owner_id, limit):
        assert owner_id == OWNER
        assert limit == 12
        return [{"id": "33333333-3333-4333-8333-333333333333"}]


class FakeAssistantRepository:
    def __init__(self, waiting_job=None):
        self.calls = []
        self.job = waiting_job or {
            "id": JOB_ID,
            "status": "queued",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": None,
            "error_code": None,
        }

    def enqueue_full_library(self, owner_id, meeting_ids, question, model):
        self.calls.append(("enqueue_full_library", owner_id, meeting_ids, question, model))
        return self.job

    def enqueue(self, owner_id, meeting_ids, question, model):
        self.calls.append(("enqueue", owner_id, meeting_ids, question, model))
        return self.job

    def complete_metadata(self, job_id, owner_id, result):
        assert job_id == JOB_ID
        assert owner_id == OWNER
        self.calls.append(("complete_metadata", job_id, owner_id, result))
        self.job = {
            **self.job,
            "status": "succeeded",
            "result": result,
            "completed_at": "2026-12-14T00:01:00Z",
        }
        return self.job

    def start_inference(self, job_id, owner_id, inference_job_id, workflow_state):
        self.calls.append(("start_inference", job_id, owner_id, inference_job_id, workflow_state))
        self.job = {
            **self.job,
            "status": "waiting_inference",
            "result": {
                "local_inference_job_id": inference_job_id,
                "workflow_state": workflow_state,
            },
        }
        return self.job

    def get(self, owner_id, job_id):
        assert owner_id == OWNER
        assert job_id == JOB_ID
        return self.job

    def search_chunks(self, owner_id, embedding, embedding_model, meeting_ids, limit):
        assert owner_id == OWNER
        assert embedding_model == "nomic-embed-text"
        assert len(embedding) == 768
        assert meeting_ids is None
        assert limit == 80
        return [
            {
                "evidence_id": "33333333-3333-4333-8333-333333333333:0",
                "meeting_id": "33333333-3333-4333-8333-333333333333",
                "title": "Pilot planning",
                "start_seconds": 12.5,
                "end_seconds": 18.0,
                "content": "The pilot date is Friday.",
                "similarity": 0.98,
            }
        ]

    def advance_inference(
        self, job_id, owner_id, previous_inference_job_id, next_inference_job_id, workflow_state
    ):
        self.calls.append(
            (
                "advance_inference",
                job_id,
                owner_id,
                previous_inference_job_id,
                next_inference_job_id,
                workflow_state,
            )
        )
        self.job = {
            **self.job,
            "status": "waiting_inference",
            "result": {
                "local_inference_job_id": next_inference_job_id,
                "workflow_state": workflow_state,
            },
        }
        return self.job

    def complete_from_inference(self, job_id, owner_id, inference_job_id, result):
        self.calls.append(("complete_from_inference", job_id, owner_id, inference_job_id, result))
        self.job = {
            **self.job,
            "status": "succeeded",
            "result": result,
            "completed_at": "2026-12-14T00:01:00Z",
        }
        return self.job

    def fail_from_inference(self, job_id, owner_id, inference_job_id, error_code):
        self.calls.append(("fail_from_inference", job_id, owner_id, inference_job_id, error_code))
        self.job = {
            **self.job,
            "status": "failed",
            "error_code": error_code,
            "completed_at": "2026-12-14T00:01:00Z",
        }
        return self.job


class FakeInferenceRepository:
    def __init__(self, status="queued"):
        self.status = status
        self.enqueued = []

    def enqueue(self, request, owner_id, operation, idempotency_key, priority):
        self.enqueued.append((request, operation, idempotency_key, priority))
        return INFERENCE_ID

    def get(self, job_id):
        assert job_id == INFERENCE_ID
        if self.status == "succeeded":
            return {
                "status": "succeeded",
                "result": {
                    "response": {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "answer": "The pilot date is Friday.",
                                            "citations": [
                                                {
                                                    "evidence_id": "M1-1",
                                                    "quote": "pilot date is Friday",
                                                }
                                            ],
                                            "confidence": "high",
                                        }
                                    )
                                }
                            }
                        ]
                    }
                },
            }
        return {"status": self.status, "result": None, "error_code": "OLLAMA_UNAVAILABLE"}


def setup_dependencies(monkeypatch, assistant_repo, inference_repo):
    monkeypatch.setattr(
        dependencies,
        "verify_access_token",
        lambda token: {"sub": OWNER, "role": "authenticated"},
    )
    monkeypatch.setattr(assistant_jobs, "require_feature_enabled", lambda feature: None)
    app.dependency_overrides[assistant_jobs.get_job_repository] = lambda: FakeDurableRepository()
    app.dependency_overrides[assistant_jobs.get_assistant_job_repository] = lambda: assistant_repo
    app.dependency_overrides[assistant_jobs.get_local_inference_repository] = lambda: inference_repo
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeLibraryRepository()
    )


def test_full_library_ask_enqueues_intent_planning_job(monkeypatch):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "When is the pilot date?"},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        body = response.json()
        assert body["job_id"] == JOB_ID
        assert body["status"] == "waiting_inference"
        assert body["meeting_count"] == 1
        assert body["retrieval_scope"] == "full_library"
        request, operation, idempotency_key, priority = inference_repo.enqueued[0]
        assert operation == "chat_completions"
        assert idempotency_key == f"meeting-assistant:{JOB_ID}:intent-planning"
        assert priority == 75
        assert request["model"] == "qwen2.5:7b"
        assert request["temperature"] == 0
        assert request["response_format"] == {"type": "json_object"}
        assert assistant_repo.calls[0][0] == "enqueue_full_library"
        assert assistant_repo.calls[1][0] == "start_inference"
        workflow_state = assistant_repo.calls[1][4]
        assert workflow_state["stage"] == "intent_planning"
        assert workflow_state["question"] == "When is the pilot date?"
        assert workflow_state["embedding_model"] == "nomic-embed-text"
        assert workflow_state["meeting_ids"] == ["33333333-3333-4333-8333-333333333333"]
    finally:
        app.dependency_overrides.clear()


def test_mixed_deterministic_and_paraphrased_question_uses_semantic_planner(monkeypatch):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeMetadataLibraryRepository()
    )
    client = TestClient(app)
    question = "How many meetings did I have today, and what did we agree?"
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": question},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        assert inference_repo.enqueued[0][1] == "chat_completions"
        assert inference_repo.enqueued[0][2] == f"meeting-assistant:{JOB_ID}:intent-planning"
        workflow_state = assistant_repo.calls[1][4]
        assert workflow_state["stage"] == "intent_planning"
        assert workflow_state["question"] == question
        assert any(item["id"] == "meeting_count" for item in workflow_state["intent_plan"])
    finally:
        app.dependency_overrides.clear()


def test_job_poll_completes_only_after_local_agent_inference_succeeds(monkeypatch):
    workflow_state = {
        "question": "When is the pilot date?",
        "model": "qwen2.5:7b",
        "evidence": [
            {
                "evidence_id": "M1-1",
                "meeting_id": "33333333-3333-4333-8333-333333333333",
                "title": "Pilot planning",
                "start_seconds": 12.5,
                "end_seconds": 18.0,
                "text": "The pilot date is Friday.",
            }
        ],
    }
    assistant_repo = FakeAssistantRepository(
        {
            "id": JOB_ID,
            "operation": "ask",
            "status": "waiting_inference",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": {
                "local_inference_job_id": INFERENCE_ID,
                "workflow_state": workflow_state,
            },
            "error_code": None,
        }
    )
    inference_repo = FakeInferenceRepository(status="succeeded")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "succeeded"
        assert body["result"]["answer"] == "The pilot date is Friday."
        assert body["result"]["citations"][0]["start_seconds"] == 12.5
        assert assistant_repo.calls[0][0] == "complete_from_inference"
    finally:
        app.dependency_overrides.clear()


def test_job_poll_hides_internal_evidence_while_local_agent_is_processing(monkeypatch):
    workflow_state = {
        "question": "When is the pilot date?",
        "model": "qwen2.5:7b",
        "evidence": [{"evidence_id": "M1-1", "text": "The pilot date is Friday."}],
    }
    assistant_repo = FakeAssistantRepository(
        {
            "id": JOB_ID,
            "status": "waiting_inference",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": {
                "local_inference_job_id": INFERENCE_ID,
                "workflow_state": workflow_state,
            },
            "error_code": None,
        }
    )
    inference_repo = FakeInferenceRepository(status="processing")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "waiting_inference"
        assert body["result"] is None
    finally:
        app.dependency_overrides.clear()


def test_full_library_ask_falls_back_to_recent_meetings_when_lexical_search_misses(monkeypatch):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeNoMatchLibraryRepository()
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "Summarise my most recent meeting"},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        body = response.json()
        assert body["status"] == "waiting_inference"
        assert body["meeting_count"] == 1
        assert body["retrieval_scope"] == "full_library"
        assert assistant_repo.calls[0][1:3] == (
            OWNER,
            ["33333333-3333-4333-8333-333333333333"],
        )
        assert inference_repo.enqueued[0][1] == "chat_completions"
    finally:
        app.dependency_overrides.clear()


class FakeMetadataLibraryRepository(FakeLibraryRepository):
    def get_owner_timezone(self, owner_id):
        assert owner_id == OWNER
        return "Asia/Kolkata"

    def get_meetings_between(self, owner_id, start, end, limit):
        assert owner_id == OWNER
        assert start.tzinfo is not None and end.tzinfo is not None
        assert end - start == timedelta(days=1)
        assert limit == 1000
        return {
            "meeting_count": 2,
            "meetings": [
                {"id": "33333333-3333-4333-8333-333333333333", "title": "Product review"},
                {"id": "44444444-4444-4444-8444-444444444444", "title": "Engineering sync"},
            ],
        }


def test_meeting_count_question_uses_database_metadata_as_evidence(monkeypatch):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeMetadataLibraryRepository()
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "How many meetings are done today?"},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        body = response.json()
        assert body["meeting_count"] == 2
        assert body["status"] == "succeeded"
        assert body["result"]["answer"].startswith("There were 2 meetings recorded today")
        assert body["result"]["citations"][0]["source_type"] == "meeting_metadata"
        assert assistant_repo.calls[1][0] == "complete_metadata"
        assert inference_repo.enqueued == []
    finally:
        app.dependency_overrides.clear()


class FakeEmptyMetadataLibraryRepository(FakeMetadataLibraryRepository):
    def get_meetings_between(self, owner_id, start, end, limit):
        assert owner_id == OWNER
        return {"meeting_count": 0, "meetings": []}


def test_mixed_meeting_count_and_todo_question_returns_both_answers(monkeypatch):
    from types import SimpleNamespace

    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeMetadataLibraryRepository()
    )

    class FakeCommitmentStore:
        def list_open_commitments(self, owner_id, limit):
            assert owner_id == OWNER
            assert limit == 50
            return [
                {
                    "id": "todo-1",
                    "meeting_id": "33333333-3333-4333-8333-333333333333",
                    "text": "Share the revised proposal",
                    "assignee": "Saurabh",
                    "due_date": "2026-12-15",
                    "evidence_start_seconds": 42.0,
                },
                {
                    "id": "todo-2",
                    "meeting_id": "44444444-4444-4444-8444-444444444444",
                    "text": "Confirm the review date",
                    "status": "open",
                },
            ]

    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://supabase.local",
            supabase_service_role_key="service-role",
            meeting_notes_model="qwen2.5:7b",
            meeting_embedding_model="nomic-embed-text",
        ),
    )
    monkeypatch.setattr(
        assistant_jobs,
        "CommitmentRepository",
        lambda *_args, **_kwargs: FakeCommitmentStore(),
    )

    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "How many meetings today and what are my to-dos?"},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        body = response.json()
        assert body["status"] == "succeeded"
        result = body["result"]
        assert result["answer"].startswith("There were 2 meetings recorded today")
        assert "Share the revised proposal" in result["answer"]
        assert "Confirm the review date" in result["answer"]
        assert result["todo_count"] == 2
        assert result["todo_retrieval_status"] == "complete"
        assert result["citations"][0]["source_type"] == "meeting_metadata"
        assert {item["source_record_id"] for item in result["citations"][1:]} == {
            "todo-1",
            "todo-2",
        }
        assert inference_repo.enqueued == []
        assert assistant_repo.calls[1][0] == "complete_metadata"
    finally:
        app.dependency_overrides.clear()


def test_meeting_count_question_can_return_zero_without_meeting_ids(monkeypatch):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: (
        FakeEmptyMetadataLibraryRepository()
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "How many meetings are done today?"},
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 202
        assert response.json()["meeting_count"] == 0
        assert response.json()["status"] == "succeeded"
        assert response.json()["result"]["answer"].startswith("No meetings were recorded today")
        assert assistant_repo.calls[1][0] == "complete_metadata"
        assert assistant_repo.calls[0][2] == []
        assert inference_repo.enqueued == []
    finally:
        app.dependency_overrides.clear()


class FakeTwoStageInferenceRepository(FakeInferenceRepository):
    CHAT_ID = "55555555-5555-4555-8555-555555555555"

    def enqueue(self, request, owner_id, operation, idempotency_key, priority):
        self.enqueued.append((request, operation, idempotency_key, priority))
        assert operation == "chat_completions"
        return self.CHAT_ID

    def get(self, job_id):
        if job_id == INFERENCE_ID:
            return {
                "status": "succeeded",
                "result": {"response": {"data": [{"index": 0, "embedding": [0.1] * 768}]}},
            }
        assert job_id == self.CHAT_ID
        return {"status": "queued", "result": None}


def test_query_embedding_stage_fuses_semantic_and_lexical_evidence_before_answer(monkeypatch):
    from types import SimpleNamespace

    workflow_state = {
        "stage": "query_embedding",
        "question": "When is the pilot date?",
        "model": "qwen2.5:7b",
        "embedding_model": "nomic-embed-text",
        "scope": "full_library",
        "meeting_ids": ["33333333-3333-4333-8333-333333333333"],
    }
    assistant_repo = FakeAssistantRepository(
        {
            "id": JOB_ID,
            "operation": "ask",
            "status": "waiting_inference",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": {"local_inference_job_id": INFERENCE_ID, "workflow_state": workflow_state},
            "error_code": None,
        }
    )
    inference_repo = FakeTwoStageInferenceRepository(status="succeeded")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: SimpleNamespace(
            meeting_embedding_model="nomic-embed-text",
            meeting_notes_model="qwen2.5:7b",
            supabase_url=None,
            supabase_service_role_key=None,
        ),
    )
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "waiting_inference"
        assert body["result"] is None
        assert inference_repo.enqueued[0][1] == "chat_completions"
        assert inference_repo.enqueued[0][2] == f"meeting-assistant:{JOB_ID}:answer"
        transition = assistant_repo.calls[-1]
        assert transition[0] == "advance_inference"
        next_state = transition[-1]
        assert next_state["stage"] == "answer_generation"
        assert next_state["retrieval_mode"] == "hybrid"
        assert next_state["retrieval_counts"]["semantic"] == 1
        assert next_state["retrieval_counts"]["lexical"] == 1
        assert len(next_state["evidence"]) == 1
        assert next_state["evidence"][0]["text"] == "The pilot date is Friday."
    finally:
        app.dependency_overrides.clear()


def test_compound_semantic_ask_embeds_and_retrieves_each_intent_independently(monkeypatch):
    class MultiIntentLibrary(FakeLibraryRepository):
        def search(self, owner_id, question, limit):
            assert owner_id == OWNER
            assert limit == 12
            return [{"meeting_id": "33333333-3333-4333-8333-333333333333"}]

    class MultiIntentAssistant(FakeAssistantRepository):
        def __init__(self):
            super().__init__(
                {
                    "id": JOB_ID,
                    "operation": "ask",
                    "status": "queued",
                    "created_at": "2026-12-14T00:00:00Z",
                    "updated_at": "2026-12-14T00:00:00Z",
                    "completed_at": None,
                    "result": None,
                    "error_code": None,
                }
            )
            self.search_calls = []

        def search_chunks(self, owner_id, embedding, embedding_model, meeting_ids, limit):
            self.search_calls.append((embedding, meeting_ids, limit))
            return [
                {
                    "evidence_id": f"chunk-{len(self.search_calls)}",
                    "meeting_id": "33333333-3333-4333-8333-333333333333",
                    "title": "Planning",
                    "start_seconds": 10,
                    "end_seconds": 15,
                    "content": f"Evidence for intent {len(self.search_calls)}.",
                }
            ]

    class MultiStageInference(FakeInferenceRepository):
        PLANNER_ID = "55555555-5555-4555-8555-555555555555"
        EMBEDDING_ID = "66666666-6666-4666-8666-666666666666"

        def enqueue(self, request, owner_id, operation, idempotency_key, priority):
            self.enqueued.append((request, operation, idempotency_key, priority))
            return self.PLANNER_ID if len(self.enqueued) == 1 else self.EMBEDDING_ID

        def get(self, job_id):
            if job_id == self.PLANNER_ID:
                return {
                    "status": "succeeded",
                    "result": {
                        "response": {
                            "intents": [
                                {
                                    "id": "intent_1",
                                    "type": "decisions",
                                    "query": "What decisions were made?",
                                    "scope": {"kind": "all_time"},
                                },
                                {
                                    "id": "intent_2",
                                    "type": "risks",
                                    "query": "What risks were raised?",
                                    "scope": {"kind": "all_time"},
                                },
                                {
                                    "id": "intent_3",
                                    "type": "summaries",
                                    "query": "Summarise the key points.",
                                    "scope": {"kind": "all_time"},
                                },
                            ],
                            "overall_scope": "all_time",
                            "clarifications": [],
                        }
                    },
                }
            assert job_id == self.EMBEDDING_ID
            return {
                "status": "succeeded",
                "result": {
                    "response": {
                        "data": [
                            {"index": 0, "embedding": [0.1] * 768},
                            {"index": 1, "embedding": [0.2] * 768},
                            {"index": 2, "embedding": [0.3] * 768},
                        ]
                    }
                },
            }

    assistant_repo = MultiIntentAssistant()
    inference_repo = MultiStageInference(status="queued")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: MultiIntentLibrary()
    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "meeting_embedding_model": "nomic-embed-text",
                "meeting_notes_model": "qwen2.5:7b",
                "supabase_url": None,
                "supabase_service_role_key": None,
            },
        )(),
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={
                "question": (
                    "What decisions were made, what risks were raised, "
                    "and summarise the key points?"
                )
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 202
        assert inference_repo.enqueued[0][1] == "chat_completions"
        assert inference_repo.enqueued[0][2] == f"meeting-assistant:{JOB_ID}:intent-planning"

        planned = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert planned.status_code == 200
        assert len(inference_repo.enqueued) == 2
        assert inference_repo.enqueued[1][1] == "embeddings"
        assert inference_repo.enqueued[1][0]["input"] == [
            "What decisions were made?",
            "What risks were raised?",
            "Summarise the key points.",
        ]

        retrieved = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )
        assert retrieved.status_code == 200
        assert len(assistant_repo.search_calls) == 3
        next_state = assistant_repo.calls[-1][-1]
        assert next_state["stage"] == "answer_generation"
        assert set(next_state["intent_evidence"]) == {"intent_1", "intent_2", "intent_3"}
        assert all(next_state["intent_evidence"].values())
        assert len(next_state["evidence"]) == 3
    finally:
        app.dependency_overrides.clear()


def test_failed_semantic_planning_preserves_deterministic_meeting_count(monkeypatch):
    intent_plan = [
        {
            "id": "meeting_count",
            "type": "meeting_count",
            "label": "Meeting count",
            "execution": "deterministic_metadata",
        },
        {
            "id": "decisions",
            "type": "decisions",
            "label": "Decisions",
            "execution": "grounded_semantic",
        },
    ]
    deterministic_result = {
        "answer": "There were 2 meetings recorded today.",
        "citations": [
            {
                "evidence_id": "META-COUNT",
                "source_type": "meeting_metadata",
                "source_record_id": "created_at:today",
            }
        ],
        "confidence": "high",
        "abstained": False,
    }
    workflow_state = {
        "stage": "intent_planning",
        "question": "How many meetings today and what decisions were made?",
        "intent_plan": intent_plan,
        "deterministic_result": deterministic_result,
        "model": "qwen2.5:7b",
        "embedding_model": "nomic-embed-text",
        "scope": "full_library",
        "meeting_ids": [],
    }
    assistant_repo = FakeAssistantRepository(
        {
            "id": JOB_ID,
            "operation": "ask",
            "status": "waiting_inference",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": {
                "local_inference_job_id": INFERENCE_ID,
                "workflow_state": workflow_state,
            },
            "error_code": None,
        }
    )
    inference_repo = FakeInferenceRepository(status="failed")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "succeeded"
        result = body["result"]
        assert "There were 2 meetings recorded today." in result["answer"]
        assert "couldn't complete this part" in result["answer"]
        assert result["intent_results"] == [
            {"intent_id": "meeting_count", "status": "completed"},
            {"intent_id": "decisions", "status": "unavailable"},
        ]
        assert result["citations"][0]["source_type"] == "meeting_metadata"
        assert result["abstained"] is False
        assert assistant_repo.calls[0][0] == "complete_from_inference"
    finally:
        app.dependency_overrides.clear()


class MalformedPlannerInferenceRepository(FakeInferenceRepository):
    def get(self, job_id):
        assert job_id == INFERENCE_ID
        return {
            "status": "succeeded",
            "result": {"response": {"choices": [{"message": {"content": "not valid JSON"}}]}},
        }


def test_malformed_intent_plan_preserves_deterministic_result(monkeypatch):
    intent_plan = [
        {
            "id": "meeting_count",
            "type": "meeting_count",
            "label": "Meeting count",
            "execution": "deterministic_metadata",
        },
        {
            "id": "decisions",
            "type": "decisions",
            "label": "Decisions",
            "execution": "grounded_semantic",
        },
    ]
    deterministic_result = {
        "answer": "There were 2 meetings recorded today.",
        "citations": [
            {
                "evidence_id": "META-COUNT",
                "source_type": "meeting_metadata",
                "source_record_id": "created_at:today",
            }
        ],
        "confidence": "high",
        "abstained": False,
    }
    workflow_state = {
        "stage": "intent_planning",
        "question": "How many meetings today and what decisions were made?",
        "intent_plan": intent_plan,
        "deterministic_result": deterministic_result,
        "model": "qwen2.5:7b",
        "embedding_model": "nomic-embed-text",
        "scope": "full_library",
        "meeting_ids": [],
    }
    assistant_repo = FakeAssistantRepository(
        {
            "id": JOB_ID,
            "operation": "ask",
            "status": "waiting_inference",
            "created_at": "2026-12-14T00:00:00Z",
            "updated_at": "2026-12-14T00:00:00Z",
            "completed_at": None,
            "result": {
                "local_inference_job_id": INFERENCE_ID,
                "workflow_state": workflow_state,
            },
            "error_code": None,
        }
    )
    inference_repo = MalformedPlannerInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "succeeded"
        result = body["result"]
        assert "There were 2 meetings recorded today." in result["answer"]
        assert "couldn't understand and route this request reliably" in result["answer"]
        assert result["intent_results"] == [
            {"intent_id": "meeting_count", "status": "completed"},
            {"intent_id": "decisions", "status": "unavailable"},
        ]
        assert result["citations"][0]["source_type"] == "meeting_metadata"
        assert result["abstained"] is False
    finally:
        app.dependency_overrides.clear()


def test_multi_intent_scopes_stay_within_selected_meetings_when_one_retrieval_fails(monkeypatch):
    from types import SimpleNamespace

    selected_one = "33333333-3333-4333-8333-333333333333"
    selected_two = "44444444-4444-4444-8444-444444444444"
    outside = "99999999-9999-4999-8999-999999999999"

    class ScopedLibrary(FakeLibraryRepository):
        def __init__(self):
            self.scope_calls = []

        def get_meetings_between(self, owner_id, start, end, limit):
            assert owner_id == OWNER
            assert start.tzinfo is not None and end.tzinfo is not None
            assert limit == 1000
            self.scope_calls.append((start, end))
            meeting_ids = (
                [selected_one, outside]
                if len(self.scope_calls) == 1
                else [
                    selected_two,
                    outside,
                ]
            )
            return {"meetings": [{"id": meeting_id} for meeting_id in meeting_ids]}

    class ScopedAssistant(FakeAssistantRepository):
        def __init__(self):
            workflow_state = {
                "stage": "query_embedding",
                "question": "Summarise decisions, risks and key points.",
                "model": "qwen2.5:7b",
                "embedding_model": "nomic-embed-text",
                "scope": "selected_meetings",
                "meeting_ids": [selected_one, selected_two],
                "intent_plan": [
                    {
                        "id": "date_intent",
                        "type": "decisions",
                        "query": "What decisions were made on this date?",
                        "execution": "grounded_semantic",
                        "scope": {
                            "kind": "date_range",
                            "start_date": "2026-12-15",
                            "end_date": "2026-12-15",
                        },
                    },
                    {
                        "id": "relative_intent",
                        "type": "risks",
                        "query": "What risks were raised today?",
                        "execution": "grounded_semantic",
                        "scope": {"kind": "relative_day", "relative_day": "today"},
                    },
                    {
                        "id": "all_time_intent",
                        "type": "summaries",
                        "query": "Summarise the key points.",
                        "execution": "grounded_semantic",
                        "scope": {"kind": "all_time"},
                    },
                ],
            }
            super().__init__(
                {
                    "id": JOB_ID,
                    "operation": "ask",
                    "status": "waiting_inference",
                    "created_at": "2026-12-14T00:00:00Z",
                    "updated_at": "2026-12-14T00:00:00Z",
                    "completed_at": None,
                    "result": {
                        "local_inference_job_id": INFERENCE_ID,
                        "workflow_state": workflow_state,
                    },
                    "error_code": None,
                }
            )
            self.scope_search_calls = []

        def search_chunks(self, owner_id, embedding, embedding_model, meeting_ids, limit):
            assert owner_id == OWNER
            assert embedding_model == "nomic-embed-text"
            assert len(embedding) == 768
            assert limit == 80
            self.scope_search_calls.append(list(meeting_ids) if meeting_ids is not None else None)
            if len(self.scope_search_calls) == 1:
                raise RuntimeError("intent-specific semantic retrieval failure")
            meeting_id = meeting_ids[0]
            return [
                {
                    "evidence_id": f"semantic-{len(self.scope_search_calls)}",
                    "meeting_id": meeting_id,
                    "title": "Scoped meeting",
                    "start_seconds": 5,
                    "end_seconds": 10,
                    "content": f"Grounded evidence for intent {len(self.scope_search_calls)}.",
                }
            ]

    class ThreeEmbeddingInference(FakeInferenceRepository):
        CHAT_ID = "77777777-7777-4777-8777-777777777777"

        def enqueue(self, request, owner_id, operation, idempotency_key, priority):
            self.enqueued.append((request, operation, idempotency_key, priority))
            assert operation == "chat_completions"
            return self.CHAT_ID

        def get(self, job_id):
            assert job_id == INFERENCE_ID
            return {
                "status": "succeeded",
                "result": {
                    "response": {
                        "data": [
                            {"index": 0, "embedding": [0.1] * 768},
                            {"index": 1, "embedding": [0.2] * 768},
                            {"index": 2, "embedding": [0.3] * 768},
                        ]
                    }
                },
            }

    assistant_repo = ScopedAssistant()
    inference_repo = ThreeEmbeddingInference(status="queued")
    library = ScopedLibrary()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: library
    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: SimpleNamespace(
            meeting_embedding_model="nomic-embed-text",
            meeting_notes_model="qwen2.5:7b",
            supabase_url=None,
            supabase_service_role_key=None,
        ),
    )

    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v1/assistant/jobs/{JOB_ID}",
            headers={"Authorization": "Bearer test-token"},
        )

        assert response.status_code == 200
        assert response.json()["status"] == "waiting_inference"
        assert assistant_repo.scope_search_calls == [
            [selected_one],
            [selected_two],
            [selected_one, selected_two],
        ]
        assert len(library.scope_calls) == 2

        transition = assistant_repo.calls[-1]
        assert transition[0] == "advance_inference"
        next_state = transition[-1]
        assert next_state["stage"] == "answer_generation"
        assert next_state["retrieval_counts"]["semantic"] == 2
        assert set(next_state["intent_evidence"]) == {
            "date_intent",
            "relative_intent",
            "all_time_intent",
        }
        assert all(next_state["intent_evidence"].values())
        assert next_state["evidence"]
        assert {item["meeting_id"] for item in next_state["evidence"]}.issubset(
            {selected_one, selected_two}
        )
    finally:
        app.dependency_overrides.clear()


def test_assignee_specific_ask_includes_suggested_and_confirmed_actions_with_timestamps(
    monkeypatch,
):
    from types import SimpleNamespace

    meeting_id = "33333333-3333-4333-8333-333333333333"
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)

    class FakeCommitmentStore:
        def list_for_meetings(self, owner_id, meeting_ids, limit, include_suggested=False):
            assert owner_id == OWNER
            assert meeting_ids == [meeting_id]
            assert limit == 50
            assert include_suggested is True
            return [
                {
                    "id": "suggested-sorab",
                    "meeting_id": meeting_id,
                    "text": "Research physical AI with Gartner",
                    "assignee": "Sorab",
                    "status": "open",
                    "review_state": "suggested",
                    "evidence_start_seconds": 512.98,
                },
                {
                    "id": "confirmed-sorab",
                    "meeting_id": meeting_id,
                    "text": "Send the proposal",
                    "assignee": "Sorab",
                    "status": "open",
                    "review_state": "confirmed",
                    "evidence_start_seconds": 339.14,
                },
                {
                    "id": "suggested-team",
                    "meeting_id": meeting_id,
                    "text": "Prepare the demo",
                    "assignee": "Team",
                    "status": "open",
                    "review_state": "suggested",
                    "evidence_start_seconds": 600,
                },
            ]

    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://supabase.local",
            supabase_service_role_key="service-role",
            meeting_notes_model="qwen2.5:7b",
            meeting_embedding_model="nomic-embed-text",
        ),
    )
    monkeypatch.setattr(
        assistant_jobs,
        "CommitmentRepository",
        lambda *_args, **_kwargs: FakeCommitmentStore(),
    )
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={
                "question": (
                    "List the two actions assigned to Sorab in the High-Tech Client Strategy "
                    "Discussion meeting, including their timestamps"
                ),
                "meeting_id": meeting_id,
            },
            headers={"Authorization": "Bearer test-token"},
        )
        assert response.status_code == 202
        result = response.json()["result"]
        assert "Research physical AI with Gartner" in result["answer"]
        assert "Send the proposal" in result["answer"]
        assert "Suggested · pending review" in result["answer"]
        assert "Confirmed" in result["answer"]
        assert "Timestamp: 08:33" in result["answer"]
        assert "Timestamp: 05:39" in result["answer"]
        assert "Prepare the demo" not in result["answer"]
        assert result["todo_count"] == 2
        assert inference_repo.enqueued == []
    finally:
        app.dependency_overrides.clear()

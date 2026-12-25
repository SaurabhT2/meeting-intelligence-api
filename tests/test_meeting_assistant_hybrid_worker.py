from types import SimpleNamespace
from typing import Any

from app.jobs.assistant_job_repository import ClaimedMeetingAssistantJob
from app.worker.meeting_assistant import MeetingAssistantWorker


class HybridQueue:
    def __init__(self):
        self.completed = []
        self.indexed = []

    def claim_next(self, worker_id: str, lease_seconds: int):
        return ClaimedMeetingAssistantJob(
            job_id="hybrid-job",
            owner_id="owner-1",
            meeting_ids=["meeting-1"],
            question="When will we ship?",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
        )

    def renew_lease(self, *args: Any):
        return None

    def get_chunk_hashes(self, owner_id, meeting_id, embedding_model):
        assert owner_id == "owner-1"
        return {}

    def upsert_chunks(self, owner_id, meeting_id, embedding_model, chunks, chunk_count):
        self.indexed.extend(chunks)
        assert chunk_count == 1

    def search_chunks(self, owner_id, embedding, embedding_model, meeting_ids, limit=80):
        return [
            {
                "evidence_id": "meeting-1:0",
                "meeting_id": "meeting-1",
                "title": "Planning",
                "start_seconds": 5.0,
                "end_seconds": 9.0,
                "text": "We agreed to ship Friday.",
                "similarity": 0.99,
            }
        ]

    def complete(self, *args: Any):
        self.completed.append(args)

    def fail(self, *args: Any):
        raise AssertionError(f"Unexpected worker failure: {args}")


class HybridMeetings:
    def get_meeting(self, owner_id, meeting_id):
        assert owner_id == "owner-1"
        return {
            "meeting_id": meeting_id,
            "title": "Planning",
            "segments": [{"start": 5.0, "end": 9.0, "text": "We agreed to ship Friday."}],
        }


class FakeEmbeddings:
    def __init__(self):
        self.inputs = []

    def embed(self, texts):
        self.inputs.append(list(texts))
        return [[0.1] * 768 for _ in texts]


class HybridQAService:
    def answer(self, question, evidence, model_override=None):
        assert question == "When will we ship?"
        assert evidence[0]["text"] == "We agreed to ship Friday."
        return {"answer": "Friday.", "citations": [], "confidence": "high"}


def test_assistant_worker_indexes_and_uses_hybrid_retrieval(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_embedding_batch_size=16,
        ),
    )
    queue = HybridQueue()
    worker = MeetingAssistantWorker(
        queue,
        HybridMeetings(),
        HybridQAService(),
        worker_id="hybrid-worker",
        embedding_service=FakeEmbeddings(),
        embedding_model="nomic-embed-text",
    )

    assert worker.run_once() is True
    assert len(queue.indexed) == 1
    assert queue.indexed[0]["embedding"] == [0.1] * 768
    assert queue.completed[0][2]["retrieval_mode"] == "hybrid"


class IndexQueue(HybridQueue):
    def claim_next(self, worker_id: str, lease_seconds: int):
        from app.jobs.assistant_job_repository import ClaimedMeetingAssistantJob

        return ClaimedMeetingAssistantJob(
            job_id="index-job",
            owner_id="owner-1",
            meeting_ids=["meeting-1"],
            question="Index selected meetings",
            requested_model=None,
            attempt_count=1,
            max_attempts=3,
            operation="index",
        )


class UnexpectedQAService:
    def answer(self, *args, **kwargs):
        raise AssertionError("Index-only jobs must not invoke the answer model")


def test_assistant_worker_runs_index_only_job_without_model_inference(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_embedding_batch_size=16,
        ),
    )
    queue = IndexQueue()
    worker = MeetingAssistantWorker(
        queue,
        HybridMeetings(),
        UnexpectedQAService(),
        worker_id="index-worker",
        embedding_service=FakeEmbeddings(),
        embedding_model="nomic-embed-text",
    )

    assert worker.run_once() is True
    result = queue.completed[0][2]
    assert result["operation"] == "index"
    assert result["meeting_count"] == 1
    assert result["chunk_count"] == 1
    assert result["new_or_updated_chunk_count"] == 1


class AlreadyIndexedQueue(IndexQueue):
    def __init__(self):
        super().__init__()
        self.upsert_calls = []

    def get_chunk_hashes(self, owner_id: str, meeting_id: str, embedding_model: str):
        from app.services.meeting_embeddings import build_meeting_chunks

        chunks = build_meeting_chunks(HybridMeetings().get_meeting(owner_id, meeting_id))
        return {chunk["chunk_index"]: chunk["content_hash"] for chunk in chunks}

    def upsert_chunks(self, owner_id, meeting_id, embedding_model, chunks, chunk_count):
        self.upsert_calls.append((chunks, chunk_count))


class UnexpectedEmbeddings:
    def embed(self, texts):
        raise AssertionError("Unchanged semantic chunks must not be embedded again")


def test_index_only_job_is_idempotent_for_unchanged_transcript(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_embedding_batch_size=16,
        ),
    )
    queue = AlreadyIndexedQueue()
    worker = MeetingAssistantWorker(
        queue,
        HybridMeetings(),
        UnexpectedQAService(),
        worker_id="index-worker",
        embedding_service=UnexpectedEmbeddings(),
        embedding_model="nomic-embed-text",
    )

    assert worker.run_once() is True
    assert queue.upsert_calls == [([], 1)]
    result = queue.completed[0][2]
    assert result["operation"] == "index"
    assert result["new_or_updated_chunk_count"] == 0


def test_assistant_worker_uses_multilingual_document_and_query_prefixes(monkeypatch):
    from app.worker import meeting_assistant

    monkeypatch.setattr(
        meeting_assistant,
        "get_settings",
        lambda: SimpleNamespace(
            worker_lease_seconds=300,
            worker_heartbeat_seconds=60,
            worker_retry_delay_seconds=30,
            meeting_embedding_batch_size=16,
        ),
    )
    queue = HybridQueue()
    embeddings = FakeEmbeddings()
    worker = MeetingAssistantWorker(
        queue,
        HybridMeetings(),
        HybridQAService(),
        worker_id="multilingual-worker",
        embedding_service=embeddings,
        embedding_model="nomic-embed-text-v2-moe",
    )

    assert worker.run_once() is True
    assert embeddings.inputs == [
        ["search_document: We agreed to ship Friday."],
        ["search_query: When will we ship?"],
    ]

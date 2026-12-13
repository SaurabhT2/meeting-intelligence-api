import pytest

from app.services.local_inference_client import LocalInferenceHTTPClient


class FakeRepository:
    def __init__(self, result):
        self.result = result
        self.enqueued = []

    def enqueue(self, request, operation):
        self.enqueued.append((request, operation))
        return "job-1"

    def get(self, job_id):
        return {"status": "succeeded", "result": self.result}


def test_chat_completion_is_enqueued_and_returns_raw_ollama_response():
    body = {"model": "qwen2.5:7b", "choices": [{"message": {"content": "{\"ok\":true}"}}]}
    repo = FakeRepository({"response": body})
    client = LocalInferenceHTTPClient(repo, poll_interval_seconds=0)
    response = client.post(
        "http://local/v1/chat/completions",
        json={"model": "qwen2.5:7b", "messages": [{"role": "user", "content": "hello"}]},
    )
    assert repo.enqueued[0][1] == "chat_completions"
    assert response.json() == body


def test_native_embeddings_request_is_marked_for_local_agent_endpoint():
    body = {"model": "nomic-embed-text", "embeddings": [[0.1, 0.2]]}
    repo = FakeRepository({"response": body})
    client = LocalInferenceHTTPClient(repo, poll_interval_seconds=0)
    response = client.post(
        "http://local/api/embed",
        json={"model": "nomic-embed-text", "input": ["hello"], "truncate": True},
    )
    assert repo.enqueued[0][1] == "embeddings"
    assert repo.enqueued[0][0]["api_endpoint"] == "/api/embed"
    assert response.json() == body


def test_unsupported_endpoint_is_rejected_before_queueing():
    repo = FakeRepository({"response": {}})
    with pytest.raises(ValueError, match="Unsupported local inference endpoint"):
        LocalInferenceHTTPClient(repo).post("http://local/generate", json={"model": "m"})
    assert repo.enqueued == []

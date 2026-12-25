import httpx

from app.services.meeting_embeddings import (
    OllamaEmbeddingService,
    build_meeting_chunks,
    configured_embedding_model,
    fuse_evidence,
    prepare_embedding_inputs,
    validate_embedding_response,
)


def test_ollama_embedding_service_uses_private_api_embed_endpoint():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://ollama.local:11436/api/embed"
        assert request.read()
        return httpx.Response(200, json={"embeddings": [[0.25] * 768]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    service = OllamaEmbeddingService(
        "http://ollama.local:11436/v1",
        "nomic-embed-text",
        client=client,
    )

    vectors = service.embed(["What did we decide?"])

    assert len(vectors) == 1
    assert len(vectors[0]) == 768
    assert vectors[0][0] == 0.25


def test_build_meeting_chunks_preserves_timestamps_and_content_hash():
    meeting = {
        "meeting_id": "meeting-1",
        "title": "Launch planning",
        "segments": [
            {"start": 10.0, "end": 12.0, "text": "We agreed on the launch."},
            {"start": 13.0, "end": 16.0, "text": "The target date is Friday."},
        ],
    }

    chunks = build_meeting_chunks(meeting, max_chars=1200)

    assert len(chunks) == 1
    assert chunks[0]["start_seconds"] == 10.0
    assert chunks[0]["end_seconds"] == 16.0
    assert "launch" in chunks[0]["text"]
    assert len(chunks[0]["content_hash"]) == 64


def test_build_meeting_chunks_falls_back_to_transcript_without_segments():
    chunks = build_meeting_chunks(
        {"meeting_id": "meeting-2", "transcript": "A" * 2500},
        max_chars=1000,
    )

    assert [len(chunk["text"]) for chunk in chunks] == [1000, 1000, 500]
    assert all(chunk["start_seconds"] is None for chunk in chunks)


def test_fuse_evidence_combines_lexical_and_semantic_rankings():
    lexical = [
        {"evidence_id": "m1:0", "meeting_id": "m1", "text": "Launch date Friday."},
        {"evidence_id": "m1:1", "meeting_id": "m1", "text": "Owner is Maya."},
    ]
    semantic = [
        {"evidence_id": "m1:1", "meeting_id": "m1", "text": "Owner is Maya.", "similarity": 0.9},
        {
            "evidence_id": "m2:0",
            "meeting_id": "m2",
            "text": "Release date Friday.",
            "similarity": 0.8,
        },
    ]

    fused = fuse_evidence(lexical, semantic)

    assert len(fused) == 3
    assert fused[0]["evidence_id"] == "m1:1"
    assert {item["evidence_id"] for item in fused} == {"m1:0", "m1:1", "m2:0"}


def test_fuse_evidence_keeps_semantic_results_when_lexical_retrieval_is_empty():
    semantic = [
        {
            "evidence_id": "meeting-7:2",
            "meeting_id": "meeting-7",
            "title": "Delivery review",
            "start_seconds": 42.0,
            "end_seconds": 48.0,
            "text": "We agreed to ship Friday.",
            "similarity": 0.94,
        }
    ]

    fused = fuse_evidence([], semantic)

    assert fused == semantic


def test_validate_embedding_response_accepts_exact_batch_and_dimensions():
    vectors = validate_embedding_response(
        {"embeddings": [[0.1, 0.2], [0.3, 0.4]]}, expected_count=2, dimensions=2
    )
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]


def test_validate_embedding_response_rejects_wrong_batch_count():
    import pytest

    with pytest.raises(RuntimeError, match="unexpected embedding batch"):
        validate_embedding_response({"embeddings": [[0.1]]}, expected_count=2, dimensions=1)


def test_validate_embedding_response_rejects_wrong_dimensions_and_non_finite_values():
    import pytest

    with pytest.raises(RuntimeError, match="dimension mismatch"):
        validate_embedding_response({"embeddings": [[0.1, 0.2]]}, 1, dimensions=3)
    with pytest.raises(RuntimeError, match="non-finite"):
        validate_embedding_response({"embeddings": [[float("nan")]]}, 1, dimensions=1)


def test_validate_embedding_response_rejects_non_numeric_values():
    import pytest

    with pytest.raises(RuntimeError, match="non-numeric"):
        validate_embedding_response({"embeddings": [["not-a-number"]]}, 1, dimensions=1)


def test_validate_embedding_response_accepts_openai_compatible_local_agent_shape():
    vectors = validate_embedding_response(
        {
            "object": "list",
            "data": [
                {"index": 1, "object": "embedding", "embedding": [0.3, 0.4]},
                {"index": 0, "object": "embedding", "embedding": [0.1, 0.2]},
            ],
        },
        expected_count=2,
        dimensions=2,
    )

    assert vectors == [[0.1, 0.2], [0.3, 0.4]]


def test_validate_embedding_response_rejects_non_contiguous_openai_indexes():
    import pytest

    with pytest.raises(RuntimeError, match="non-contiguous"):
        validate_embedding_response(
            {"data": [{"index": 1, "embedding": [0.1]}]},
            expected_count=1,
            dimensions=1,
        )


def test_multilingual_embedding_inputs_use_model_task_prefixes():
    model = "nomic-embed-text-v2-moe:latest"
    assert prepare_embedding_inputs(["meeting text"], model, task="document") == [
        "search_document: meeting text"
    ]
    assert prepare_embedding_inputs(["question text"], model, task="query") == [
        "search_query: question text"
    ]


def test_legacy_embedding_inputs_remain_unchanged():
    assert prepare_embedding_inputs(
        ["meeting text"], "nomic-embed-text", task="document"
    ) == ["meeting text"]
    assert prepare_embedding_inputs(
        ["question text"], "nomic-embed-text", task="query"
    ) == ["question text"]


def test_multilingual_embedding_model_is_opt_in():
    from types import SimpleNamespace

    settings = SimpleNamespace(
        meeting_embedding_model="nomic-embed-text",
        meeting_multilingual_embedding_model="nomic-embed-text-v2-moe",
        meeting_multilingual_embeddings_enabled=False,
    )
    assert configured_embedding_model(settings) == "nomic-embed-text"
    settings.meeting_multilingual_embeddings_enabled = True
    assert configured_embedding_model(settings) == "nomic-embed-text-v2-moe"

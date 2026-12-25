import hashlib
import math
from typing import Any

import httpx


MULTILINGUAL_EMBEDDING_MODEL = "nomic-embed-text-v2-moe"


def configured_embedding_model(settings: Any) -> str:
    """Resolve the opt-in multilingual model without changing the legacy default."""
    if getattr(settings, "meeting_multilingual_embeddings_enabled", False):
        return str(
            getattr(settings, "meeting_multilingual_embedding_model", MULTILINGUAL_EMBEDDING_MODEL)
        )
    return str(settings.meeting_embedding_model)


def prepare_embedding_inputs(texts: list[str], model: str, task: str) -> list[str]:
    """Apply Nomic v2 task prefixes; preserve legacy model input unchanged."""
    if task not in {"document", "query"}:
        raise ValueError("Embedding task must be 'document' or 'query'.")
    model_name = model.split(":", 1)[0].strip().lower()
    if model_name != MULTILINGUAL_EMBEDDING_MODEL:
        return list(texts)
    prefix = "search_document: " if task == "document" else "search_query: "
    return [f"{prefix}{text}" for text in texts]


class OllamaEmbeddingService:
    """Local Ollama embeddings over the private Windows/WSL relay."""

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout_seconds: int = 120,
        dimensions: int = 768,
        client: httpx.Client | None = None,
    ) -> None:
        if not base_url or not model:
            raise ValueError("Ollama base URL and embedding model are required.")
        self.model = model
        self.dimensions = dimensions
        endpoint = base_url.rstrip("/")
        if endpoint.endswith("/v1"):
            endpoint = endpoint[:-3]
        self.endpoint = f"{endpoint}/api/embed"
        self.client = client or httpx.Client(timeout=timeout_seconds)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self.client.post(
            self.endpoint,
            json={"model": self.model, "input": texts, "truncate": True},
        )
        response.raise_for_status()
        payload = response.json()
        return validate_embedding_response(payload, len(texts), self.dimensions)


def validate_embedding_response(
    payload: dict[str, Any], expected_count: int, dimensions: int = 768
) -> list[list[float]]:
    """Validate Ollama native or OpenAI-compatible embeddings before persistence."""
    if expected_count < 0 or dimensions <= 0:
        raise ValueError("Embedding validation bounds are invalid.")

    embeddings = payload.get("embeddings")
    if not isinstance(embeddings, list):
        # The Local Agent uses Ollama's OpenAI-compatible /v1/embeddings response:
        # {"data": [{"index": 0, "embedding": [...], "object": "embedding"}]}.
        data = payload.get("data")
        if isinstance(data, list):
            indexed: list[tuple[int, Any]] = []
            for position, item in enumerate(data):
                if not isinstance(item, dict):
                    raise RuntimeError("Ollama returned an invalid embedding item.")
                index = item.get("index", position)
                if not isinstance(index, int) or index < 0:
                    raise RuntimeError("Ollama returned an invalid embedding index.")
                indexed.append((index, item.get("embedding")))
            indexed.sort(key=lambda entry: entry[0])
            if [index for index, _ in indexed] != list(range(len(indexed))):
                raise RuntimeError("Ollama returned non-contiguous embedding indexes.")
            embeddings = [vector for _, vector in indexed]

    if not isinstance(embeddings, list) or len(embeddings) != expected_count:
        raise RuntimeError("Ollama returned an unexpected embedding batch.")
    output: list[list[float]] = []
    for vector in embeddings:
        if not isinstance(vector, list) or len(vector) != dimensions:
            raise RuntimeError(f"Embedding dimension mismatch; expected {dimensions}.")
        try:
            values = [float(value) for value in vector]
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError("Ollama returned a non-numeric embedding value.") from exc
        if not all(math.isfinite(value) for value in values):
            raise RuntimeError("Ollama returned a non-finite embedding value.")
        output.append(values)
    return output


def build_meeting_chunks(meeting: dict[str, Any], max_chars: int = 1200) -> list[dict[str, Any]]:
    """Group timestamped transcript segments into stable, cacheable retrieval chunks."""
    meeting_id = str(meeting["meeting_id"])
    title = str(meeting.get("title") or "Untitled meeting")
    segments = meeting.get("segments") or []
    pieces: list[tuple[str, float | None, float | None]] = []

    for segment in segments:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        start = segment.get("start_seconds", segment.get("start"))
        end = segment.get("end_seconds", segment.get("end"))
        start_value = float(start) if start is not None else None
        end_value = float(end) if end is not None else None
        for offset in range(0, len(text), max_chars):
            pieces.append((text[offset : offset + max_chars], start_value, end_value))

    if not pieces:
        transcript = str(meeting.get("transcript") or "").strip()
        pieces = [
            (transcript[offset : offset + max_chars], None, None)
            for offset in range(0, len(transcript), max_chars)
        ]

    chunks: list[dict[str, Any]] = []
    buffer: list[str] = []
    buffer_start: float | None = None
    buffer_end: float | None = None

    def flush() -> None:
        nonlocal buffer, buffer_start, buffer_end
        text = " ".join(buffer).strip()
        if not text:
            return
        index = len(chunks)
        digest_input = f"{title}\n{buffer_start}\n{buffer_end}\n{text}"
        chunks.append(
            {
                "evidence_id": f"{meeting_id}:{index}",
                "meeting_id": meeting_id,
                "chunk_index": index,
                "title": title,
                "text": text,
                "start_seconds": buffer_start,
                "end_seconds": buffer_end,
                "content_hash": hashlib.sha256(digest_input.encode("utf-8")).hexdigest(),
            }
        )
        buffer = []
        buffer_start = None
        buffer_end = None

    for text, start, end in pieces:
        if buffer and sum(len(part) for part in buffer) + len(text) + 1 > max_chars:
            flush()
        if not buffer:
            buffer_start = start
        if end is not None:
            buffer_end = end
        buffer.append(text)
    flush()
    return chunks


def fuse_evidence(
    lexical: list[dict[str, Any]],
    semantic: list[dict[str, Any]],
    limit: int = 60,
) -> list[dict[str, Any]]:
    """Reciprocal-rank fusion over matching meeting/chunk identifiers."""
    if not semantic:
        return lexical[:limit]
    combined: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}
    first_seen: dict[str, int] = {}
    sequence = 0

    for ranking in (lexical, semantic):
        for rank, item in enumerate(ranking, start=1):
            key = str(item.get("evidence_id") or "")
            if not key:
                continue
            if key not in combined:
                combined[key] = dict(item)
                first_seen[key] = sequence
                sequence += 1
            else:
                # Keep the richer timestamped/source record regardless of retrieval path.
                for field in ("meeting_id", "title", "start_seconds", "end_seconds", "text"):
                    if item.get(field) is not None:
                        combined[key][field] = item[field]
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)

    ordered = sorted(
        combined,
        key=lambda key: (-scores[key], first_seen[key]),
    )
    return [combined[key] for key in ordered[:limit]]

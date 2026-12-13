"""OpenAI-compatible HTTP facade backed by the API-owned local inference queue."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.jobs.local_inference_repository import LocalInferenceJobRepository


class LocalInferenceHTTPClient:
    """Submits model requests to Supabase; Local Agent executes them and returns raw responses.

    This synchronous adapter preserves existing service contracts while the API workflow
    is migrated to resumable Vercel invocations. It must not be used with a short serverless
    execution budget; production callers should use the durable async workflow interface.
    """

    def __init__(
        self,
        repository: LocalInferenceJobRepository,
        timeout_seconds: float = 240.0,
        poll_interval_seconds: float = 1.0,
    ) -> None:
        self.repository = repository
        self.timeout_seconds = timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds

    def post(self, url: str, *, json: dict[str, Any], headers: dict[str, str] | None = None):
        path = urlsplit(url).path.rstrip("/")
        if path.endswith("/chat/completions"):
            operation = "chat_completions"
            request = dict(json)
        elif path.endswith("/api/embed"):
            operation = "embeddings"
            request = {**json, "api_endpoint": "/api/embed"}
        elif path.endswith("/embeddings"):
            operation = "embeddings"
            request = dict(json)
        else:
            raise ValueError(f"Unsupported local inference endpoint: {path}")

        job_id = self.repository.enqueue(request, operation)
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            job = self.repository.get(job_id)
            if job is None:
                raise RuntimeError("LOCAL_INFERENCE_JOB_NOT_FOUND")
            if job["status"] == "succeeded":
                result = job.get("result") or {}
                body = result.get("response")
                if not isinstance(body, dict):
                    raise RuntimeError("LOCAL_INFERENCE_RESPONSE_INVALID")
                return httpx.Response(200, json=body, request=httpx.Request("POST", url))
            if job["status"] == "failed":
                raise RuntimeError(f"LOCAL_INFERENCE_FAILED:{job.get('error_code') or 'UNKNOWN'}")
            if job["status"] == "cancelled":
                raise RuntimeError("LOCAL_INFERENCE_CANCELLED")
            time.sleep(self.poll_interval_seconds)
        raise httpx.TimeoutException(
            "Timed out waiting for Local Agent inference.", request=httpx.Request("POST", url)
        )

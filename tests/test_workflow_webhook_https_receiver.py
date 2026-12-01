from __future__ import annotations

import hashlib
import hmac
import shutil
import socket
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

import app.jobs.workflow_worker as worker_module
from app.jobs.workflow_worker import WorkflowWorker


class ReceiverRepository:
    def __init__(self, claims: int = 1) -> None:
        self.claims = claims
        self.completed: list[tuple[str, str, int]] = []
        self.failed: list[tuple[str, str, int | None, str, bool]] = []

    def claim_webhook_delivery(self, worker_id: str) -> dict[str, Any] | None:
        if self.claims <= 0:
            return None
        self.claims -= 1
        return {
            "delivery": {"id": "delivery-acceptance-1"},
            "subscription": {"target_url": self.target_url},
            "event": {
                "id": "event-acceptance-1",
                "event_type": "action.execution_succeeded",
                "created_at": "2026-12-01T12:00:00Z",
                "owner_id": "owner-acceptance-1",
                "workflow_run_id": "run-acceptance-1",
                "action_id": "action-acceptance-1",
                "actor_type": "agent",
                "details": {"result": "accepted"},
                "evidence": [{"type": "test", "id": "evidence-1"}],
            },
            "secret": "local-https-receiver-test-secret",
        }

    def complete_webhook_delivery(self, delivery_id: str, worker_id: str, status_code: int) -> None:
        self.completed.append((delivery_id, worker_id, status_code))

    def fail_webhook_delivery(
        self,
        delivery_id: str,
        worker_id: str,
        status_code: int | None,
        error: str,
        retry: bool = True,
    ) -> None:
        self.failed.append((delivery_id, worker_id, status_code, error, retry))


@pytest.mark.skipif(
    shutil.which("openssl") is None,
    reason="OpenSSL is required for the local TLS fixture",
)
def test_worker_delivers_signed_webhook_over_verified_https_and_receiver_deduplicates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret = b"local-https-receiver-test-secret"
    state: dict[str, Any] = {"attempts": [], "processed_keys": set(), "event_ids": []}

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            supplied = self.headers.get("X-Meeting-Intelligence-Signature", "")
            expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
            idempotency_key = self.headers.get("Idempotency-Key", "")
            valid = hmac.compare_digest(supplied, expected)
            state["attempts"].append((idempotency_key, valid, body))
            if not valid or not idempotency_key:
                self.send_response(401)
                self.end_headers()
                return
            if idempotency_key not in state["processed_keys"]:
                state["processed_keys"].add(idempotency_key)
                import json

                state["event_ids"].append(json.loads(body)["id"])
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    cert_path = tmp_path / "receiver-cert.pem"
    key_path = tmp_path / "receiver-key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "1",
            "-subj",
            "/CN=receiver.example.test",
            "-addext",
            "subjectAltName=DNS:receiver.example.test",
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    target_url = f"https://receiver.example.test:{server.server_port}/receiver"
    monkeypatch.setattr(
        worker_module,
        "_validate_webhook_target",
        lambda url: ("127.0.0.1",),
    )
    repository = ReceiverRepository(claims=2)
    repository.target_url = target_url
    tls_client_context = ssl.create_default_context(cafile=str(cert_path))
    client = httpx.Client(
        verify=tls_client_context,
        follow_redirects=False,
        timeout=5.0,
    )
    worker = WorkflowWorker(repository, "https-receiver-acceptance", client=client)

    try:
        assert worker.process_webhook() is True
        assert worker.process_webhook() is True
        assert worker.process_webhook() is False
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert len(state["attempts"]) == 2
    assert all(valid for _, valid, _ in state["attempts"])
    assert [key for key, _, _ in state["attempts"]] == [
        "delivery-acceptance-1",
        "delivery-acceptance-1",
    ]
    assert state["event_ids"] == ["event-acceptance-1"]
    assert repository.completed == [
        ("delivery-acceptance-1", "https-receiver-acceptance", 204),
        ("delivery-acceptance-1", "https-receiver-acceptance", 204),
    ]
    assert repository.failed == []


def test_webhook_target_rejects_mixed_public_and_private_dns_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
    ]
    monkeypatch.setattr(
        worker_module.socket,
        "getaddrinfo",
        lambda *args, **kwargs: answers,
    )

    with pytest.raises(ValueError, match="non-public IP"):
        worker_module._validate_webhook_target("https://receiver.example.test/hook")


@pytest.mark.parametrize(
    ("status_code", "should_retry"),
    [(503, True), (429, True), (408, True), (400, False), (302, False)],
)
def test_webhook_failure_classifies_retry_and_does_not_follow_redirects(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    should_retry: bool,
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            status_code,
            headers={"Location": "https://redirect.example.test/collect"},
        )

    monkeypatch.setattr(
        worker_module,
        "_validate_webhook_target",
        lambda url: ("8.8.8.8",),
    )
    repository = ReceiverRepository(claims=1)
    repository.target_url = "https://receiver.example.test/hook"
    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    worker = WorkflowWorker(repository, "retry-acceptance", client=client)

    try:
        assert worker.process_webhook() is True
    finally:
        client.close()

    assert len(calls) == 1
    assert calls == ["https://8.8.8.8/hook"]
    assert repository.completed == []
    assert len(repository.failed) == 1
    assert repository.failed[0][2] == status_code
    assert repository.failed[0][4] is should_retry

import hashlib
import hmac
import json
import logging
import os
import socket
import time
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.jobs.workflow_repository import WorkflowRepository

logger = logging.getLogger("workflow-worker")


def _validate_webhook_target(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Webhook target must be an HTTPS URL.")
    host = parsed.hostname
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise ValueError("Webhook target resolves to a local hostname.")
    addresses = {
        item[4][0]
        for item in socket.getaddrinfo(
            host, parsed.port or 443, type=socket.SOCK_STREAM
        )
    }
    if not addresses:
        raise ValueError("Webhook target has no DNS address.")
    if any(not ip_address(address).is_global for address in addresses):
        raise ValueError("Webhook target resolves to a non-public IP address.")


class WorkflowWorker:
    """Executes approved internal actions and delivers signed owner webhooks."""

    def __init__(
        self,
        repository: WorkflowRepository,
        worker_id: str,
        client: httpx.Client | None = None,
    ) -> None:
        self.repository = repository
        self.worker_id = worker_id
        self.client = client or httpx.Client(timeout=12.0, follow_redirects=False)

    def process_action(self) -> bool:
        claimed = self.repository.claim_action(self.worker_id)
        if not claimed:
            return False
        action = claimed.get("action") or {}
        action_id = str(action.get("id") or "")
        try:
            if action.get("destination") != "internal":
                raise ValueError("External integrations are not enabled in the internal worker.")
            if action.get("action_type") != "prepare_follow_up_draft":
                raise ValueError("Unsupported internal workflow action type.")
            payload = action.get("payload") or {}
            draft = payload.get("draft")
            if not isinstance(draft, str) or not draft.strip():
                raise ValueError("Follow-up draft is empty.")
            result = {
                "draft": draft,
                "agent": payload.get("agent"),
                "ready_for_user_review": True,
                "external_send": False,
            }
            self.repository.complete_action(action_id, self.worker_id, result)
        except Exception as exc:
            self.repository.fail_action(
                action_id, self.worker_id, "WORKFLOW_ACTION_FAILED", str(exc), retry=False
            )
        return True

    def process_webhook(self) -> bool:
        claimed = self.repository.claim_webhook_delivery(self.worker_id)
        if not claimed:
            return False
        delivery = claimed.get("delivery") or {}
        subscription = claimed.get("subscription") or {}
        event = claimed.get("event") or {}
        delivery_id = str(delivery.get("id") or "")
        target_url = str(subscription.get("target_url") or "")
        secret = str(claimed.get("secret") or "")
        try:
            _validate_webhook_target(target_url)
            body = json.dumps(
                {
                    "id": event.get("id"),
                    "event": event.get("event_type"),
                    "created_at": event.get("created_at"),
                    "owner_id": event.get("owner_id"),
                    "workflow_run_id": event.get("workflow_run_id"),
                    "action_id": event.get("action_id"),
                    "actor_type": event.get("actor_type"),
                    "details": event.get("details") or {},
                    "evidence": event.get("evidence") or [],
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            signature = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            response = self.client.post(
                target_url,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Meeting-Intelligence-Event": str(event.get("event_type") or ""),
                    "X-Meeting-Intelligence-Signature": f"sha256={signature}",
                    "Idempotency-Key": delivery_id,
                },
            )
            if 200 <= response.status_code < 300:
                self.repository.complete_webhook_delivery(
                    delivery_id, self.worker_id, response.status_code
                )
            else:
                retry = response.status_code >= 500 or response.status_code in {408, 429}
                self.repository.fail_webhook_delivery(
                    delivery_id, self.worker_id, response.status_code,
                    f"Webhook returned HTTP {response.status_code}", retry,
                )
        except Exception as exc:
            self.repository.fail_webhook_delivery(
                delivery_id, self.worker_id, None, str(exc), True
            )
        return True

    def run_once(self) -> bool:
        processed_action = self.process_action()
        processed_webhook = self.process_webhook()
        return processed_action or processed_webhook

    def run_forever(self, poll_interval_seconds: int = 5) -> None:
        logger.info("Workflow worker %s started", self.worker_id)
        while True:
            try:
                if not self.run_once():
                    time.sleep(max(1, poll_interval_seconds))
            except KeyboardInterrupt:
                logger.info("Workflow worker stopped")
                return
            except Exception:
                logger.exception("Workflow worker iteration failed")
                time.sleep(max(1, poll_interval_seconds))


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required.")
    worker_id = os.getenv("WORKFLOW_WORKER_ID") or socket.gethostname()
    repository = WorkflowRepository(settings.supabase_url, settings.supabase_service_role_key)
    WorkflowWorker(repository, worker_id).run_forever(settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    main()

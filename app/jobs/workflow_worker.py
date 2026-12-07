import hashlib
import hmac
import json
import logging
import os
import socket
import time
from collections.abc import Callable
from ipaddress import ip_address
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.jobs.workflow_repository import WorkflowRepository
from app.providers.google_workspace import (
    create_google_calendar_event,
    ensure_fresh_access_token,
    send_gmail_message,
)

logger = logging.getLogger("workflow-worker")

CompensationAdapter = Callable[[dict, dict], dict]


def _validate_webhook_target(url: str) -> tuple[str, ...]:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Webhook target must be an HTTPS URL.")
    if parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Webhook target must not contain credentials or a fragment.")
    host = parsed.hostname
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise ValueError("Webhook target resolves to a local hostname.")
    try:
        port = parsed.port or 443
        host_ascii = host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Webhook target host or port is invalid.") from exc
    addresses = {
        ip_address(item[4][0]).compressed
        for item in socket.getaddrinfo(host_ascii, port, type=socket.SOCK_STREAM)
    }
    if not addresses:
        raise ValueError("Webhook target has no DNS address.")
    if any(not ip_address(address).is_global for address in addresses):
        raise ValueError("Webhook target resolves to a non-public IP address.")
    return tuple(sorted(addresses))


def _pinned_webhook_destination(url: str, address: str) -> tuple[str, str, str]:
    """Pin the TCP destination to the validated IP while preserving Host and TLS SNI."""
    parsed = urlsplit(url)
    host = parsed.hostname
    if host is None:
        raise ValueError("Webhook target must include a hostname.")
    host_ascii = host.encode("idna").decode("ascii")
    target_ip = ip_address(address)
    pinned_host = f"[{target_ip.compressed}]" if target_ip.version == 6 else target_ip.compressed
    port = parsed.port
    pinned_netloc = f"{pinned_host}:{port}" if port is not None else pinned_host
    host_header = f"[{host_ascii}]" if ":" in host_ascii else host_ascii
    if port is not None:
        host_header = f"{host_header}:{port}"
    pinned_url = parsed._replace(
        netloc=pinned_netloc,
        path=parsed.path or "/",
        fragment="",
    ).geturl()
    return pinned_url, host_header, host_ascii


class WorkflowWorker:
    """Executes approved internal actions, compensations and signed owner webhooks."""

    def __init__(
        self,
        repository: WorkflowRepository,
        worker_id: str,
        client: httpx.Client | None = None,
        compensation_adapters: dict[tuple[str, str], CompensationAdapter] | None = None,
    ) -> None:
        self.repository = repository
        self.worker_id = worker_id
        self.client = client or httpx.Client(
            timeout=12.0,
            follow_redirects=False,
            trust_env=False,
        )
        self.compensation_adapters = compensation_adapters or {}

    def _process_compensation(self, action: dict, action_id: str, payload: dict) -> None:
        owner_id = action.get("owner_id")
        original_action_id = payload.get("compensates_action_id")
        reason = payload.get("reason")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (owner_id, original_action_id, reason)
        ):
            raise ValueError("Compensation is missing its owner, original action, or reason.")

        original = self.repository.get_action(owner_id, original_action_id)
        if original is None:
            raise ValueError("Original workflow action was not found for this owner.")
        expected_type = f"compensate_{original.get('action_type', '')}"[:120]
        if action.get("action_type") != expected_type:
            raise ValueError("Compensation action type does not match its original action.")
        if action.get("destination") != original.get("destination"):
            raise ValueError("Compensation destination does not match its original action.")
        if original.get("status") != "succeeded":
            raise ValueError("Only a succeeded original action can be compensated.")
        if original.get("compensation_action_id") != action_id:
            raise ValueError("Compensation is not linked to the original action.")

        if (
            original.get("action_type") == "prepare_follow_up_draft"
            and action.get("destination") == "internal"
        ):
            result = self.repository.rollback_prepared_follow_up_draft(
                owner_id, original_action_id, action_id, self.worker_id, reason
            )
            self.repository.complete_action(action_id, self.worker_id, result)
            return

        adapter = self.compensation_adapters.get(
            (str(original.get("destination")), str(original.get("action_type")))
        )
        if adapter is None:
            outcome = "manual_required"
            adapter_result = {
                "reason": (
                    "No provider compensation adapter is configured. The original external "
                    "action remains successful and must be reconciled manually."
                ),
                "adapter_configured": False,
            }
        else:
            try:
                adapter_result = adapter(original, action)
                outcome = adapter_result.get("outcome")
                if outcome not in {"reversed", "manual_required"}:
                    raise ValueError("Compensation adapter returned an unsupported outcome.")
            except Exception as exc:
                # An inverse operation may have reached the provider before the response failed.
                # Never replay it automatically: preserve the original and require reconciliation.
                outcome = "manual_required"
                adapter_result = {
                    "reason": (
                        "Provider compensation outcome is ambiguous; automatic replay is blocked."
                    ),
                    "error_type": type(exc).__name__,
                }

        result = self.repository.complete_workflow_compensation(
            owner_id,
            original_action_id,
            action_id,
            self.worker_id,
            reason,
            outcome,
            adapter_result,
        )
        if outcome == "manual_required":
            self.repository.fail_action(
                action_id,
                self.worker_id,
                "COMPENSATION_MANUAL_REQUIRED",
                str(adapter_result.get("reason") or reason),
                retry=False,
            )
        else:
            self.repository.complete_action(action_id, self.worker_id, result)

    def process_action(self) -> bool:
        claimed = self.repository.claim_action(self.worker_id)
        if not claimed:
            return False
        action = claimed.get("action") or {}
        action_id = str(action.get("id") or "")
        try:
            action_type = action.get("action_type")
            payload = action.get("payload") or {}
            if isinstance(action_type, str) and action_type.startswith("compensate_"):
                self._process_compensation(action, action_id, payload)
            elif action.get("destination") in {"email", "calendar"}:
                self._execute_google_workspace_action(action, action_type, payload)
            elif action.get("destination") != "internal":
                raise ValueError("Unsupported external workflow destination.")
            elif action_type == "prepare_follow_up_draft":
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
            else:
                raise ValueError("Unsupported internal workflow action type.")
        except Exception as exc:
            self.repository.fail_action(
                action_id, self.worker_id, "WORKFLOW_ACTION_FAILED", str(exc), retry=False
            )
        return True

    def _execute_google_workspace_action(
        self, action: dict, action_type: str | None, payload: dict
    ) -> None:
        settings = get_settings()
        if not settings.google_oauth_client_id or not settings.google_oauth_client_secret:
            raise ValueError("Google Workspace OAuth is not configured on this worker.")

        owner_id = action.get("owner_id")
        if not isinstance(owner_id, str) or not owner_id:
            raise ValueError("Approved external action is missing its owner.")

        provider = "gmail" if action.get("destination") == "email" else "google_calendar"
        credentials_record = self.repository.get_google_credentials(owner_id, provider)
        credentials = credentials_record.get("credentials")
        if not isinstance(credentials, dict):
            raise ValueError("Google Workspace credentials are unavailable.")

        with httpx.Client(timeout=25.0, follow_redirects=False, trust_env=False) as client:
            fresh = ensure_fresh_access_token(
                client,
                credentials,
                settings.google_oauth_client_id,
                settings.google_oauth_client_secret,
            )
            if provider == "gmail":
                if action_type != "send_email":
                    raise ValueError("Unsupported Gmail action type.")
                recipient = payload.get("to")
                subject = payload.get("subject")
                body = payload.get("body")
                if not all(
                    isinstance(value, str) and value.strip() for value in (recipient, subject, body)
                ):
                    raise ValueError("Approved Gmail action requires recipient, subject and body.")
                result = send_gmail_message(
                    client,
                    fresh["access_token"],
                    recipient=recipient.strip(),
                    subject=subject.strip(),
                    body=body,
                    cc=payload.get("cc"),
                    reply_to=payload.get("reply_to"),
                )
            else:
                if action_type != "create_calendar_event":
                    raise ValueError("Unsupported Google Calendar action type.")
                summary = payload.get("summary")
                start = payload.get("start")
                end = payload.get("end")
                if not all(
                    isinstance(value, str) and value.strip() for value in (summary, start, end)
                ):
                    raise ValueError("Approved Calendar action requires summary, start and end.")
                result = create_google_calendar_event(
                    client,
                    fresh["access_token"],
                    summary=summary.strip(),
                    start=start,
                    end=end,
                    timezone=str(payload.get("timezone") or "UTC"),
                    description=payload.get("description"),
                    location=payload.get("location"),
                    attendees=payload.get("attendees"),
                    event_id=(
                        "mi" + hashlib.sha256(str(action.get("id") or "").encode()).hexdigest()
                    ),
                )

        result["approved_action_id"] = str(action.get("id") or "")
        result["external_side_effect"] = True
        self.repository.complete_action(str(action.get("id") or ""), self.worker_id, result)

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
            validated_addresses = _validate_webhook_target(target_url)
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
            response = None
            last_connect_error: httpx.TransportError | None = None
            for address in validated_addresses:
                pinned_url, host_header, sni_hostname = _pinned_webhook_destination(
                    target_url, address
                )
                try:
                    response = self.client.post(
                        pinned_url,
                        content=body,
                        headers={
                            "Content-Type": "application/json",
                            "Host": host_header,
                            "Connection": "close",
                            "X-Meeting-Intelligence-Event": str(event.get("event_type") or ""),
                            "X-Meeting-Intelligence-Signature": f"sha256={signature}",
                            "Idempotency-Key": delivery_id,
                        },
                        extensions={"sni_hostname": sni_hostname},
                    )
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    last_connect_error = exc
            if response is None:
                if last_connect_error is not None:
                    raise last_connect_error
                raise RuntimeError("Webhook target has no usable validated IP address.")
            if 200 <= response.status_code < 300:
                self.repository.complete_webhook_delivery(
                    delivery_id, self.worker_id, response.status_code
                )
            else:
                retry = response.status_code >= 500 or response.status_code in {408, 429}
                self.repository.fail_webhook_delivery(
                    delivery_id,
                    self.worker_id,
                    response.status_code,
                    f"Webhook returned HTTP {response.status_code}",
                    retry,
                )
        except Exception as exc:
            self.repository.fail_webhook_delivery(delivery_id, self.worker_id, None, str(exc), True)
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

from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, HttpUrl, field_validator

from app.schemas.common import APIModel


class NotificationPreferencesUpdate(APIModel):
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    reminders_enabled: bool = True
    push_enabled: bool = False
    reminder_lead_days: list[int] = Field(
        default_factory=lambda: [1, 0], min_length=1, max_length=5
    )

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown IANA timezone.") from exc
        return value

    @field_validator("reminder_lead_days")
    @classmethod
    def validate_lead_days(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value) or any(day not in {0, 1, 2, 3, 7} for day in value):
            raise ValueError("Reminder lead days must be unique values from 0, 1, 2, 3, 7.")
        return sorted(value, reverse=True)


class NotificationStatusUpdate(APIModel):
    status: Literal["read", "dismissed"]


class PushSubscriptionCreate(APIModel):
    platform: Literal["web", "android", "ios"]
    endpoint: HttpUrl
    key_p256dh: str | None = Field(default=None, max_length=512)
    key_auth: str | None = Field(default=None, max_length=256)
    device_label: str | None = Field(default=None, max_length=120)

    @field_validator("endpoint")
    @classmethod
    def require_https(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https":
            raise ValueError("Push endpoints must use HTTPS.")
        return value


class AgentRunRequest(APIModel):
    question: str = Field(min_length=3, max_length=4000)
    meeting_ids: list[str] = Field(default_factory=list, max_length=20)
    entity_id: str | None = None
    create_proposal: bool = False
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=200)


class WebhookSubscriptionCreate(APIModel):
    name: str = Field(min_length=1, max_length=120)
    target_url: HttpUrl
    event_types: list[str] = Field(
        default_factory=lambda: ["action.execution_succeeded"], min_length=1, max_length=20
    )

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Webhook name must not be blank.")
        return value.strip()

    @field_validator("target_url")
    @classmethod
    def require_public_https_scheme(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https":
            raise ValueError("Webhook target must use HTTPS.")
        host = (value.host or "").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            raise ValueError("Webhook target must be a public host.")
        return value

    @field_validator("event_types")
    @classmethod
    def validate_events(cls, value: list[str]) -> list[str]:
        allowed = {
            "action.proposed",
            "approval.granted",
            "approval.rejected",
            "action.execution_started",
            "action.execution_succeeded",
            "action.execution_failed",
            "action.retry_scheduled",
            "*",
        }
        if any(event not in allowed for event in value):
            raise ValueError("Unsupported webhook event type.")
        return list(dict.fromkeys(value))


class McpRequest(APIModel):
    jsonrpc: Literal["2.0"] = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class WorkflowCompensationCreate(APIModel):
    reason: str = Field(min_length=3, max_length=2000)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=8, max_length=200)

    @field_validator("reason", "idempotency_key")
    @classmethod
    def require_nonblank_compensation_fields(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Value must not be blank.")
        return cleaned

from uuid import UUID

from pydantic import Field

from app.schemas.common import APIModel


class MeetingAssistantJobRequest(APIModel):
    question: str = Field(min_length=3, max_length=4000)
    meeting_id: UUID | None = None
    meeting_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=20)
    model: str | None = Field(default=None, max_length=120)

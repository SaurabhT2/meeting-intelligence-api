import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.jobs.live_chunk_retention_repository import LiveChunkRetentionRepository
from app.storage.supabase import SupabaseStorage

logger = logging.getLogger(__name__)


class LiveChunkRetentionWorker:
    """Deletes terminal-session audio and old orphan objects when explicitly enabled."""

    def __init__(
        self,
        repository: LiveChunkRetentionRepository,
        storage: SupabaseStorage,
        retention_hours: int = 24,
        orphan_retention_hours: int = 24,
        enabled: bool = False,
    ) -> None:
        if retention_hours < 1 or orphan_retention_hours < 1:
            raise ValueError("Live chunk retention windows must be at least one hour.")
        self.repository = repository
        self.storage = storage
        self.retention_hours = retention_hours
        self.orphan_retention_hours = orphan_retention_hours
        self.enabled = enabled

    def run_once(self) -> dict[str, int]:
        if not self.enabled:
            return {"session_objects_deleted": 0, "orphan_objects_deleted": 0}

        now = datetime.now(UTC)
        session_cutoff = now - timedelta(hours=self.retention_hours)
        orphan_cutoff = now - timedelta(hours=self.orphan_retention_hours)
        session_deleted = 0
        orphan_deleted = 0
        offset = 0

        while True:
            sessions = self.repository.closed_sessions_before(session_cutoff, offset=offset)
            for session in sessions:
                if (
                    not session.get("final_transcript_id")
                    or not session.get("final_transcript_marked_at")
                ):
                    continue
                paths = self.repository.terminal_chunk_paths(session["id"])
                if paths is None:
                    continue
                for object_path in paths:
                    if self.storage.object_exists(object_path):
                        self.storage.delete(object_path)
                        session_deleted += 1
            if len(sessions) < 100:
                break
            offset += len(sessions)

        for object_path, created_at in self._list_live_objects():
            timestamp = self._parse_timestamp(created_at)
            if timestamp is None or timestamp >= orphan_cutoff:
                continue
            if not self.repository.has_chunk_record(object_path):
                self.storage.delete(object_path)
                orphan_deleted += 1

        return {
            "session_objects_deleted": session_deleted,
            "orphan_objects_deleted": orphan_deleted,
        }

    def _list_live_objects(self) -> list[tuple[str, str | None]]:
        found: list[tuple[str, str | None]] = []
        cursor: str | None = None
        while True:
            page = self.storage.list_objects(
                "live/",
                limit=1000,
                cursor=cursor,
                with_delimiter=False,
            )
            objects = page.get("objects", [])
            for item in objects:
                name = item.get("name")
                if not isinstance(name, str) or not name:
                    continue
                object_path = name.lstrip("/")
                if not object_path.startswith("live/"):
                    object_path = f"live/{object_path}"
                created_at = item.get("created_at")
                found.append((object_path, created_at if isinstance(created_at, str) else None))
            if not page.get("hasNext"):
                break
            cursor = page.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                raise RuntimeError(
                    "Supabase Storage list-v2 reported another page without a cursor."
                )
        return found

    @staticmethod
    def _parse_timestamp(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed: Any = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)

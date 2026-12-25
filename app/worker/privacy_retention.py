import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.jobs.privacy_repository import PrivacyRepository
from app.storage.supabase import SupabaseStorage

logger = logging.getLogger(__name__)


class PrivacyRetentionWorker:
    """Apply owner-configured expiry to audio, transcripts and embeddings independently."""

    def __init__(
        self,
        repository: PrivacyRepository,
        storage: SupabaseStorage,
        enabled: bool = False,
        page_size: int = 500,
    ) -> None:
        if not 1 <= page_size <= 1000:
            raise ValueError("Privacy retention page size must be between 1 and 1000.")
        self.repository = repository
        self.storage = storage
        self.enabled = enabled
        self.page_size = page_size
        self._preferences: dict[str, dict[str, Any]] = {}

    def run_once(self) -> dict[str, int]:
        if not self.enabled:
            return {"audio_objects_deleted": 0, "transcripts_deleted": 0, "embeddings_deleted": 0}

        counts = {
            "audio_objects_deleted": 0,
            "transcripts_deleted": 0,
            "embeddings_deleted": 0,
        }
        self._preferences.clear()
        counts["audio_objects_deleted"] = self._expire_audio()
        counts["transcripts_deleted"] = self._expire_transcripts()
        counts["embeddings_deleted"] = self._expire_embeddings()
        return counts

    def _owner_preferences(self, owner_id: str) -> dict[str, Any]:
        if owner_id not in self._preferences:
            self._preferences[owner_id] = self.repository.get_retention_preferences(owner_id)
        return self._preferences[owner_id]

    @staticmethod
    def _is_expired(timestamp: Any, days: Any) -> bool:
        if not isinstance(timestamp, str):
            return False
        try:
            created = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            return False
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        cutoff = datetime.now(UTC) - timedelta(days=int(days))
        return created.astimezone(UTC) < cutoff

    def _rows(self, table: str):
        after_id: str | None = None
        while True:
            rows = self.repository.list_candidates(table, after_id=after_id, limit=self.page_size)
            if not rows:
                break
            for row in rows:
                yield row
            after_id = str(rows[-1]["id"])
            if len(rows) < self.page_size:
                break

    def _expire_audio(self) -> int:
        deleted = 0
        for row in self._rows("transcription_jobs"):
            owner_id = row.get("owner_id")
            object_path = row.get("audio_object_path")
            if not isinstance(owner_id, str) or not isinstance(object_path, str) or not object_path:
                continue
            if row.get("audio_object_deleted_at") is not None:
                continue
            days = self._owner_preferences(owner_id)["audio_retention_days"]
            if not self._is_expired(row.get("created_at"), days):
                continue
            # Mark only after Storage confirms deletion; retries are safe on failure.
            self.storage.delete(object_path)
            self.repository.mark_audio_deleted(owner_id, str(row["id"]))
            deleted += 1
        return deleted

    def _expire_transcripts(self) -> int:
        deleted = 0
        for row in self._rows("transcripts"):
            owner_id = row.get("owner_id")
            if not isinstance(owner_id, str):
                continue
            days = self._owner_preferences(owner_id)["transcript_retention_days"]
            if not self._is_expired(row.get("created_at"), days):
                continue
            self.repository.delete_transcript(owner_id, str(row["id"]))
            deleted += 1
        return deleted

    def _expire_embeddings(self) -> int:
        deleted = 0
        for row in self._rows("meeting_assistant_chunks"):
            owner_id = row.get("owner_id")
            if not isinstance(owner_id, str):
                continue
            days = self._owner_preferences(owner_id)["embedding_retention_days"]
            if not self._is_expired(row.get("updated_at"), days):
                continue
            self.repository.delete_embedding(owner_id, str(row["id"]))
            deleted += 1
        return deleted

import logging
from datetime import UTC, datetime, timedelta

from app.jobs.supabase_repository import SupabaseJobRepository
from app.schemas.transcription import TranscriptionStatus
from app.storage.supabase import SupabaseStorage

logger = logging.getLogger(__name__)

SIGNED_UPLOAD_TTL_SECONDS = 2 * 60 * 60
UPLOAD_EXPIRY_GRACE_SECONDS = 5 * 60


class UploadLifecycleCleanupWorker:
    """Recover completed uploads and remove abandoned/cancelled audio after token expiry."""

    def __init__(
        self,
        repository: SupabaseJobRepository,
        storage: SupabaseStorage,
        batch_size: int = 100,
    ) -> None:
        self.repository = repository
        self.storage = storage
        self.batch_size = min(max(batch_size, 1), 500)

    def run_once(self) -> dict[str, int]:
        cutoff = datetime.now(UTC) - timedelta(
            seconds=SIGNED_UPLOAD_TTL_SECONDS + UPLOAD_EXPIRY_GRACE_SECONDS
        )
        rows = self.repository.list_expired_uploads(cutoff, self.batch_size)
        recovered = 0
        expired = 0
        deleted = 0
        errors = 0

        for row in rows:
            owner_id = str(row["owner_id"])
            job_id = str(row["id"])
            object_path = str(row["audio_object_path"])
            state = row["status"]
            try:
                if state == TranscriptionStatus.UPLOAD_PENDING.value:
                    if self.storage.object_exists(object_path):
                        # A client may have uploaded successfully but lost the
                        # completion response. Recover the durable job instead
                        # of deleting valid audio.
                        updated = self.repository.mark_uploaded(owner_id, job_id)
                        if updated is not None and updated.status == TranscriptionStatus.CANCELLED:
                            self.storage.delete(object_path)
                            self.repository.mark_cancelled_upload_object_deleted(
                                owner_id, job_id
                            )
                            deleted += 1
                        elif (
                            updated is not None
                            and updated.status != TranscriptionStatus.UPLOAD_PENDING
                        ):
                            recovered += 1
                        continue

                    # The signed token is expired and no object was uploaded.
                    # Atomically cancel only if it is still an old pending upload.
                    if self.repository.expire_upload_pending(owner_id, job_id, cutoff):
                        expired += 1
                    continue

                if state == TranscriptionStatus.CANCELLED.value:
                    # A cancelled upload token may still be used until its
                    # two-hour expiry. Delete only after expiry plus grace.
                    self.storage.delete(object_path)
                    if self.repository.mark_cancelled_upload_object_deleted(
                        owner_id, job_id
                    ):
                        deleted += 1
            except Exception:
                errors += 1
                logger.exception(
                    "Upload lifecycle cleanup failed for job %s (state=%s)",
                    job_id,
                    state,
                )

        return {
            "examined": len(rows),
            "recovered": recovered,
            "expired": expired,
            "deleted": deleted,
            "errors": errors,
        }

from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.dependencies import get_current_account
from app.core.config import get_settings
from app.jobs.library_repository import LibraryRepository
from app.schemas.account import AuthenticatedAccount
from app.schemas.library import (
    ActionItem,
    ActionItemCreate,
    ActionItemUpdate,
    AudioClip,
    AudioClipCreate,
    AudioClipUploadSession,
    FolderAssignmentUpdate,
    FolderCreate,
    HumanNote,
    HumanNoteCreate,
    MeetingAudioDownload,
    MeetingFolder,
    MeetingIntelligencePreferences,
    MeetingIntelligencePreferencesUpdate,
    MeetingMark,
    MeetingMarkCreate,
    MeetingSearchResult,
    MeetingTag,
    MeetingTitleUpdate,
    PhotoAttachment,
    PhotoAttachmentCreate,
    PhotoAttachmentUploadSession,
    TagCreate,
    TranscriptUpdate,
    TranscriptUpdateResponse,
)
from app.storage.supabase import SupabaseStorage


def audio_clip_response(row: dict) -> AudioClip:
    # Storage object paths are internal implementation details; never expose them in API payloads.
    return AudioClip(**{key: value for key, value in row.items() if key != "object_path"})


def photo_attachment_response(row: dict) -> PhotoAttachment:
    # Storage object paths are internal implementation details; never expose them in API payloads.
    return PhotoAttachment(**{key: value for key, value in row.items() if key != "object_path"})


def get_photo_storage() -> SupabaseStorage:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "PHOTO_STORAGE_NOT_CONFIGURED"})
    return SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.photo_storage_bucket,
    )


def get_audio_storage() -> SupabaseStorage:
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(status_code=503, detail={"code": "AUDIO_STORAGE_NOT_CONFIGURED"})
    return SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )


router = APIRouter(tags=["library"])


def get_library_repository() -> LibraryRepository | None:
    settings = get_settings()
    if (
        settings.job_store_backend == "supabase"
        and settings.supabase_url
        and settings.supabase_service_role_key
    ):
        return LibraryRepository(settings.supabase_url, settings.supabase_service_role_key)
    return None


library_dependency = get_library_repository


def require_library(repository: LibraryRepository | None) -> LibraryRepository:
    if repository is None:
        raise HTTPException(status_code=503, detail={"code": "LIBRARY_STORE_REQUIRED"})
    return repository


@router.get("/preferences", response_model=MeetingIntelligencePreferences)
def get_meeting_intelligence_preferences(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingIntelligencePreferences:
    row = require_library(repository).get_preferences(account.user_id)
    return MeetingIntelligencePreferences(**row)


@router.patch("/preferences", response_model=MeetingIntelligencePreferences)
def update_meeting_intelligence_preferences(
    payload: MeetingIntelligencePreferencesUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingIntelligencePreferences:
    row = require_library(repository).update_preferences(
        account.user_id,
        payload.auto_generate_notes,
        str(payload.default_template_id) if payload.default_template_id else None,
    )
    return MeetingIntelligencePreferences(**row)


@router.get("/folders", response_model=list[MeetingFolder])
def list_folders(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[MeetingFolder]:
    rows = require_library(repository).list_folders(account.user_id)
    return [MeetingFolder(**row) for row in rows]


@router.post("/folders", response_model=MeetingFolder, status_code=status.HTTP_201_CREATED)
def create_folder(
    payload: FolderCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingFolder:
    row = require_library(repository).create_folder(account.user_id, payload.name)
    return MeetingFolder(**row)


@router.delete("/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(
    folder_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    if not require_library(repository).delete_folder(account.user_id, str(folder_id)):
        raise HTTPException(status_code=404, detail={"code": "MEETING_FOLDER_NOT_FOUND"})


@router.get("/meetings/{meeting_id}/folder")
def get_meeting_folder(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> dict[str, str | None]:
    folder_id = require_library(repository).get_meeting_folder(account.user_id, str(meeting_id))
    return {"folder_id": folder_id}


@router.put("/meetings/{meeting_id}/folder")
def set_meeting_folder(
    meeting_id: UUID,
    payload: FolderAssignmentUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> dict[str, str | None]:
    changed = require_library(repository).set_meeting_folder(
        account.user_id,
        str(meeting_id),
        str(payload.folder_id) if payload.folder_id else None,
    )
    if payload.folder_id and not changed:
        raise HTTPException(status_code=404, detail={"code": "MEETING_FOLDER_NOT_FOUND"})
    return {"folder_id": str(payload.folder_id) if payload.folder_id else None}


@router.get("/tags", response_model=list[MeetingTag])
def list_tags(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[MeetingTag]:
    rows = require_library(repository).list_tags(account.user_id)
    return [MeetingTag(**row) for row in rows]


@router.post("/tags", response_model=MeetingTag, status_code=status.HTTP_201_CREATED)
def create_tag(
    payload: TagCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingTag:
    row = require_library(repository).create_tag(account.user_id, payload.name, payload.color)
    return MeetingTag(**row)


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag(
    tag_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    if not require_library(repository).delete_tag(account.user_id, str(tag_id)):
        raise HTTPException(status_code=404, detail={"code": "MEETING_TAG_NOT_FOUND"})


@router.get("/meetings/{meeting_id}/tags", response_model=list[MeetingTag])
def list_meeting_tags(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[MeetingTag]:
    rows = require_library(repository).list_meeting_tags(account.user_id, str(meeting_id))
    return [MeetingTag(**row["tag"]) for row in rows if row.get("tag")]


@router.post("/meetings/{meeting_id}/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def assign_meeting_tag(
    meeting_id: UUID,
    tag_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    require_library(repository).assign_tag(account.user_id, str(meeting_id), str(tag_id))


@router.delete("/meetings/{meeting_id}/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def unassign_meeting_tag(
    meeting_id: UUID,
    tag_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    require_library(repository).unassign_tag(account.user_id, str(meeting_id), str(tag_id))


@router.patch(
    "/meetings/{meeting_id}/transcript",
    response_model=TranscriptUpdateResponse,
)
def update_meeting_transcript(
    meeting_id: UUID,
    payload: TranscriptUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> TranscriptUpdateResponse:
    row = require_library(repository).update_transcript(
        account.user_id, str(meeting_id), payload.content
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_TRANSCRIPT_NOT_FOUND"})
    return TranscriptUpdateResponse(
        transcript_id=row["id"],
        updated_at=row["updated_at"],
    )


@router.get("/search", response_model=list[MeetingSearchResult])
def search_meetings(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
    query: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    from_date: date | None = None,
    to_date: date | None = None,
    meeting_id: UUID | None = None,
    speaker_id: str | None = Query(default=None, min_length=1, max_length=120),
    participant: str | None = Query(default=None, min_length=1, max_length=120),
    customer: str | None = Query(default=None, min_length=1, max_length=120),
    project: str | None = Query(default=None, min_length=1, max_length=120),
    topic: str | None = Query(default=None, min_length=1, max_length=120),
) -> list[MeetingSearchResult]:
    if from_date and to_date and from_date > to_date:
        raise HTTPException(status_code=422, detail={"code": "INVALID_DATE_RANGE"})
    rows = require_library(repository).search(
        account.user_id,
        query,
        limit,
        from_date.isoformat() if from_date else None,
        to_date.isoformat() if to_date else None,
        str(meeting_id) if meeting_id else None,
        speaker_id,
        participant,
        customer,
        project,
        topic,
    )
    return [MeetingSearchResult(**row) for row in rows]


@router.get("/facets")
def list_meeting_search_facets(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
    meeting_ids: Annotated[list[UUID], Query()],
) -> list[dict[str, str]]:
    if not meeting_ids or len(meeting_ids) > 100:
        raise HTTPException(status_code=422, detail={"code": "INVALID_MEETING_IDS"})
    rows = require_library(repository).list_search_facets(
        account.user_id, [str(meeting_id) for meeting_id in meeting_ids]
    )
    return rows


@router.patch("/meetings/{meeting_id}", status_code=status.HTTP_200_OK)
def rename_meeting(
    meeting_id: UUID,
    payload: MeetingTitleUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> dict[str, str]:
    row = require_library(repository).update_meeting_title(
        account.user_id, str(meeting_id), payload.title
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    return {"meeting_id": str(meeting_id), "title": row["title"]}


def _is_owner_storage_object_path(owner_id: str, object_path: str) -> bool:
    """Fail closed before service-role deletion if a DB path escapes its owner namespace."""
    if not object_path or "\\" in object_path or object_path.startswith("/"):
        return False
    segments = object_path.split("/")
    return segments[0] == owner_id and all(segment not in {"", ".", ".."} for segment in segments)


@router.delete("/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    library = require_library(repository)
    object_paths = library.get_meeting_audio_paths(account.user_id, str(meeting_id))
    if object_paths is None:
        raise HTTPException(status_code=404, detail={"code": "MEETING_NOT_FOUND"})
    photo_paths = library.get_meeting_photo_paths(account.user_id, str(meeting_id))
    if any(not _is_owner_storage_object_path(account.user_id, path) for path in object_paths):
        raise HTTPException(status_code=409, detail={"code": "MEETING_AUDIO_PATH_INVALID"})
    if any(not _is_owner_storage_object_path(account.user_id, path) for path in photo_paths):
        raise HTTPException(status_code=409, detail={"code": "MEETING_PHOTO_PATH_INVALID"})
    audio_storage = get_audio_storage()
    photo_storage = None
    try:
        # If any cleanup fails, retain database rows so the owner can safely retry.
        for object_path in object_paths:
            audio_storage.delete(object_path)
        if photo_paths:
            photo_storage = get_photo_storage()
            for object_path in photo_paths:
                photo_storage.delete(object_path)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "MEETING_STORAGE_CLEANUP_FAILED"},
        ) from exc
    finally:
        audio_storage.close()
        if photo_storage is not None:
            photo_storage.close()
    if not library.delete_meeting(account.user_id, str(meeting_id)):
        raise HTTPException(status_code=409, detail={"code": "MEETING_DELETE_CONFLICT"})


@router.get(
    "/meetings/{meeting_id}/audio",
    response_model=MeetingAudioDownload,
)
def get_meeting_audio_download(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingAudioDownload:
    library = require_library(repository)
    object_path = library.get_audio_object_path(account.user_id, str(meeting_id))
    if not object_path:
        raise HTTPException(status_code=404, detail={"code": "MEETING_AUDIO_NOT_FOUND"})
    settings = get_settings()
    storage = SupabaseStorage(
        settings.supabase_url,
        settings.supabase_service_role_key,
        settings.audio_storage_bucket,
    )
    try:
        result = storage.create_signed_download_url(object_path, expires_in_seconds=900)
    finally:
        storage.close()
    return MeetingAudioDownload(
        url=result["signed_url"],
        expires_in_seconds=result["expires_in_seconds"],
    )


@router.post(
    "/meetings/{meeting_id}/clips",
    response_model=AudioClipUploadSession,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting_audio_clip(
    meeting_id: UUID,
    payload: AudioClipCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> AudioClipUploadSession:
    if payload.end_ms <= payload.start_ms:
        raise HTTPException(status_code=422, detail={"code": "INVALID_CLIP_RANGE"})
    library = require_library(repository)
    clip_id = payload.id or uuid4()
    extension = "m4a" if payload.content_type == "audio/mp4" else "wav"
    object_path = f"{account.user_id}/{meeting_id}/clips/{clip_id}.{extension}"
    row = library.create_audio_clip(
        account.user_id,
        str(meeting_id),
        {
            "id": str(clip_id),
            "label": payload.label.strip(),
            "start_ms": payload.start_ms,
            "end_ms": payload.end_ms,
            "content_type": payload.content_type,
            "object_path": object_path,
            "status": "upload_pending",
        },
    )
    storage = get_audio_storage()
    try:
        signed = storage.create_upload_url(object_path)
    except Exception:
        library.delete_audio_clip(account.user_id, str(meeting_id), str(clip_id))
        raise
    finally:
        storage.close()
    return AudioClipUploadSession(
        clip=audio_clip_response(row),
        upload_url=signed["signed_url"],
        upload_token=signed["token"],
        object_path=object_path,
    )


@router.get("/meetings/{meeting_id}/clips", response_model=list[AudioClip])
def list_meeting_audio_clips(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[AudioClip]:
    library = require_library(repository)
    storage = get_audio_storage()
    try:
        result = []
        for row in library.list_audio_clips(account.user_id, str(meeting_id)):
            clip = audio_clip_response(row)
            if clip.status == "ready":
                signed = storage.create_signed_download_url(
                    row["object_path"], expires_in_seconds=900
                )
                clip = clip.model_copy(
                    update={
                        "download_url": signed["signed_url"],
                        "expires_in_seconds": signed["expires_in_seconds"],
                    }
                )
            result.append(clip)
        return result
    finally:
        storage.close()


@router.post(
    "/meetings/{meeting_id}/clips/{clip_id}/complete",
    response_model=AudioClip,
)
def complete_meeting_audio_clip_upload(
    meeting_id: UUID,
    clip_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> AudioClip:
    library = require_library(repository)
    row = library.get_audio_clip(account.user_id, str(meeting_id), str(clip_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "AUDIO_CLIP_NOT_FOUND"})
    if row["status"] == "ready":
        return audio_clip_response(row)
    storage = get_audio_storage()
    try:
        if not storage.object_exists(row["object_path"]):
            raise HTTPException(status_code=409, detail={"code": "AUDIO_CLIP_UPLOAD_INCOMPLETE"})
    finally:
        storage.close()
    completed = library.complete_audio_clip(account.user_id, str(meeting_id), str(clip_id))
    if completed is None or completed["status"] != "ready":
        raise HTTPException(status_code=409, detail={"code": "AUDIO_CLIP_COMPLETION_FAILED"})
    return audio_clip_response(completed)


@router.delete(
    "/meetings/{meeting_id}/clips/{clip_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_meeting_audio_clip(
    meeting_id: UUID,
    clip_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    library = require_library(repository)
    row = library.get_audio_clip(account.user_id, str(meeting_id), str(clip_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "AUDIO_CLIP_NOT_FOUND"})
    storage = get_audio_storage()
    try:
        storage.delete(row["object_path"])
    finally:
        storage.close()
    if library.delete_audio_clip(account.user_id, str(meeting_id), str(clip_id)) is None:
        raise HTTPException(status_code=409, detail={"code": "AUDIO_CLIP_DELETE_CONFLICT"})


@router.post(
    "/meetings/{meeting_id}/photos",
    response_model=PhotoAttachmentUploadSession,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting_photo_attachment(
    meeting_id: UUID,
    payload: PhotoAttachmentCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> PhotoAttachmentUploadSession:
    settings = get_settings()
    if payload.size_bytes > settings.photo_max_size_bytes:
        raise HTTPException(status_code=413, detail={"code": "PHOTO_TOO_LARGE"})
    library = require_library(repository)
    photo_id = payload.id or uuid4()
    extension = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
    }[payload.content_type]
    object_path = f"{account.user_id}/{meeting_id}/photos/{photo_id}.{extension}"
    row = library.create_photo_attachment(
        account.user_id,
        str(meeting_id),
        {
            "id": str(photo_id),
            "filename": payload.filename,
            "content_type": payload.content_type,
            "size_bytes": payload.size_bytes,
            "object_path": object_path,
            "status": "upload_pending",
        },
    )
    storage = get_photo_storage()
    try:
        signed = storage.create_upload_url(object_path)
    except Exception:
        library.delete_photo_attachment(account.user_id, str(meeting_id), str(photo_id))
        raise
    finally:
        storage.close()
    return PhotoAttachmentUploadSession(
        photo=photo_attachment_response(row),
        upload_url=signed["signed_url"],
        upload_token=signed["token"],
        object_path=object_path,
    )


@router.get(
    "/meetings/{meeting_id}/photos",
    response_model=list[PhotoAttachment],
)
def list_meeting_photo_attachments(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[PhotoAttachment]:
    library = require_library(repository)
    rows = library.list_photo_attachments(account.user_id, str(meeting_id))
    if any(
        not _is_owner_storage_object_path(account.user_id, row.get("object_path", ""))
        for row in rows
    ):
        raise HTTPException(status_code=409, detail={"code": "PHOTO_ATTACHMENT_PATH_INVALID"})
    if not any(row["status"] == "ready" for row in rows):
        return [photo_attachment_response(row) for row in rows]
    storage = get_photo_storage()
    try:
        result = []
        for row in rows:
            photo = photo_attachment_response(row)
            if photo.status == "ready":
                signed = storage.create_signed_download_url(
                    row["object_path"], expires_in_seconds=900
                )
                photo = photo.model_copy(
                    update={
                        "download_url": signed["signed_url"],
                        "expires_in_seconds": signed["expires_in_seconds"],
                    }
                )
            result.append(photo)
        return result
    finally:
        storage.close()


@router.post(
    "/meetings/{meeting_id}/photos/{photo_id}/complete",
    response_model=PhotoAttachment,
)
def complete_meeting_photo_attachment_upload(
    meeting_id: UUID,
    photo_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> PhotoAttachment:
    library = require_library(repository)
    row = library.get_photo_attachment(account.user_id, str(meeting_id), str(photo_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "PHOTO_ATTACHMENT_NOT_FOUND"})
    if not _is_owner_storage_object_path(account.user_id, row.get("object_path", "")):
        raise HTTPException(status_code=409, detail={"code": "PHOTO_ATTACHMENT_PATH_INVALID"})
    if row["status"] == "ready":
        return photo_attachment_response(row)
    storage = get_photo_storage()
    try:
        if not storage.object_exists(row["object_path"]):
            raise HTTPException(
                status_code=409, detail={"code": "PHOTO_ATTACHMENT_UPLOAD_INCOMPLETE"}
            )
    finally:
        storage.close()
    completed = library.complete_photo_attachment(account.user_id, str(meeting_id), str(photo_id))
    if completed is None or completed["status"] != "ready":
        raise HTTPException(status_code=409, detail={"code": "PHOTO_ATTACHMENT_COMPLETION_FAILED"})
    return photo_attachment_response(completed)


@router.delete(
    "/meetings/{meeting_id}/photos/{photo_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_meeting_photo_attachment(
    meeting_id: UUID,
    photo_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    library = require_library(repository)
    row = library.get_photo_attachment(account.user_id, str(meeting_id), str(photo_id))
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "PHOTO_ATTACHMENT_NOT_FOUND"})
    if not _is_owner_storage_object_path(account.user_id, row["object_path"]):
        raise HTTPException(status_code=409, detail={"code": "PHOTO_ATTACHMENT_PATH_INVALID"})
    storage = get_photo_storage()
    try:
        storage.delete(row["object_path"])
    finally:
        storage.close()
    if library.delete_photo_attachment(account.user_id, str(meeting_id), str(photo_id)) is None:
        raise HTTPException(status_code=409, detail={"code": "PHOTO_ATTACHMENT_DELETE_CONFLICT"})


@router.get("/meetings/{meeting_id}/marks", response_model=list[MeetingMark])
def list_meeting_marks(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[MeetingMark]:
    rows = require_library(repository).list_marks(account.user_id, str(meeting_id))
    return [MeetingMark(**row) for row in rows]


@router.post(
    "/meetings/{meeting_id}/marks",
    response_model=MeetingMark,
    status_code=status.HTTP_201_CREATED,
)
def create_meeting_mark(
    meeting_id: UUID,
    payload: MeetingMarkCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> MeetingMark:
    row = require_library(repository).create_mark(
        account.user_id, str(meeting_id), payload.model_dump()
    )
    return MeetingMark(**row)


@router.delete(
    "/meetings/{meeting_id}/marks/{mark_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_meeting_mark(
    meeting_id: UUID,
    mark_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    deleted = require_library(repository).delete_mark(
        account.user_id, str(meeting_id), str(mark_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "MEETING_MARK_NOT_FOUND"})


@router.get("/meetings/{meeting_id}/human-notes", response_model=list[HumanNote])
def list_human_notes(
    meeting_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> list[HumanNote]:
    rows = require_library(repository).list_human_notes(account.user_id, str(meeting_id))
    return [HumanNote(**row) for row in rows]


@router.post(
    "/meetings/{meeting_id}/human-notes",
    response_model=HumanNote,
    status_code=status.HTTP_201_CREATED,
)
def create_human_note(
    meeting_id: UUID,
    payload: HumanNoteCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> HumanNote:
    row = require_library(repository).create_human_note(
        account.user_id, str(meeting_id), payload.model_dump()
    )
    return HumanNote(**row)


@router.delete(
    "/meetings/{meeting_id}/human-notes/{note_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_human_note(
    meeting_id: UUID,
    note_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    deleted = require_library(repository).delete_human_note(
        account.user_id, str(meeting_id), str(note_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail={"code": "HUMAN_NOTE_NOT_FOUND"})


@router.get("/actions", response_model=list[ActionItem])
def list_actions(
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
    status_filter: str | None = Query(
        default=None, alias="status", pattern="^(open|done|dropped)$"
    ),
) -> list[ActionItem]:
    rows = require_library(repository).list_actions(account.user_id, status_filter)
    return [ActionItem(**row) for row in rows]


@router.post("/actions", response_model=ActionItem, status_code=status.HTTP_201_CREATED)
def create_action(
    payload: ActionItemCreate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> ActionItem:
    row = require_library(repository).create_action(
        account.user_id, payload.model_dump(mode="json")
    )
    return ActionItem(**row)


@router.patch("/actions/{action_id}", response_model=ActionItem)
def update_action(
    action_id: UUID,
    payload: ActionItemUpdate,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> ActionItem:
    row = require_library(repository).update_action(
        account.user_id,
        str(action_id),
        payload.model_dump(mode="json", exclude_unset=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "ACTION_ITEM_NOT_FOUND"})
    return ActionItem(**row)


@router.delete("/actions/{action_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_action(
    action_id: UUID,
    account: Annotated[AuthenticatedAccount, Depends(get_current_account)],
    repository: Annotated[LibraryRepository | None, Depends(library_dependency)],
) -> None:
    if not require_library(repository).delete_action(account.user_id, str(action_id)):
        raise HTTPException(status_code=404, detail={"code": "ACTION_ITEM_NOT_FOUND"})

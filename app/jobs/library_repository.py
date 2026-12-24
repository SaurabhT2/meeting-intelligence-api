from datetime import UTC, datetime
from typing import Any

import httpx


class LibraryRepository:
    """Owner-scoped Phase 2 library persistence; uses the server-side service role."""

    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not supabase_url or not service_role_key:
            raise ValueError("Supabase URL and service-role key are required.")
        headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
            "Content-Type": "application/json",
        }
        self._client = client or httpx.Client(
            base_url=f"{supabase_url.rstrip('/')}/rest/v1",
            headers=headers,
            timeout=30.0,
        )
        if client is not None:
            self._client.headers.update(headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    def get_preferences(self, owner_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/meeting_intelligence_preferences",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        if rows:
            return rows[0]
        return {
            "owner_id": owner_id,
            "auto_generate_notes": True,
            "default_template_id": "00000000-0000-0000-0000-000000000001",
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def update_preferences(
        self,
        owner_id: str,
        auto_generate_notes: bool,
        default_template_id: str | None,
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_intelligence_preferences",
            params={"on_conflict": "owner_id"},
            json={
                "owner_id": owner_id,
                "auto_generate_notes": auto_generate_notes,
                "default_template_id": default_template_id
                or "00000000-0000-0000-0000-000000000001",
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Meeting intelligence preferences were not saved.")
        return rows[0]

    def list_folders(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_folders",
                params={"select": "*", "owner_id": f"eq.{owner_id}", "order": "name.asc"},
            )
            or []
        )

    def create_folder(self, owner_id: str, name: str) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_folders",
            json={"owner_id": owner_id, "name": name.strip()},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting folder was not saved.")
        return rows[0]

    def delete_folder(self, owner_id: str, folder_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_folders",
            params={"id": f"eq.{folder_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def get_meeting_folder(self, owner_id: str, meeting_id: str) -> str | None:
        rows = self._request(
            "GET",
            "/meeting_folder_assignments",
            params={
                "select": "folder_id",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0]["folder_id"] if rows else None

    def set_meeting_folder(self, owner_id: str, meeting_id: str, folder_id: str | None) -> bool:
        if folder_id is None:
            rows = self._request(
                "DELETE",
                "/meeting_folder_assignments",
                params={"meeting_id": f"eq.{meeting_id}", "owner_id": f"eq.{owner_id}"},
                headers={"Prefer": "return=representation"},
            )
            return bool(rows)
        rows = self._request(
            "POST",
            "/meeting_folder_assignments",
            params={"on_conflict": "meeting_id,owner_id"},
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "folder_id": folder_id,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return bool(rows)

    def list_tags(self, owner_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_tags",
                params={"select": "*", "owner_id": f"eq.{owner_id}", "order": "name.asc"},
            )
            or []
        )

    def create_tag(self, owner_id: str, name: str, color: str | None) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_tags",
            json={"owner_id": owner_id, "name": name.strip(), "color": color},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting tag was not saved.")
        return rows[0]

    def delete_tag(self, owner_id: str, tag_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_tags",
            params={"id": f"eq.{tag_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_meeting_tags(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_tag_assignments",
                params={
                    "select": "tag:meeting_tags(id,owner_id,name,color,created_at)",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                },
            )
            or []
        )

    def assign_tag(self, owner_id: str, meeting_id: str, tag_id: str) -> bool:
        rows = self._request(
            "POST",
            "/meeting_tag_assignments",
            params={"on_conflict": "meeting_id,tag_id"},
            json={"owner_id": owner_id, "meeting_id": meeting_id, "tag_id": tag_id},
            headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
        )
        return bool(rows)

    def unassign_tag(self, owner_id: str, meeting_id: str, tag_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_tag_assignments",
            params={
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "tag_id": f"eq.{tag_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def update_transcript(
        self, owner_id: str, meeting_id: str, content: str
    ) -> dict[str, Any] | None:
        transcripts = self._request(
            "GET",
            "/transcripts",
            params={
                "select": "id",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        if not transcripts:
            return None
        transcript_id = transcripts[0]["id"]
        rows = self._request(
            "PATCH",
            "/transcripts",
            params={"id": f"eq.{transcript_id}", "owner_id": f"eq.{owner_id}"},
            json={"content": content, "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def get_meeting_audio_paths(self, owner_id: str, meeting_id: str) -> list[str] | None:
        meetings = self._request(
            "GET",
            "/meetings",
            params={
                "select": "id",
                "id": f"eq.{meeting_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        if not meetings:
            return None
        jobs = (
            self._request(
                "GET",
                "/transcription_jobs",
                params={
                    "select": "audio_object_path",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "audio_object_path": "not.is.null",
                },
            )
            or []
        )
        clips = (
            self._request(
                "GET",
                "/meeting_audio_clips",
                params={
                    "select": "object_path",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                },
            )
            or []
        )
        paths = [row.get("audio_object_path") for row in jobs]
        paths.extend(row.get("object_path") for row in clips)
        return list(dict.fromkeys(path for path in paths if isinstance(path, str) and path))

    def delete_meeting(self, owner_id: str, meeting_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meetings",
            params={"id": f"eq.{meeting_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            return False
        # Transcription jobs are intentionally not FK-cascaded from meetings:
        # remove their history too, so deleted meetings do not remain in Prior Meetings.
        self._request(
            "DELETE",
            "/transcription_jobs",
            params={"meeting_id": f"eq.{meeting_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=minimal"},
        )
        return True

    def update_meeting_title(
        self, owner_id: str, meeting_id: str, title: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "/meetings",
            params={"id": f"eq.{meeting_id}", "owner_id": f"eq.{owner_id}"},
            json={"title": title.strip(), "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def get_audio_object_path(self, owner_id: str, meeting_id: str) -> str | None:
        rows = self._request(
            "GET",
            "/transcription_jobs",
            params={
                "select": "audio_object_path",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "status": "eq.succeeded",
                "audio_object_path": "not.is.null",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        return rows[0].get("audio_object_path") if rows else None

    def create_audio_clip(
        self, owner_id: str, meeting_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_audio_clips",
            json={"owner_id": owner_id, "meeting_id": meeting_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The audio clip was not saved.")
        return rows[0]

    def list_audio_clips(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_audio_clips",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "start_ms.asc,created_at.asc",
                },
            )
            or []
        )

    def get_audio_clip(self, owner_id: str, meeting_id: str, clip_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_audio_clips",
            params={
                "select": "*",
                "id": f"eq.{clip_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def complete_audio_clip(
        self, owner_id: str, meeting_id: str, clip_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "/meeting_audio_clips",
            params={
                "id": f"eq.{clip_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "status": "eq.upload_pending",
            },
            json={"status": "ready", "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else self.get_audio_clip(owner_id, meeting_id, clip_id)

    def delete_audio_clip(
        self, owner_id: str, meeting_id: str, clip_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "DELETE",
            "/meeting_audio_clips",
            params={
                "id": f"eq.{clip_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def create_photo_attachment(
        self, owner_id: str, meeting_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_photo_attachments",
            json={"owner_id": owner_id, "meeting_id": meeting_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The photo attachment was not saved.")
        return rows[0]

    def list_photo_attachments(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_photo_attachments",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "created_at.asc,id.asc",
                },
            )
            or []
        )

    def get_photo_attachment(
        self, owner_id: str, meeting_id: str, photo_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_photo_attachments",
            params={
                "select": "*",
                "id": f"eq.{photo_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    def complete_photo_attachment(
        self, owner_id: str, meeting_id: str, photo_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "PATCH",
            "/meeting_photo_attachments",
            params={
                "id": f"eq.{photo_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "status": "eq.upload_pending",
            },
            json={"status": "ready", "updated_at": datetime.now(UTC).isoformat()},
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else self.get_photo_attachment(owner_id, meeting_id, photo_id)

    def delete_photo_attachment(
        self, owner_id: str, meeting_id: str, photo_id: str
    ) -> dict[str, Any] | None:
        rows = self._request(
            "DELETE",
            "/meeting_photo_attachments",
            params={
                "id": f"eq.{photo_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def get_meeting_photo_paths(self, owner_id: str, meeting_id: str) -> list[str]:
        rows = self._request(
            "GET",
            "/meeting_photo_attachments",
            params={
                "select": "object_path",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
            },
        )
        return [
            row["object_path"]
            for row in rows or []
            if isinstance(row.get("object_path"), str) and row["object_path"]
        ]

    def search(
        self,
        owner_id: str,
        query: str,
        limit: int = 50,
        from_date: str | None = None,
        to_date: str | None = None,
        meeting_id: str | None = None,
        speaker_id: str | None = None,
        participant: str | None = None,
        customer: str | None = None,
        project: str | None = None,
        topic: str | None = None,
    ) -> list[dict[str, Any]]:
        return (
            self._request(
                "POST",
                "/rpc/search_meetings",
                json={
                    "p_owner_id": owner_id,
                    "p_query": query,
                    "p_limit": limit,
                    "p_from_date": from_date,
                    "p_to_date": to_date,
                    "p_meeting_id": meeting_id,
                    "p_speaker_id": speaker_id,
                    "p_participant": participant,
                    "p_customer": customer,
                    "p_project": project,
                    "p_topic": topic,
                },
            )
            or []
        )

    def list_recent_meetings(self, owner_id: str, limit: int = 12) -> list[dict[str, Any]]:
        """Return recent meetings for this owner as a fallback when lexical search misses."""
        return (
            self._request(
                "GET",
                "/meetings",
                params={
                    "select": "id",
                    "owner_id": f"eq.{owner_id}",
                    "order": "created_at.desc",
                    "limit": str(min(max(limit, 1), 50)),
                },
            )
            or []
        )

    def get_meetings_between(
        self, owner_id: str, start: datetime, end: datetime, limit: int = 1000
    ) -> dict[str, Any]:
        """Return an exact owner-scoped count and bounded meeting list by meeting time."""
        result = self._request(
            "POST",
            "/rpc/get_owner_meetings_in_period",
            json={
                "p_owner_id": owner_id,
                "p_start": start.isoformat(),
                "p_end": end.isoformat(),
                "p_limit": min(max(limit, 1), 1000),
            },
        )
        if not isinstance(result, dict):
            raise RuntimeError("Supabase did not return meeting-period metadata.")
        # The count is exact; the meeting list is capped. Surface the difference so callers
        # can tell the user that retrieval covered only part of a very large window.
        listed = len(result.get("meetings") or [])
        result["truncated"] = int(result.get("meeting_count") or 0) > listed
        return result

    def get_owner_timezone(self, owner_id: str) -> str:
        rows = self._request(
            "GET",
            "/notification_preferences",
            params={"select": "timezone", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        timezone_name = str(rows[0].get("timezone") or "").strip() if rows else ""
        return timezone_name or "Asia/Kolkata"

    def list_meetings_between(
        self, owner_id: str, start: datetime, end: datetime, limit: int = 1000
    ) -> list[dict[str, Any]]:
        """List owner-scoped meeting metadata in a half-open timestamp interval."""
        return (
            self._request(
                "GET",
                "/meetings",
                params={
                    "select": "id,title,created_at,started_at,ended_at",
                    "owner_id": f"eq.{owner_id}",
                    "created_at": f"gte.{start.isoformat()}",
                    "and": f"(created_at.lt.{end.isoformat()})",
                    "order": "created_at.asc",
                    "limit": str(min(max(limit, 1), 1000)),
                },
            )
            or []
        )

    def list_search_facets(self, owner_id: str, meeting_ids: list[str]) -> list[dict[str, Any]]:
        if not meeting_ids:
            return []
        return (
            self._request(
                "POST",
                "/rpc/get_meeting_search_facets",
                json={"p_owner_id": owner_id, "p_meeting_ids": meeting_ids},
            )
            or []
        )

    def list_marks(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_marks",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "start_seconds.asc",
                },
            )
            or []
        )

    def create_mark(
        self, owner_id: str, meeting_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_marks",
            json={"owner_id": owner_id, "meeting_id": meeting_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting bookmark was not saved.")
        return rows[0]

    def delete_mark(self, owner_id: str, meeting_id: str, mark_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_marks",
            params={
                "id": f"eq.{mark_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_human_notes(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meeting_human_notes",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "created_at.asc",
                },
            )
            or []
        )

    def create_human_note(
        self, owner_id: str, meeting_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/meeting_human_notes",
            json={"owner_id": owner_id, "meeting_id": meeting_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The meeting note was not saved.")
        return rows[0]

    def delete_human_note(self, owner_id: str, meeting_id: str, note_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/meeting_human_notes",
            params={
                "id": f"eq.{note_id}",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_actions(self, owner_id: str, status: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "due_date.asc.nullslast,created_at.desc",
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/action_items", params=params) or []

    def create_action(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/action_items",
            json={"owner_id": owner_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The action item was not saved.")
        return rows[0]

    def update_action(
        self, owner_id: str, action_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        update = dict(payload)
        update["updated_at"] = datetime.now(UTC).isoformat()
        if update.get("status") == "done":
            update["completed_at"] = datetime.now(UTC).isoformat()
        elif update.get("status") in {"open", "dropped"}:
            update["completed_at"] = None
        rows = self._request(
            "PATCH",
            "/action_items",
            params={"id": f"eq.{action_id}", "owner_id": f"eq.{owner_id}"},
            json=update,
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def delete_action(self, owner_id: str, action_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/action_items",
            params={"id": f"eq.{action_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

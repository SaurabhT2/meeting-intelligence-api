import re
from datetime import UTC, datetime
from typing import Any

import httpx


class ExecutiveMemoryRepository:
    """Server-side owner-scoped persistence for Phase 4 executive memory."""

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

    def list_entities(
        self, owner_id: str, entity_type: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if entity_type:
            params["entity_type"] = f"eq.{entity_type}"
        return self._request("GET", "/memory_entities", params=params) or []

    def create_entity(
        self, owner_id: str, entity_type: str, canonical_name: str, attributes: dict[str, Any]
    ) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/memory_entities",
            json={
                "owner_id": owner_id,
                "entity_type": entity_type,
                "canonical_name": canonical_name.strip(),
                "attributes": attributes,
            },
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The memory entity was not saved.")
        return rows[0]

    def update_entity(
        self, owner_id: str, entity_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not updates:
            rows = self._request(
                "GET",
                "/memory_entities",
                params={
                    "select": "*",
                    "id": f"eq.{entity_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            return rows[0] if rows else None
        updates["updated_at"] = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/memory_entities",
            params={"id": f"eq.{entity_id}", "owner_id": f"eq.{owner_id}"},
            json=updates,
            headers={"Prefer": "return=representation"},
        )
        return rows[0] if rows else None

    def delete_entity(self, owner_id: str, entity_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_entities",
            params={"id": f"eq.{entity_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_aliases(self, owner_id: str, entity_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_entity_aliases",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "entity_id": f"eq.{entity_id}",
                    "order": "created_at.asc",
                },
            )
            or []
        )

    def create_alias(self, owner_id: str, entity_id: str, alias: str) -> dict[str, Any]:
        rows = self._request(
            "POST",
            "/memory_entity_aliases",
            json={"owner_id": owner_id, "entity_id": entity_id, "alias": alias.strip()},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The memory alias was not saved.")
        return rows[0]

    def list_observations(
        self, owner_id: str, review_state: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if review_state:
            params["review_state"] = f"eq.{review_state}"
        return self._request("GET", "/memory_observations", params=params) or []

    def review_observation(
        self,
        owner_id: str,
        observation_id: str,
        review_state: str,
        content: str | None,
        entity_id: str | None = None,
    ) -> dict[str, Any] | None:
        if review_state == "corrected" and not content:
            raise ValueError("Corrected observations require replacement content.")
        update: dict[str, Any] = {
            "review_state": review_state,
            "reviewed_at": datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
        }
        if content is not None:
            update["content"] = content.strip()
        if entity_id is not None:
            update["entity_id"] = entity_id
        rows = self._request(
            "PATCH",
            "/memory_observations",
            params={"id": f"eq.{observation_id}", "owner_id": f"eq.{owner_id}"},
            json=update,
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            return None
        reviewed = rows[0]
        if entity_id is not None:
            timeline_rows = (
                self._request(
                    "GET",
                    "/interaction_timeline",
                    params={
                        "select": "id",
                        "owner_id": f"eq.{owner_id}",
                        "meeting_id": f"eq.{reviewed['source_meeting_id']}",
                        "limit": "1",
                    },
                )
                or []
            )
            if timeline_rows:
                self._request(
                    "POST",
                    "/interaction_timeline_entities",
                    params={"on_conflict": "timeline_id,entity_id"},
                    json={
                        "owner_id": owner_id,
                        "timeline_id": timeline_rows[0]["id"],
                        "entity_id": entity_id,
                    },
                    headers={"Prefer": "resolution=ignore-duplicates,return=minimal"},
                )
        return reviewed

    def ingest_meeting_notes(
        self,
        owner_id: str,
        meeting_id: str,
        transcript_id: str | None,
        occurred_at: str | None,
        notes: dict[str, Any],
        generated_by: str,
        artifact_id: str | None = None,
    ) -> dict[str, int]:
        from app.services.meeting_memory_ingestion import MeetingMemoryIngestionService

        ingestion = MeetingMemoryIngestionService()
        observations = ingestion.build_observations(meeting_id, transcript_id, notes, generated_by)
        inserted = (
            self._request(
                "POST",
                "/memory_observations",
                params={"on_conflict": "owner_id,source_key"},
                json=[{"owner_id": owner_id, **observation} for observation in observations],
                headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
            )
            if observations
            else []
        )
        summary = ingestion.build_timeline_summary(notes)
        timeline_rows = self._request(
            "POST",
            "/interaction_timeline",
            params={"on_conflict": "meeting_id,owner_id"},
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "occurred_at": occurred_at,
                "summary": summary,
                "metadata": {
                    "source": "meeting_notes",
                    "generated_by": generated_by,
                    "artifact_id": artifact_id,
                    "schema_version": "1.0",
                },
                "updated_at": datetime.now(UTC).isoformat(),
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not timeline_rows:
            raise RuntimeError("Meeting interaction timeline was not persisted.")

        decisions = ingestion.build_decisions(meeting_id, transcript_id, notes)
        decision_results = []
        for decision in decisions:
            result = self._request(
                "POST",
                "/rpc/ingest_memory_decision",
                json={
                    "p_owner_id": owner_id,
                    "p_source_key": decision["source_key"],
                    "p_title": decision["title"],
                    "p_decision_text": decision["decision_text"],
                    "p_source_meeting_id": decision["source_meeting_id"],
                    "p_source_transcript_id": decision["source_transcript_id"],
                    "p_evidence_start_seconds": decision["evidence_start_seconds"],
                    "p_evidence_end_seconds": None,
                },
            )
            if not isinstance(result, dict) or not result.get("decision", {}).get("id"):
                raise RuntimeError("The decision ledger did not return an ingested decision.")
            decision_results.append(result)

        return {
            "observations_considered": len(observations),
            "observations_inserted": len(inserted or []),
            "timeline_rows": len(timeline_rows),
            "decisions_considered": len(decisions),
            "decisions_inserted": sum(1 for result in decision_results if result.get("inserted")),
        }

    def list_relationships(
        self, owner_id: str, entity_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "created_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if entity_id:
            params["or"] = f"(source_entity_id.eq.{entity_id},target_entity_id.eq.{entity_id})"
        return self._request("GET", "/memory_entity_relationships", params=params) or []

    def create_relationship(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if payload["source_entity_id"] == payload["target_entity_id"]:
            raise ValueError("A memory relationship must connect two different entities.")
        rows = self._request(
            "POST",
            "/memory_entity_relationships",
            json={"owner_id": owner_id, **payload},
            headers={"Prefer": "return=representation"},
        )
        if not rows:
            raise RuntimeError("The memory relationship was not saved.")
        return rows[0]

    def delete_relationship(self, owner_id: str, relationship_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_entity_relationships",
            params={
                "id": f"eq.{relationship_id}",
                "owner_id": f"eq.{owner_id}",
            },
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_timeline(
        self, owner_id: str, entity_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        safe_limit = min(max(limit, 1), 200)
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "occurred_at.desc.nullslast,created_at.desc",
            "limit": str(safe_limit),
        }
        if entity_id:
            links = (
                self._request(
                    "GET",
                    "/interaction_timeline_entities",
                    params={
                        "select": "timeline_id",
                        "owner_id": f"eq.{owner_id}",
                        "entity_id": f"eq.{entity_id}",
                        "limit": "500",
                    },
                )
                or []
            )
            timeline_ids = [str(row["timeline_id"]) for row in links]
            if not timeline_ids:
                return []
            params["id"] = "in.(" + ",".join(timeline_ids) + ")"
        return self._request("GET", "/interaction_timeline", params=params) or []

    def search_memory(
        self, owner_id: str, query: str, limit: int = 25
    ) -> dict[str, list[dict[str, Any]]]:
        cleaned = re.sub(r"[%*(),\\\\]", " ", query)
        cleaned = " ".join(cleaned.split())
        if len(cleaned) < 2:
            return {"observations": [], "decisions": [], "timeline": []}
        pattern = f"*{cleaned}*"
        safe_limit = min(max(limit, 1), 50)
        observations = (
            self._request(
                "GET",
                "/memory_observations",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "content": f"ilike.{pattern}",
                    "order": "created_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        decisions = (
            self._request(
                "GET",
                "/memory_decisions",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": f"(title.ilike.{pattern},decision_text.ilike.{pattern})",
                    "order": "updated_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        timeline = (
            self._request(
                "GET",
                "/interaction_timeline",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "summary": f"ilike.{pattern}",
                    "order": "occurred_at.desc.nullslast,created_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        return {
            "observations": observations,
            "decisions": decisions,
            "timeline": timeline,
        }

    def list_decisions(
        self, owner_id: str, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 200)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/memory_decisions", params=params) or []

    def list_decision_links(
        self, owner_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_decision_links",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "order": "created_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def get_decision(self, owner_id: str, decision_id: str) -> dict[str, Any] | None:
        rows = (
            self._request(
                "GET",
                "/memory_decisions",
                params={
                    "select": "*",
                    "id": f"eq.{decision_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        return rows[0] if rows else None

    def list_decision_revisions(self, owner_id: str, decision_id: str) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_decision_revisions",
                params={
                    "select": "*",
                    "decision_id": f"eq.{decision_id}",
                    "owner_id": f"eq.{owner_id}",
                    "order": "revision_number.asc",
                    "limit": "200",
                },
            )
            or []
        )

    def create_decision(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        rpc_payload = {
            "p_owner_id": owner_id,
            "p_title": payload["title"],
            "p_decision_text": payload["decision_text"],
            "p_status": payload.get("status", "proposed"),
            "p_entity_id": payload.get("entity_id"),
            "p_source_meeting_id": payload.get("source_meeting_id"),
            "p_source_transcript_id": payload.get("source_transcript_id"),
            "p_evidence_start_seconds": payload.get("evidence_start_seconds"),
            "p_evidence_end_seconds": payload.get("evidence_end_seconds"),
            "p_change_note": payload.get("change_note"),
        }
        result = self._request("POST", "/rpc/create_memory_decision", json=rpc_payload)
        if not isinstance(result, dict) or not result.get("id"):
            raise RuntimeError("The decision ledger did not return the created decision.")
        return result

    def supersede_decision(
        self,
        owner_id: str,
        newer_decision_id: str,
        previous_decision_id: str,
        expected_revision: int,
        change_note: str,
    ) -> dict[str, Any] | None:
        result = self._request(
            "POST",
            "/rpc/supersede_memory_decision",
            json={
                "p_owner_id": owner_id,
                "p_newer_decision_id": newer_decision_id,
                "p_superseded_decision_id": previous_decision_id,
                "p_expected_revision": expected_revision,
                "p_change_note": change_note,
            },
        )
        return result if isinstance(result, dict) and result.get("link_id") else None

    def append_decision_revision(
        self, owner_id: str, decision_id: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        rpc_payload = {
            "p_owner_id": owner_id,
            "p_decision_id": decision_id,
            "p_expected_revision": payload["expected_revision"],
            "p_title": payload.get("title"),
            "p_decision_text": payload.get("decision_text"),
            "p_status": payload.get("status"),
            "p_change_note": payload.get("change_note"),
            "p_source_meeting_id": payload.get("source_meeting_id"),
            "p_source_transcript_id": payload.get("source_transcript_id"),
            "p_evidence_start_seconds": payload.get("evidence_start_seconds"),
            "p_evidence_end_seconds": payload.get("evidence_end_seconds"),
        }
        result = self._request("POST", "/rpc/append_memory_decision_revision", json=rpc_payload)
        return result if isinstance(result, dict) and result.get("id") else None

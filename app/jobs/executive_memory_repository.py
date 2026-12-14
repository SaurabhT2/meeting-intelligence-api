import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)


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

    def delete_observation(self, owner_id: str, observation_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_observations",
            params={"id": f"eq.{observation_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def delete_decision(self, owner_id: str, decision_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_decisions",
            params={"id": f"eq.{decision_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def delete_entity(self, owner_id: str, entity_id: str) -> bool:
        rows = self._request(
            "DELETE",
            "/memory_entities",
            params={"id": f"eq.{entity_id}", "owner_id": f"eq.{owner_id}"},
            headers={"Prefer": "return=representation"},
        )
        return bool(rows)

    def list_all_aliases(self, owner_id: str, limit: int = 200) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/memory_entity_aliases",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "order": "created_at.asc",
                    "limit": str(min(max(limit, 1), 500)),
                },
            )
            or []
        )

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
        clear_entity: bool = False,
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
        if clear_entity:
            update["entity_id"] = None
        elif entity_id is not None:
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
        run_id = self._start_memory_ingestion(
            owner_id, meeting_id, artifact_id, transcript_id, occurred_at, generated_by
        )
        try:
            result = self._ingest_meeting_notes(
                owner_id,
                meeting_id,
                transcript_id,
                occurred_at,
                notes,
                generated_by,
                artifact_id,
            )
        except Exception as exc:
            if run_id:
                try:
                    self._finish_memory_ingestion(owner_id, run_id, "failed", {}, str(exc))
                except Exception:
                    pass
            raise
        if run_id:
            self._finish_memory_ingestion(owner_id, run_id, "succeeded", result, None)
        return result

    def _start_memory_ingestion(
        self,
        owner_id: str,
        meeting_id: str,
        artifact_id: str | None,
        transcript_id: str | None,
        occurred_at: str | None,
        generated_by: str,
    ) -> str | None:
        if not artifact_id:
            return None
        result = self._request(
            "POST",
            "/rpc/start_memory_ingestion",
            json={
                "p_owner_id": owner_id,
                "p_meeting_id": meeting_id,
                "p_artifact_id": artifact_id,
                "p_transcript_id": transcript_id,
                "p_occurred_at": occurred_at,
                "p_generated_by": generated_by,
            },
        )
        return str(result) if result else None

    def _finish_memory_ingestion(
        self,
        owner_id: str,
        run_id: str,
        status: str,
        result: dict[str, int],
        error: str | None,
    ) -> None:
        self._request(
            "POST",
            "/rpc/finish_memory_ingestion",
            json={
                "p_owner_id": owner_id,
                "p_run_id": run_id,
                "p_status": status,
                "p_observations_considered": result.get("observations_considered", 0),
                "p_observations_inserted": result.get("observations_inserted", 0),
                "p_decisions_considered": result.get("decisions_considered", 0),
                "p_decisions_inserted": result.get("decisions_inserted", 0),
                "p_timeline_rows": result.get("timeline_rows", 0),
                "p_error_code": error[:2000] if error else None,
            },
        )

    def delete_all_memory(self, owner_id: str) -> dict[str, int]:
        deleted: dict[str, int] = {}
        for name, path in (
            ("observations", "/memory_observations"),
            ("decisions", "/memory_decisions"),
            ("priorities", "/memory_priorities"),
            ("escalations", "/memory_escalations"),
            ("timeline", "/interaction_timeline"),
            ("entities", "/memory_entities"),
            ("ingestion_runs", "/memory_ingestion_runs"),
        ):
            rows = (
                self._request(
                    "DELETE",
                    path,
                    params={"owner_id": f"eq.{owner_id}"},
                    headers={"Prefer": "return=representation"},
                )
                or []
            )
            deleted[name] = len(rows)
        return deleted

    def export_memory(self, owner_id: str) -> dict[str, list[dict[str, Any]]]:
        collections = {
            "entities": ("/memory_entities", "updated_at.desc"),
            "aliases": ("/memory_entity_aliases", "created_at.asc"),
            "relationships": ("/memory_entity_relationships", "created_at.desc"),
            "observations": ("/memory_observations", "created_at.desc"),
            "timeline": ("/interaction_timeline", "occurred_at.desc.nullslast,created_at.desc"),
            "timeline_entity_links": ("/interaction_timeline_entities", "timeline_id.asc"),
            "decisions": ("/memory_decisions", "updated_at.desc"),
            "decision_revisions": ("/memory_decision_revisions", "created_at.asc"),
            "decision_links": ("/memory_decision_links", "created_at.asc"),
            "decision_conflicts": ("/memory_decision_conflicts", "created_at.asc"),
            "priorities": ("/memory_priorities", "created_at.asc"),
            "priority_events": ("/memory_priority_events", "created_at.asc"),
            "escalations": ("/memory_escalations", "created_at.asc"),
            "ingestion_runs": ("/memory_ingestion_runs", "created_at.desc"),
        }
        exported: dict[str, list[dict[str, Any]]] = {}
        for name, (path, order) in collections.items():
            rows: list[dict[str, Any]] = []
            offset = 0
            while offset < 100000:
                page = (
                    self._request(
                        "GET",
                        path,
                        params={
                            "select": "*",
                            "owner_id": f"eq.{owner_id}",
                            "order": order,
                            "limit": "1000",
                            "offset": str(offset),
                        },
                    )
                    or []
                )
                rows.extend(page)
                if len(page) < 1000:
                    break
                offset += 1000
            exported[name] = rows
        return exported

    def list_ingestion_runs(
        self, owner_id: str, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {
            "select": "*",
            "owner_id": f"eq.{owner_id}",
            "order": "updated_at.desc",
            "limit": str(min(max(limit, 1), 100)),
        }
        if status:
            params["status"] = f"eq.{status}"
        return self._request("GET", "/memory_ingestion_runs", params=params) or []

    def retry_memory_ingestion(self, owner_id: str, run_id: str) -> dict[str, int]:
        runs = (
            self._request(
                "GET",
                "/memory_ingestion_runs",
                params={
                    "select": "*",
                    "id": f"eq.{run_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        if not runs:
            raise ValueError("Memory ingestion run was not found.")
        run = runs[0]
        if run.get("status") != "failed":
            raise ValueError("Only failed memory ingestion runs can be retried.")
        artifacts = (
            self._request(
                "GET",
                "/meeting_artifacts",
                params={
                    "select": "id,meeting_id,owner_id,content,generated_by",
                    "id": f"eq.{run['artifact_id']}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            or []
        )
        if not artifacts:
            raise ValueError("The source meeting artifact is no longer available.")
        artifact = artifacts[0]
        content = artifact.get("content") or {}
        notes = content.get("notes") if isinstance(content, dict) else None
        if not isinstance(notes, dict):
            raise ValueError("The source artifact does not contain structured meeting notes.")
        return self.ingest_meeting_notes(
            owner_id=owner_id,
            meeting_id=str(run["meeting_id"]),
            transcript_id=run.get("transcript_id"),
            occurred_at=run.get("occurred_at"),
            notes=notes,
            generated_by=str(run.get("generated_by") or artifact.get("generated_by") or "unknown"),
            artifact_id=str(run["artifact_id"]),
        )

    @staticmethod
    def _grounded_participant_names(transcript: str, participants: list[Any]) -> list[str]:
        """Accept participant names only when the exact name occurs in source transcript text."""
        import re

        accepted: list[str] = []
        seen: set[str] = set()
        for raw_name in participants:
            if not isinstance(raw_name, str):
                continue
            name = " ".join(raw_name.split()).strip(" ,.;:")
            normalized = name.casefold()
            if len(name) < 3 or normalized in seen:
                continue
            if re.fullmatch(r"(speaker|participant|unknown)(\s*[-#:]?\s*\d+)?", normalized):
                continue
            if re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", transcript, re.IGNORECASE):
                accepted.append(name)
                seen.add(normalized)
        return accepted

    def _ensure_grounded_participant_entities(
        self,
        owner_id: str,
        meeting_id: str,
        transcript: str,
        participants: list[Any],
    ) -> list[dict[str, Any]]:
        """Create person candidates only for participant names explicitly present in transcript."""
        entities: list[dict[str, Any]] = []
        for name in self._grounded_participant_names(transcript, participants):
            existing = (
                self._request(
                    "GET",
                    "/memory_entities",
                    params={
                        "select": "id,entity_type,canonical_name,attributes",
                        "owner_id": f"eq.{owner_id}",
                        "entity_type": "eq.person",
                        "canonical_name": f"ilike.{name}",
                        "limit": "20",
                    },
                )
                or []
            )
            entity = next(
                (
                    row
                    for row in existing
                    if str(row.get("canonical_name") or "").casefold() == name.casefold()
                ),
                None,
            )
            if entity is None:
                try:
                    rows = self._request(
                        "POST",
                        "/memory_entities",
                        json={
                            "owner_id": owner_id,
                            "entity_type": "person",
                            "canonical_name": name,
                            "attributes": {
                                "provenance": "meeting_participant",
                                "source_meeting_ids": [meeting_id],
                                "review_state": "suggested",
                            },
                        },
                        headers={"Prefer": "return=representation"},
                    )
                    entity = rows[0] if rows else None
                except httpx.HTTPStatusError as exc:
                    # Concurrent workflow retries may create the same canonical person.
                    if exc.response.status_code != 409:
                        raise
                    retry_rows = (
                        self._request(
                            "GET",
                            "/memory_entities",
                            params={
                                "select": "id,entity_type,canonical_name,attributes",
                                "owner_id": f"eq.{owner_id}",
                                "entity_type": "eq.person",
                                "canonical_name": f"ilike.{name}",
                                "limit": "20",
                            },
                        )
                        or []
                    )
                    entity = next(
                        (
                            row
                            for row in retry_rows
                            if str(row.get("canonical_name") or "").casefold() == name.casefold()
                        ),
                        None,
                    )
            if entity is None:
                raise RuntimeError("Grounded participant entity was not persisted.")
            entities.append(entity)
        return entities

    def _link_entities_to_meeting_timeline(
        self, owner_id: str, meeting_id: str, entities: list[dict[str, Any]]
    ) -> int:
        if not entities:
            return 0
        timeline_rows = (
            self._request(
                "GET",
                "/interaction_timeline",
                params={
                    "select": "id",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "limit": "1",
                },
            )
            or []
        )
        if not timeline_rows:
            return 0
        links = [
            {
                "owner_id": owner_id,
                "timeline_id": timeline_rows[0]["id"],
                "entity_id": entity["id"],
            }
            for entity in entities
        ]
        stored = self._request(
            "POST",
            "/interaction_timeline_entities",
            params={"on_conflict": "timeline_id,entity_id"},
            json=links,
            headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
        )
        return len(stored or [])

    def _suggest_observation_entities(
        self, owner_id: str, observations: list[dict[str, Any]]
    ) -> None:
        if not observations:
            return
        entities = (
            self._request(
                "GET",
                "/memory_entities",
                params={
                    "select": "id,canonical_name",
                    "owner_id": f"eq.{owner_id}",
                    "lifecycle_state": "eq.active",
                    "limit": "500",
                },
            )
            or []
        )
        aliases = (
            self._request(
                "GET",
                "/memory_entity_aliases",
                params={
                    "select": "entity_id,alias",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1000",
                },
            )
            or []
        )
        names_by_entity: dict[str, set[str]] = {}
        for entity in entities:
            names_by_entity.setdefault(str(entity["id"]), set()).add(
                str(entity.get("canonical_name") or "")
            )
        for alias in aliases:
            entity_id = str(alias.get("entity_id") or "")
            if entity_id in names_by_entity:
                names_by_entity[entity_id].add(str(alias.get("alias") or ""))
        candidates = [
            (entity_id, name.strip())
            for entity_id, names in names_by_entity.items()
            for name in names
            if len(name.strip()) >= 4
        ]
        for observation in observations:
            content = str(observation.get("content") or "")
            matches = {
                entity_id
                for entity_id, name in candidates
                if re.search(
                    rf"(?<![\w]){re.escape(name)}(?![\w])",
                    content,
                    flags=re.IGNORECASE,
                )
            }
            if len(matches) == 1:
                observation["entity_id"] = matches.pop()

    def _ingest_meeting_notes(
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
        transcript_rows = (
            self._request(
                "GET",
                "/transcripts",
                params={
                    "select": "content",
                    "id": f"eq.{transcript_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "owner_id": f"eq.{owner_id}",
                    "limit": "1",
                },
            )
            if transcript_id and notes.get("participants")
            else []
        )
        transcript_text = str(transcript_rows[0].get("content") or "") if transcript_rows else ""
        participant_entities = self._ensure_grounded_participant_entities(
            owner_id, meeting_id, transcript_text, notes.get("participants") or []
        )
        self._suggest_observation_entities(owner_id, observations)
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
        self._link_entities_to_meeting_timeline(owner_id, meeting_id, participant_entities)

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
            "decision_conflicts_detected": self._detect_decision_conflicts(
                owner_id, [result["decision"] for result in decision_results]
            ),
        }

    def _detect_decision_conflicts(self, owner_id: str, new_decisions: list[dict[str, Any]]) -> int:
        """Store reviewable contradiction candidates for newly ingested decisions (P4-11).

        Candidates never alter a decision. Storage ignores duplicates, so a retried ingestion
        keeps any confirmed/dismissed review. A detection failure must not fail ingestion of
        the meeting's notes; it is logged and the owner can rescan on demand.
        """
        from app.services.executive_insights import find_decision_conflicts

        if not new_decisions:
            return 0
        try:
            existing = (
                self._request(
                    "GET",
                    "/memory_decisions",
                    params={
                        "select": "id,title,decision_text,status",
                        "owner_id": f"eq.{owner_id}",
                        "status": "in.(proposed,accepted,implemented)",
                        "order": "updated_at.desc",
                        "limit": "500",
                    },
                )
                or []
            )
            candidates = find_decision_conflicts(new_decisions, existing)
            if not candidates:
                return 0
            stored = (
                self._request(
                    "POST",
                    "/memory_decision_conflicts",
                    params={"on_conflict": "owner_id,decision_a_id,decision_b_id"},
                    json=[
                        {"owner_id": owner_id, "detected_by": "rules-v1", **item}
                        for item in candidates
                    ],
                    headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
                )
                or []
            )
            return len(stored)
        except httpx.HTTPError:
            logger.warning("Decision conflict detection failed; owner can rescan.", exc_info=True)
            return 0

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

    def get_entity_context(
        self, owner_id: str, entity_id: str, limit: int = 50
    ) -> dict[str, Any] | None:
        entity = self.get_entity(owner_id, entity_id)
        if not entity:
            return None
        safe_limit = min(max(limit, 1), 100)
        observations = (
            self._request(
                "GET",
                "/memory_observations",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "entity_id": f"eq.{entity_id}",
                    "review_state": "in.(confirmed,corrected)",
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
                    "entity_id": f"eq.{entity_id}",
                    "status": "in.(proposed,accepted,implemented)",
                    "order": "updated_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        relationships = self.list_relationships(owner_id, entity_id, safe_limit)
        timeline = self.list_timeline(owner_id, entity_id, safe_limit)
        aliases = self.list_aliases(owner_id, entity_id)
        return {
            "entity": entity,
            "aliases": aliases,
            "observations": observations,
            "decisions": decisions,
            "relationships": relationships,
            "recent_interactions": timeline,
        }

    def search_memory(
        self, owner_id: str, query: str, limit: int = 25
    ) -> dict[str, list[dict[str, Any]]]:
        cleaned = re.sub(r"[%*(),\\\\]", " ", query)
        stopwords = {
            "a",
            "an",
            "and",
            "are",
            "as",
            "at",
            "be",
            "before",
            "between",
            "by",
            "can",
            "could",
            "did",
            "do",
            "does",
            "for",
            "from",
            "had",
            "has",
            "have",
            "he",
            "her",
            "how",
            "i",
            "in",
            "into",
            "is",
            "it",
            "meeting",
            "meetings",
            "of",
            "on",
            "or",
            "our",
            "she",
            "should",
            "that",
            "the",
            "their",
            "them",
            "there",
            "these",
            "they",
            "this",
            "those",
            "to",
            "was",
            "we",
            "were",
            "what",
            "when",
            "where",
            "which",
            "who",
            "why",
            "will",
            "with",
            "would",
            "you",
            "your",
        }
        terms = list(
            dict.fromkeys(
                token
                for token in re.findall(r"[\w'-]+", cleaned.casefold())
                if len(token) >= 3 and token not in stopwords
            )
        )[:6]
        if not terms:
            terms = [cleaned.strip()]
        if not terms or not terms[0]:
            return {
                "entities": [],
                "aliases": [],
                "observations": [],
                "decisions": [],
                "timeline": [],
            }

        safe_limit = min(max(limit, 1), 50)

        def any_term(field: str) -> str:
            clauses = ",".join(f"{field}.ilike.*{term}*" for term in terms)
            return f"({clauses})"

        entities = (
            self._request(
                "GET",
                "/memory_entities",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": any_term("canonical_name"),
                    "order": "updated_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        aliases = (
            self._request(
                "GET",
                "/memory_entity_aliases",
                params={
                    "select": "*,entity:memory_entities(id,entity_type,canonical_name)",
                    "owner_id": f"eq.{owner_id}",
                    "or": any_term("alias"),
                    "order": "created_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        observations = (
            self._request(
                "GET",
                "/memory_observations",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": any_term("content"),
                    "review_state": "in.(confirmed,corrected)",
                    "order": "created_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        decision_clauses = [
            f"{field}.ilike.*{term}*" for term in terms for field in ("title", "decision_text")
        ]
        decisions = (
            self._request(
                "GET",
                "/memory_decisions",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "or": f"({','.join(decision_clauses)})",
                    "status": "in.(proposed,accepted,implemented)",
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
                    "or": any_term("summary"),
                    "order": "occurred_at.desc.nullslast,created_at.desc",
                    "limit": str(safe_limit),
                },
            )
            or []
        )
        return {
            "entities": entities,
            "aliases": aliases,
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

    def list_decision_links(self, owner_id: str, limit: int = 200) -> list[dict[str, Any]]:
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
            "p_entity_id": payload.get("entity_id"),
        }
        result = self._request("POST", "/rpc/append_memory_decision_revision", json=rpc_payload)
        return result if isinstance(result, dict) and result.get("id") else None

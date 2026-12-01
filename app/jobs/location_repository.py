import math
from datetime import UTC, datetime
from typing import Any

import httpx

from app.jobs.location_context_repository import LocationContextMixin


class LocationRepository(LocationContextMixin):
    """Owner-scoped Phase 6 location persistence; called only after API JWT verification."""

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

    def _list(self, table: str, owner_id: str, extra: dict[str, str] | None = None) -> list[dict]:
        params = {"select": "*", "owner_id": f"eq.{owner_id}", "order": "created_at.desc"}
        params.update(extra or {})
        return self._request("GET", f"/{table}", params=params) or []

    def _all(self, table: str, owner_id: str) -> list[dict]:
        result: list[dict] = []
        offset = 0
        while True:
            rows = (
                self._request(
                    "GET",
                    f"/{table}",
                    params={"select": "*", "owner_id": f"eq.{owner_id}", "order": "created_at.asc"},
                    headers={"Range": f"{offset}-{offset + 499}"},
                )
                or []
            )
            result.extend(rows)
            if len(rows) < 500:
                return result
            offset += 500

    def _delete(self, table: str, owner_id: str, extra: dict[str, str] | None = None) -> int:
        params = {"owner_id": f"eq.{owner_id}"}
        params.update(extra or {})
        rows = (
            self._request(
                "DELETE", f"/{table}", params=params, headers={"Prefer": "return=representation"}
            )
            or []
        )
        return len(rows)

    def list_meetings(self, owner_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/meetings",
                params={
                    "select": "id,title,started_at,ended_at,source",
                    "owner_id": f"eq.{owner_id}",
                    "order": "started_at.desc",
                    "limit": str(min(max(limit, 1), 200)),
                },
            )
            or []
        )

    def get_preferences(self, owner_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/meeting_location_preferences",
            params={"select": "*", "owner_id": f"eq.{owner_id}", "limit": "1"},
        )
        if rows:
            return rows[0]
        return {
            "owner_id": owner_id,
            "enabled": False,
            "allow_exact": False,
            "consent_version": "phase6-v1",
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def update_preferences(self, owner_id: str, enabled: bool, allow_exact: bool) -> dict[str, Any]:
        if allow_exact and not enabled:
            raise ValueError("Exact location requires global location tagging to be enabled.")
        now = datetime.now(UTC).isoformat()
        rows = self._request(
            "POST",
            "/meeting_location_preferences",
            params={"on_conflict": "owner_id"},
            json={
                "owner_id": owner_id,
                "enabled": enabled,
                "allow_exact": allow_exact,
                "consent_version": "phase6-v1",
                "updated_at": now,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not enabled:
            self._request(
                "PATCH",
                "/meeting_location_consents",
                params={"owner_id": f"eq.{owner_id}", "enabled": "eq.true"},
                json={
                    "enabled": False,
                    "allow_exact": False,
                    "revoked_at": now,
                    "updated_at": now,
                },
            )
        elif not allow_exact:
            # Turning off global exact precision must not silently restore old
            # per-meeting exact consent if the owner later re-enables it.
            self._request(
                "PATCH",
                "/meeting_location_consents",
                params={
                    "owner_id": f"eq.{owner_id}",
                    "enabled": "eq.true",
                    "allow_exact": "eq.true",
                },
                json={"allow_exact": False, "updated_at": now},
            )
        self._request(
            "POST",
            "/meeting_location_consent_events",
            json={
                "owner_id": owner_id,
                "meeting_id": None,
                "scope": "global",
                "enabled": enabled,
                "allow_exact": allow_exact,
                "consent_version": "phase6-v1",
            },
        )
        if not rows:
            raise RuntimeError("Location preferences were not saved.")
        return rows[0]

    def set_meeting_consent(
        self, owner_id: str, meeting_id: str, enabled: bool, allow_exact: bool
    ) -> dict[str, Any]:
        preferences = self.get_preferences(owner_id)
        if enabled and not preferences["enabled"]:
            raise PermissionError("Enable global location tagging before consenting to a meeting.")
        if allow_exact and (not enabled or not preferences["allow_exact"]):
            raise PermissionError("Exact location requires separate global and meeting consent.")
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
            raise LookupError("Meeting not found.")
        now = datetime.now(UTC).isoformat()
        consent = {
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "enabled": enabled,
            "allow_exact": allow_exact if enabled else False,
            "consent_version": "phase6-v1",
            "consented_at": now if enabled else None,
            "revoked_at": None if enabled else now,
            "updated_at": now,
        }
        rows = self._request(
            "POST",
            "/meeting_location_consents",
            params={"on_conflict": "meeting_id,owner_id"},
            json=consent,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        self._request(
            "POST",
            "/meeting_location_consent_events",
            json={
                "owner_id": owner_id,
                "meeting_id": meeting_id,
                "scope": "meeting",
                "enabled": enabled,
                "allow_exact": consent["allow_exact"],
                "consent_version": "phase6-v1",
            },
        )
        if not rows:
            raise RuntimeError("Meeting location consent was not saved.")
        return rows[0]

    def get_meeting_consent(self, owner_id: str, meeting_id: str) -> dict[str, Any] | None:
        rows = self._request(
            "GET",
            "/meeting_location_consents",
            params={
                "select": "*",
                "owner_id": f"eq.{owner_id}",
                "meeting_id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        return rows[0] if rows else None

    @staticmethod
    def _snapshot_response(row: dict[str, Any]) -> dict[str, Any]:
        result = dict(row)
        result["precision"] = result.pop("precision_level", result.get("precision", "approximate"))
        result.pop("idempotency_key", None)
        return result

    def create_snapshot(
        self, owner_id: str, meeting_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        preferences = self.get_preferences(owner_id)
        consent = self.get_meeting_consent(owner_id, meeting_id)
        if (
            not preferences["enabled"]
            or not consent
            or not consent["enabled"]
            or consent["revoked_at"]
        ):
            raise PermissionError("Location consent is not active for this meeting.")
        precision = payload.get("precision", "approximate")
        if precision == "exact" and (not preferences["allow_exact"] or not consent["allow_exact"]):
            raise PermissionError("Exact location requires separate global and meeting consent.")
        existing = self._request(
            "GET",
            "/meeting_location_snapshots",
            params={
                "select": "*",
                "owner_id": f"eq.{owner_id}",
                "idempotency_key": f"eq.{payload['idempotency_key']}",
                "limit": "1",
            },
        )
        if existing:
            return self._snapshot_response(existing[0])
        latitude = payload.get("latitude")
        longitude = payload.get("longitude")
        if precision == "approximate" and latitude is not None:
            latitude = round(float(latitude), 3)
            longitude = round(float(longitude), 3)
        if latitude is None:
            precision = "approximate"
        row = {
            "owner_id": owner_id,
            "meeting_id": meeting_id,
            "boundary": payload["boundary"],
            "precision_level": precision,
            "latitude": latitude,
            "longitude": longitude,
            "venue_label": (payload.get("venue_label") or "").strip() or None,
            "captured_at": payload.get("captured_at") or datetime.now(UTC).isoformat(),
            "source": payload["source"],
            "consent_version": "phase6-v1",
            "idempotency_key": payload["idempotency_key"],
            "updated_at": datetime.now(UTC).isoformat(),
        }
        rows = self._request(
            "POST",
            "/meeting_location_snapshots",
            params={"on_conflict": "meeting_id,owner_id,boundary"},
            json=row,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            raise RuntimeError("Location snapshot was not saved.")
        return self._snapshot_response(rows[0])

    def list_meeting_snapshots(self, owner_id: str, meeting_id: str) -> list[dict[str, Any]]:
        rows = (
            self._request(
                "GET",
                "/meeting_location_snapshots",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "meeting_id": f"eq.{meeting_id}",
                    "order": "captured_at.asc",
                    "limit": "100",
                },
            )
            or []
        )
        return [self._snapshot_response(row) for row in rows]

    def search(
        self,
        owner_id: str,
        query: str | None = None,
        from_at: str | None = None,
        to_at: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        radius_meters: float | None = None,
        entity_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if radius_meters is not None:
            if latitude is None or longitude is None:
                raise ValueError("A radius search requires latitude and longitude.")
            if not 1 <= radius_meters <= 100_000:
                raise ValueError("Search radius must be between 1 and 100,000 metres.")
        rows = (
            self._request(
                "POST",
                "/rpc/search_meeting_locations",
                json={
                    "p_owner_id": owner_id,
                    "p_query": query,
                    "p_from": from_at,
                    "p_to": to_at,
                    "p_latitude": latitude,
                    "p_longitude": longitude,
                    "p_radius_meters": radius_meters,
                    "p_entity_id": entity_id,
                    "p_limit": min(max(limit, 1), 500),
                },
            )
            or []
        )
        # A snapshot can be linked to both an account and a project. Return one
        # timeline/search row per physical capture while retaining the first link.
        unique: dict[str, dict[str, Any]] = {}
        for row in rows:
            normalized = self._snapshot_response(row)
            unique.setdefault(normalized["id"], normalized)
        return list(unique.values())

    def create_association(
        self, owner_id: str, snapshot_id: str, entity_id: str, association_type: str
    ) -> dict[str, Any]:
        entities = self._request(
            "GET",
            "/memory_entities",
            params={
                "select": "id,entity_type",
                "id": f"eq.{entity_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        expected_type = "account" if association_type == "account" else "project"
        if not entities or entities[0]["entity_type"] != expected_type:
            raise LookupError("The selected account or project entity was not found.")
        snapshots = self._request(
            "GET",
            "/meeting_location_snapshots",
            params={
                "select": "id",
                "id": f"eq.{snapshot_id}",
                "owner_id": f"eq.{owner_id}",
                "limit": "1",
            },
        )
        if not snapshots:
            raise LookupError("Location snapshot not found.")
        rows = self._request(
            "POST",
            "/meeting_location_entity_links",
            params={"on_conflict": "snapshot_id,entity_id,association_type"},
            json={
                "owner_id": owner_id,
                "snapshot_id": snapshot_id,
                "entity_id": entity_id,
                "association_type": association_type,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        if not rows:
            rows = self._request(
                "GET",
                "/meeting_location_entity_links",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "snapshot_id": f"eq.{snapshot_id}",
                    "entity_id": f"eq.{entity_id}",
                    "association_type": f"eq.{association_type}",
                    "limit": "1",
                },
            )
        if not rows:
            raise RuntimeError("Location association was not saved.")
        return rows[0]

    def delete_association(self, owner_id: str, snapshot_id: str, entity_id: str) -> bool:
        rows = (
            self._request(
                "DELETE",
                "/meeting_location_entity_links",
                params={
                    "owner_id": f"eq.{owner_id}",
                    "snapshot_id": f"eq.{snapshot_id}",
                    "entity_id": f"eq.{entity_id}",
                },
                headers={"Prefer": "return=representation"},
            )
            or []
        )
        return bool(rows)

    def travel_timeline(
        self,
        owner_id: str,
        from_at: str | None = None,
        to_at: str | None = None,
        event_id: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.search(owner_id, from_at=from_at, to_at=to_at, limit=500)
        if event_id is not None:
            self.get_event(owner_id, event_id)  # 404 for events the user does not own
            in_event = set(self._event_meeting_ids(owner_id, event_id))
            rows = [row for row in rows if str(row["meeting_id"]) in in_event]
        rows.sort(key=lambda row: row["captured_at"])
        timeline: list[dict[str, Any]] = []
        previous: dict[str, Any] | None = None
        for row in rows:
            item = self._snapshot_response(row)
            distance = None
            if previous and all(
                previous.get(key) is not None and item.get(key) is not None
                for key in ("latitude", "longitude")
            ):
                distance = self._distance_meters(
                    previous["latitude"],
                    previous["longitude"],
                    item["latitude"],
                    item["longitude"],
                )
            item["straight_line_distance_from_previous_meters"] = distance
            timeline.append(item)
            previous = item
        return timeline

    @staticmethod
    def _distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        radius = 6_371_000.0
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        d_phi = math.radians(lat2 - lat1)
        d_lambda = math.radians(lon2 - lon1)
        a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
        return radius * 2 * math.asin(math.sqrt(min(1.0, a)))

    def location_briefing(self, owner_id: str, entity_id: str) -> dict[str, Any]:
        rows = self.search(owner_id, entity_id=entity_id, limit=100)
        rows.sort(key=lambda row: row["captured_at"], reverse=True)
        venues = [row["venue_label"] for row in rows if row.get("venue_label")]
        return {
            "entity_id": entity_id,
            "generated_at": datetime.now(UTC).isoformat(),
            "location_context_count": len(rows),
            "latest_location": rows[0] if rows else None,
            "recent_venues": list(dict.fromkeys(venues))[:10],
            "recent_locations": rows[:10],
            "inference_policy": (
                "Only explicitly associated meeting locations are included; "
                "no sensitive inference is performed."
            ),
        }

    def export(self, owner_id: str) -> dict[str, Any]:
        preferences = self.get_preferences(owner_id)
        return {
            "format_version": 1,
            "exported_at": datetime.now(UTC).isoformat(),
            "preferences": preferences,
            "meeting_consents": self._all("meeting_location_consents", owner_id),
            "snapshots": [
                self._snapshot_response(row)
                for row in self._all("meeting_location_snapshots", owner_id)
            ],
            "associations": self._all("meeting_location_entity_links", owner_id),
            "consent_events": self._all("meeting_location_consent_events", owner_id),
            **self.export_context(owner_id),
        }

    def delete_snapshot(self, owner_id: str, snapshot_id: str) -> bool:
        return bool(
            self._delete("meeting_location_snapshots", owner_id, {"id": f"eq.{snapshot_id}"})
        )

    def delete_meeting_location_data(self, owner_id: str, meeting_id: str) -> dict[str, int]:
        snapshots = self._delete(
            "meeting_location_snapshots", owner_id, {"meeting_id": f"eq.{meeting_id}"}
        )
        consents = self._delete(
            "meeting_location_consents", owner_id, {"meeting_id": f"eq.{meeting_id}"}
        )
        events = self._delete(
            "meeting_location_consent_events", owner_id, {"meeting_id": f"eq.{meeting_id}"}
        )
        return {"snapshots": snapshots, "consents": consents, "events": events}

    def delete_all_location_data(self, owner_id: str) -> dict[str, int]:
        associations = self._delete("meeting_location_entity_links", owner_id)
        snapshots = self._delete("meeting_location_snapshots", owner_id)
        consents = self._delete("meeting_location_consents", owner_id)
        events = self._delete("meeting_location_consent_events", owner_id)
        preferences = self._delete("meeting_location_preferences", owner_id)
        context = self.delete_context(owner_id)
        return {
            "associations": associations,
            "snapshots": snapshots,
            "consents": consents,
            "events": events,
            "preferences": preferences,
            **context,
        }

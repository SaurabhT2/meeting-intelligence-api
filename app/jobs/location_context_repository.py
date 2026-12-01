"""Phase 6 completion persistence: venue library (P6-03), map view (P6-04), events (P6-08).

Mixed into ``LocationRepository``. Every query is explicitly owner-scoped because the API talks to
PostgREST with the service role, which bypasses RLS.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from app.services.location_events import build_event_briefing, local_date, resolve_timezone
from app.services.location_map import (
    HANDOFF_DISCLOSURE,
    build_map_view,
    suggest_venues,
)

MAX_EVENT_SPAN_DAYS = 30
MAX_VENUES = 500
_RETURN = {"Prefer": "return=representation"}


class LocationConflictError(Exception):
    """The request conflicts with existing data (for example a duplicate venue name)."""


class LocationContextMixin:
    # Provided by LocationRepository.
    _request: Any
    _list: Any
    _all: Any
    _delete: Any
    get_preferences: Any
    get_meeting_consent: Any
    list_meeting_snapshots: Any
    _snapshot_response: Any

    # ----------------------------------------------------------------- guards

    def _require_location_enabled(self, owner_id: str) -> None:
        if not self.get_preferences(owner_id).get("enabled"):
            raise PermissionError("Turn on location tagging before using this feature.")

    def _consent_active(self, owner_id: str, meeting_id: str) -> bool:
        if not self.get_preferences(owner_id).get("enabled"):
            return False
        consent = self.get_meeting_consent(owner_id, meeting_id)
        return bool(consent and consent.get("enabled") and not consent.get("revoked_at"))

    def _get_owned_snapshot(self, owner_id: str, snapshot_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/meeting_location_snapshots",
            params={
                "select": "*",
                "owner_id": f"eq.{owner_id}",
                "id": f"eq.{snapshot_id}",
                "limit": "1",
            },
        )
        if not rows:
            raise LookupError("Snapshot not found.")
        return rows[0]

    def _require_owned_meeting(self, owner_id: str, meeting_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/meetings",
            params={
                "select": "id,title,started_at,ended_at",
                "owner_id": f"eq.{owner_id}",
                "id": f"eq.{meeting_id}",
                "limit": "1",
            },
        )
        if not rows:
            raise LookupError("Meeting not found.")
        return rows[0]

    # ------------------------------------------------------- P6-03 venue library

    def list_venues(self, owner_id: str) -> list[dict[str, Any]]:
        return self._list(
            "meeting_location_venues",
            owner_id,
            {"order": "name.asc", "limit": str(MAX_VENUES)},
        )

    def create_venue(
        self, owner_id: str, snapshot_id: str, name: str, radius_meters: int = 250
    ) -> dict[str, Any]:
        """Save a venue from one of the user's own consented snapshots, at approximate precision."""
        self._require_location_enabled(owner_id)
        snapshot = self._get_owned_snapshot(owner_id, snapshot_id)
        if not self._consent_active(owner_id, snapshot["meeting_id"]):
            raise PermissionError("Location consent is not active for this meeting.")
        if snapshot.get("latitude") is None or snapshot.get("longitude") is None:
            raise ValueError("This snapshot has no coordinates to save as a venue.")
        cleaned = name.strip()
        existing = self.list_venues(owner_id)
        if len(existing) >= MAX_VENUES:
            raise ValueError("Venue library is full. Delete a venue before adding another.")
        if any(str(v["name"]).strip().lower() == cleaned.lower() for v in existing):
            raise LocationConflictError("A venue with that name already exists.")
        rows = self._request(
            "POST",
            "/meeting_location_venues",
            json={
                "owner_id": owner_id,
                "name": cleaned,
                # Always stored at approximate precision, even if the source snapshot was exact.
                "latitude": round(float(snapshot["latitude"]), 3),
                "longitude": round(float(snapshot["longitude"]), 3),
                "radius_meters": radius_meters,
            },
            headers=_RETURN,
        )
        return rows[0]

    def delete_venue(self, owner_id: str, venue_id: str) -> bool:
        return bool(self._delete("meeting_location_venues", owner_id, {"id": f"eq.{venue_id}"}))

    def suggest_snapshot_venues(self, owner_id: str, snapshot_id: str) -> list[dict[str, Any]]:
        """Suggest the user's own saved venues near a snapshot. Never applies anything."""
        snapshot = self._get_owned_snapshot(owner_id, snapshot_id)
        if not self._consent_active(owner_id, snapshot["meeting_id"]):
            raise PermissionError("Location consent is not active for this meeting.")
        if snapshot.get("latitude") is None or snapshot.get("longitude") is None:
            return []
        return suggest_venues(
            float(snapshot["latitude"]), float(snapshot["longitude"]), self.list_venues(owner_id)
        )

    def set_snapshot_venue(
        self,
        owner_id: str,
        snapshot_id: str,
        venue_id: str | None,
        venue_label: str | None,
    ) -> dict[str, Any]:
        """Apply a user-confirmed venue (from the library, free text, or cleared) to a snapshot."""
        snapshot = self._get_owned_snapshot(owner_id, snapshot_id)
        if not self._consent_active(owner_id, snapshot["meeting_id"]):
            raise PermissionError("Location consent is not active for this meeting.")
        label: str | None
        if venue_id is not None:
            rows = self._request(
                "GET",
                "/meeting_location_venues",
                params={
                    "select": "*",
                    "owner_id": f"eq.{owner_id}",
                    "id": f"eq.{venue_id}",
                    "limit": "1",
                },
            )
            if not rows:
                raise LookupError("Venue not found.")
            label = rows[0]["name"]
        else:
            label = venue_label.strip() if venue_label and venue_label.strip() else None
        if label is None and (
            snapshot.get("latitude") is None or snapshot.get("longitude") is None
        ):
            raise ValueError("A snapshot without coordinates needs a venue label.")
        updated = self._request(
            "PATCH",
            "/meeting_location_snapshots",
            params={"owner_id": f"eq.{owner_id}", "id": f"eq.{snapshot_id}"},
            json={"venue_label": label},
            headers=_RETURN,
        )
        return self._snapshot_response(updated[0])

    # --------------------------------------------------------- P6-04 map view

    def meeting_map(self, owner_id: str, meeting_id: str) -> dict[str, Any]:
        self._require_owned_meeting(owner_id, meeting_id)
        if not self._consent_active(owner_id, meeting_id):
            return {
                "meeting_id": meeting_id,
                "status": "consent_required",
                "basemap": "none",
                "handoff_disclosure": HANDOFF_DISCLOSURE,
                "points": [],
                "labels": [],
            }
        view = build_map_view(self.list_meeting_snapshots(owner_id, meeting_id))
        view["meeting_id"] = meeting_id
        return view

    # ------------------------------------------------- P6-08 conference / offsite

    def _event_meeting_ids(self, owner_id: str, event_id: str) -> list[str]:
        rows = self._list(
            "meeting_location_event_meetings", owner_id, {"event_id": f"eq.{event_id}"}
        )
        return [str(row["meeting_id"]) for row in rows]

    def get_event(self, owner_id: str, event_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/meeting_location_events",
            params={
                "select": "*",
                "owner_id": f"eq.{owner_id}",
                "id": f"eq.{event_id}",
                "limit": "1",
            },
        )
        if not rows:
            raise LookupError("Event not found.")
        event = rows[0]
        event["meeting_count"] = len(self._event_meeting_ids(owner_id, event_id))
        return event

    def list_events(self, owner_id: str) -> list[dict[str, Any]]:
        events = self._list("meeting_location_events", owner_id, {"order": "starts_on.desc"})
        counts: dict[str, int] = {}
        for row in self._all("meeting_location_event_meetings", owner_id):
            counts[str(row["event_id"])] = counts.get(str(row["event_id"]), 0) + 1
        for event in events:
            event["meeting_count"] = counts.get(str(event["id"]), 0)
        return events

    @staticmethod
    def _validate_event_window(starts_on: Any, ends_on: Any) -> None:
        start = starts_on if isinstance(starts_on, date) else date.fromisoformat(str(starts_on))
        end = ends_on if isinstance(ends_on, date) else date.fromisoformat(str(ends_on))
        if end < start:
            raise ValueError("An event cannot end before it starts.")
        if (end - start).days > MAX_EVENT_SPAN_DAYS:
            raise ValueError("An event can span at most 31 days.")

    def create_event(self, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._require_location_enabled(owner_id)
        self._validate_event_window(payload["starts_on"], payload["ends_on"])
        rows = self._request(
            "POST",
            "/meeting_location_events",
            json={
                "owner_id": owner_id,
                "name": payload["name"],
                "kind": payload["kind"],
                "starts_on": str(payload["starts_on"]),
                "ends_on": str(payload["ends_on"]),
                "timezone": payload.get("timezone") or "UTC",
                "venue_label": payload.get("venue_label"),
            },
            headers=_RETURN,
        )
        event = rows[0]
        event["meeting_count"] = 0
        return event

    def update_event(self, owner_id: str, event_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        current = self.get_event(owner_id, event_id)
        if not changes:
            return current
        merged_start = changes.get("starts_on", current["starts_on"])
        merged_end = changes.get("ends_on", current["ends_on"])
        self._validate_event_window(merged_start, merged_end)
        body = {
            key: (str(value) if isinstance(value, date) else value)
            for key, value in changes.items()
        }
        body["updated_at"] = datetime.now(UTC).isoformat()
        rows = self._request(
            "PATCH",
            "/meeting_location_events",
            params={"owner_id": f"eq.{owner_id}", "id": f"eq.{event_id}"},
            json=body,
            headers=_RETURN,
        )
        event = rows[0]
        event["meeting_count"] = current["meeting_count"]
        return event

    def delete_event(self, owner_id: str, event_id: str) -> bool:
        # Membership rows cascade; the meetings themselves are never touched.
        return bool(self._delete("meeting_location_events", owner_id, {"id": f"eq.{event_id}"}))

    def attach_meeting_to_event(
        self, owner_id: str, event_id: str, meeting_id: str
    ) -> dict[str, Any]:
        self.get_event(owner_id, event_id)
        self._require_owned_meeting(owner_id, meeting_id)
        rows = self._request(
            "POST",
            "/meeting_location_event_meetings",
            params={"on_conflict": "meeting_id,owner_id"},
            json={"event_id": event_id, "meeting_id": meeting_id, "owner_id": owner_id},
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return rows[0]

    def detach_meeting_from_event(self, owner_id: str, event_id: str, meeting_id: str) -> bool:
        return bool(
            self._delete(
                "meeting_location_event_meetings",
                owner_id,
                {"event_id": f"eq.{event_id}", "meeting_id": f"eq.{meeting_id}"},
            )
        )

    def event_briefing(self, owner_id: str, event_id: str) -> dict[str, Any]:
        event = self.get_event(owner_id, event_id)
        meeting_ids = self._event_meeting_ids(owner_id, event_id)
        meetings: list[dict[str, Any]] = []
        if meeting_ids:
            meetings = (
                self._request(
                    "GET",
                    "/meetings",
                    params={
                        "select": "id,title,started_at,ended_at",
                        "owner_id": f"eq.{owner_id}",
                        "id": f"in.({','.join(meeting_ids)})",
                        "limit": "500",
                    },
                )
                or []
            )
        rows: list[dict[str, Any]] = []
        if meetings:
            tz = resolve_timezone(event.get("timezone"))
            days = [
                date.fromisoformat(str(event["starts_on"])),
                date.fromisoformat(str(event["ends_on"])),
            ]
            days += [d for m in meetings if (d := local_date(m.get("started_at"), tz))]
            window_start = datetime.combine(min(days) - timedelta(days=1), datetime.min.time(), UTC)
            window_end = datetime.combine(max(days) + timedelta(days=2), datetime.min.time(), UTC)
            # Raw RPC rows: the consent join lives in SQL, so hidden snapshots never come back.
            rows = (
                self._request(
                    "POST",
                    "/rpc/search_meeting_locations",
                    json={
                        "p_owner_id": owner_id,
                        "p_query": None,
                        "p_from": window_start.isoformat(),
                        "p_to": window_end.isoformat(),
                        "p_latitude": None,
                        "p_longitude": None,
                        "p_radius_meters": None,
                        "p_entity_id": None,
                        "p_limit": 500,
                    },
                )
                or []
            )
        return build_event_briefing(event, meetings, rows)

    # ------------------------------------------------------ export / delete hooks

    def export_context(self, owner_id: str) -> dict[str, Any]:
        return {
            "venues": self._all("meeting_location_venues", owner_id),
            "events": self._all("meeting_location_events", owner_id),
            "event_meetings": self._all("meeting_location_event_meetings", owner_id),
        }

    def delete_context(self, owner_id: str) -> dict[str, int]:
        # Order matters only for counts: membership cascades from events.
        event_meetings = self._delete("meeting_location_event_meetings", owner_id)
        events = self._delete("meeting_location_events", owner_id)
        venues = self._delete("meeting_location_venues", owner_id)
        return {"event_meetings": event_meetings, "location_events": events, "venues": venues}

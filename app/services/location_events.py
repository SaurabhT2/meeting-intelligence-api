"""Conference / offsite event briefing assembly for Phase 6 (P6-08).

Pure functions: the repository fetches rows, this module groups them. Everything is derived from
the user's own meetings and from snapshots that already passed the consent join, so the briefing
never exposes location the user has not consented to.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

INFERENCE_POLICY = (
    "Grouping is explicit: only meetings you attached to this event are included. "
    "Nothing is inferred from proximity or dates."
)


def parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def resolve_timezone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def local_date(value: Any, tz: ZoneInfo) -> date | None:
    parsed = parse_timestamp(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("UTC"))
    return parsed.astimezone(tz).date()


def _date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def _as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def build_event_briefing(
    event: Mapping[str, Any],
    meetings: Iterable[Mapping[str, Any]],
    search_rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Group an event's meetings by local day with consented venues and explicitly linked entities.

    ``search_rows`` are raw rows from the consent-filtered location search; a snapshot linked to
    several entities appears several times, so snapshots are de-duplicated by id and entities are
    collected from every row.
    """
    tz = resolve_timezone(event.get("timezone"))
    starts_on = _as_date(event["starts_on"])
    ends_on = _as_date(event["ends_on"])
    meetings = list(meetings)
    event_meeting_ids = {str(meeting["id"]) for meeting in meetings}

    snapshots_by_meeting: dict[str, dict[str, dict[str, Any]]] = {}
    entity_meetings: dict[tuple[str, str], dict[str, Any]] = {}
    for row in search_rows:
        meeting_id = str(row.get("meeting_id"))
        if meeting_id not in event_meeting_ids:
            continue
        snapshot_id = str(row.get("id"))
        snapshots_by_meeting.setdefault(meeting_id, {}).setdefault(
            snapshot_id,
            {
                "boundary": row.get("boundary"),
                "precision": row.get("precision", row.get("precision_level")),
                "venue_label": row.get("venue_label"),
                "captured_at": row.get("captured_at"),
            },
        )
        if row.get("entity_id"):
            key = (str(row["entity_id"]), str(row.get("association_type")))
            bucket = entity_meetings.setdefault(
                key,
                {
                    "entity_id": str(row["entity_id"]),
                    "name": row.get("entity_name"),
                    "association_type": row.get("association_type"),
                    "meeting_ids": set(),
                },
            )
            bucket["meeting_ids"].add(meeting_id)

    day_map: dict[date, dict[str, Any]] = {
        day: {
            "date": day.isoformat(),
            "outside_event_window": False,
            "meetings": [],
            "venues": [],
        }
        for day in _date_range(starts_on, ends_on)
    }
    undated: list[dict[str, Any]] = []

    for meeting in sorted(meetings, key=lambda m: str(m.get("started_at") or "")):
        meeting_id = str(meeting["id"])
        snapshots = sorted(
            snapshots_by_meeting.get(meeting_id, {}).values(),
            key=lambda s: 0 if s["boundary"] == "start" else 1,
        )
        entry = {
            "meeting_id": meeting_id,
            "title": meeting.get("title"),
            "started_at": meeting.get("started_at"),
            "ended_at": meeting.get("ended_at"),
            "snapshots": snapshots,
        }
        day = local_date(meeting.get("started_at"), tz)
        if day is None:
            undated.append(entry)
            continue
        bucket = day_map.setdefault(
            day,
            {
                "date": day.isoformat(),
                "outside_event_window": not (starts_on <= day <= ends_on),
                "meetings": [],
                "venues": [],
            },
        )
        bucket["meetings"].append(entry)
        for snapshot in snapshots:
            label = snapshot.get("venue_label")
            if label and label not in bucket["venues"]:
                bucket["venues"].append(label)

    days = [day_map[key] for key in sorted(day_map)]
    venues: list[str] = []
    if event.get("venue_label"):
        venues.append(event["venue_label"])
    for day in days:
        for label in day["venues"]:
            if label not in venues:
                venues.append(label)

    entities = sorted(
        (
            {
                "entity_id": bucket["entity_id"],
                "name": bucket["name"],
                "association_type": bucket["association_type"],
                "meeting_count": len(bucket["meeting_ids"]),
            }
            for bucket in entity_meetings.values()
        ),
        key=lambda item: (-item["meeting_count"], str(item["name"] or "")),
    )

    return {
        "event": dict(event),
        "meeting_count": len(meetings),
        "days": days,
        "undated_meetings": undated,
        "venues": venues,
        "linked_entities": entities,
        "inference_policy": INFERENCE_POLICY,
    }

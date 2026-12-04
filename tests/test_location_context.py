"""Phase 6 completion tests: P6-03 venues, P6-04 map view, P6-08 conference/offsite events."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import locations
from app.api.dependencies import get_current_account
from app.jobs.location_context_repository import LocationConflictError
from app.jobs.location_repository import LocationRepository
from app.main import app
from app.schemas.account import AuthenticatedAccount
from app.schemas.locations import (
    LocationEventCreate,
    LocationVenueCreate,
    SnapshotVenueUpdate,
)
from app.services.location_events import build_event_briefing
from app.services.location_map import (
    build_map_view,
    distance_meters,
    nice_scale_length,
    suggest_venues,
)

OWNER = str(uuid4())
OTHER = str(uuid4())


# --------------------------------------------------------------------------- fake PostgREST


class FakeSupabase:
    """Tiny in-memory PostgREST: eq./in. filters, insert, patch, delete and one RPC."""

    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {}
        self.rpc_rows: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []

    def add(self, table: str, **row: Any) -> dict[str, Any]:
        row.setdefault("id", str(uuid4()))
        row.setdefault("created_at", datetime.now(UTC).isoformat())
        self.tables.setdefault(table, []).append(row)
        return row

    def _match(self, row: dict[str, Any], params: httpx.QueryParams) -> bool:
        for key, value in params.multi_items():
            if key in {"select", "order", "limit", "on_conflict"}:
                continue
            if value.startswith("eq."):
                if str(row.get(key)) != value[3:]:
                    return False
            elif value.startswith("in."):
                allowed = value[4:-1].split(",")
                if str(row.get(key)) not in allowed:
                    return False
        return True

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.rsplit("/rest/v1/", 1)[-1]
        body = json.loads(request.content) if request.content else None
        if path == "rpc/search_meeting_locations":
            return httpx.Response(
                200, json=[r for r in self.rpc_rows if r["_owner"] == body["p_owner_id"]]
            )
        rows = self.tables.setdefault(path, [])
        if request.method == "GET":
            return httpx.Response(200, json=[r for r in rows if self._match(r, request.url.params)])
        if request.method == "POST":
            conflict = request.url.params.get("on_conflict")
            if conflict:
                keys = conflict.split(",")
                for existing in rows:
                    if all(existing.get(k) == body.get(k) for k in keys):
                        existing.update(body)
                        return httpx.Response(200, json=[existing])
            row = self.add(path, **body)
            return httpx.Response(201, json=[row])
        if request.method == "PATCH":
            hit = [r for r in rows if self._match(r, request.url.params)]
            for row in hit:
                row.update(body)
            return httpx.Response(200, json=hit)
        if request.method == "DELETE":
            hit = [r for r in rows if self._match(r, request.url.params)]
            self.tables[path] = [r for r in rows if r not in hit]
            return httpx.Response(200, json=hit)
        raise AssertionError(f"unexpected {request.method} {path}")

    def writes(self) -> list[tuple[str, str]]:
        return [
            (r.method, r.url.path.rsplit("/", 1)[-1])
            for r in self.requests
            if r.method in {"POST", "PATCH", "DELETE"}
        ]


@pytest.fixture
def db() -> FakeSupabase:
    return FakeSupabase()


@pytest.fixture
def repo(db: FakeSupabase) -> LocationRepository:
    client = httpx.Client(
        base_url="https://supabase.test/rest/v1", transport=httpx.MockTransport(db.handler)
    )
    return LocationRepository("https://supabase.test", "service-role-test", client=client)


def enable_location(db: FakeSupabase, owner: str = OWNER) -> None:
    db.add("meeting_location_preferences", owner_id=owner, enabled=True, allow_exact=True)


def make_meeting(db: FakeSupabase, owner: str = OWNER, **extra: Any) -> dict[str, Any]:
    return db.add(
        "meetings",
        owner_id=owner,
        title=extra.pop("title", "Meeting"),
        started_at=extra.pop("started_at", "2026-12-01T10:00:00+00:00"),
        ended_at=extra.pop("ended_at", None),
    )


def consent(db: FakeSupabase, meeting_id: str, owner: str = OWNER, enabled: bool = True) -> None:
    db.add(
        "meeting_location_consents",
        owner_id=owner,
        meeting_id=meeting_id,
        enabled=enabled,
        revoked_at=None if enabled else datetime.now(UTC).isoformat(),
    )


def make_snapshot(
    db: FakeSupabase, meeting_id: str, owner: str = OWNER, **extra: Any
) -> dict[str, Any]:
    return db.add(
        "meeting_location_snapshots",
        owner_id=owner,
        meeting_id=meeting_id,
        boundary=extra.pop("boundary", "start"),
        precision_level=extra.pop("precision_level", "approximate"),
        latitude=extra.pop("latitude", 18.52),
        longitude=extra.pop("longitude", 73.856),
        venue_label=extra.pop("venue_label", None),
        source=extra.pop("source", "device_location"),
        captured_at=extra.pop("captured_at", "2026-12-01T10:00:00+00:00"),
        **extra,
    )


# --------------------------------------------------------------------------- pure: map (P6-04)


def test_nice_scale_length_picks_one_two_five_steps() -> None:
    assert nice_scale_length(0.5) == 1
    assert nice_scale_length(180) == 100
    assert nice_scale_length(250) == 200
    assert nice_scale_length(900) == 500
    assert nice_scale_length(12_000) == 10_000


def test_venue_only_snapshots_give_labels_but_no_plot() -> None:
    view = build_map_view([{"boundary": "start", "venue_label": "HQ", "latitude": None}])
    assert view["status"] == "no_location"
    assert view["points"] == []
    assert view["labels"] == [{"boundary": "start", "venue_label": "HQ"}]
    assert view["basemap"] == "none"


def test_single_approximate_point_is_centred_with_uncertainty() -> None:
    view = build_map_view(
        [{"boundary": "start", "latitude": 18.52, "longitude": 73.856, "precision": "approximate"}]
    )
    point = view["points"][0]
    assert (point["x"], point["y"]) == (0.5, 0.5)
    assert view["extent_meters"] >= 500
    assert point["uncertainty_meters"] == 80.0
    assert 0 < point["uncertainty_fraction"] < 0.5


def test_exact_points_use_tighter_minimum_extent_and_no_uncertainty() -> None:
    view = build_map_view(
        [{"boundary": "start", "latitude": 18.52, "longitude": 73.856, "precision": "exact"}]
    )
    assert view["extent_meters"] == 250.0
    assert view["points"][0]["uncertainty_meters"] is None


def test_two_points_plot_north_up_with_straight_line_distance() -> None:
    start = {"boundary": "start", "latitude": 18.500, "longitude": 73.800, "precision": "exact"}
    end = {"boundary": "end", "latitude": 18.520, "longitude": 73.830, "precision": "exact"}
    view = build_map_view([end, start])  # order must not matter
    by_boundary = {p["boundary"]: p for p in view["points"]}
    assert by_boundary["end"]["y"] < by_boundary["start"]["y"]  # north is up
    assert by_boundary["end"]["x"] > by_boundary["start"]["x"]  # east is right
    assert all(0 <= p["x"] <= 1 and 0 <= p["y"] <= 1 for p in view["points"])
    expected = distance_meters(18.500, 73.800, 18.520, 73.830)
    assert view["straight_line_distance_meters"] == pytest.approx(expected, abs=0.1)
    assert 0 < view["scale_bar_fraction"] <= 0.4


def test_points_across_the_antimeridian_plot_close_together() -> None:
    view = build_map_view(
        [
            {"boundary": "start", "latitude": 0.0, "longitude": 179.999, "precision": "exact"},
            {"boundary": "end", "latitude": 0.0, "longitude": -179.999, "precision": "exact"},
        ]
    )
    xs = sorted(p["x"] for p in view["points"])
    assert xs[1] - xs[0] < 0.9  # not stretched across the whole globe
    assert view["straight_line_distance_meters"] < 1000


# --------------------------------------------------------------------------- pure: venues (P6-03)


def test_suggest_venues_returns_only_nearby_sorted_and_capped() -> None:
    near = {
        "id": "a",
        "name": "Near",
        "latitude": 18.520,
        "longitude": 73.856,
        "radius_meters": 250,
    }
    nearer = {"id": "b", "name": "Nearer", "latitude": 18.5201, "longitude": 73.856}
    far = {"id": "c", "name": "Far", "latitude": 19.0, "longitude": 74.0, "radius_meters": 250}
    result = suggest_venues(18.520, 73.856, [far, near, nearer])
    assert [v["name"] for v in result] == ["Near", "Nearer"]
    assert all(v["within_radius"] for v in result)
    many = [
        {"id": str(i), "name": f"V{i}", "latitude": 18.520, "longitude": 73.856} for i in range(9)
    ]
    assert len(suggest_venues(18.520, 73.856, many)) == 5


# --------------------------------------------------------------------------- pure: events (P6-08)


def _event(**over: Any) -> dict[str, Any]:
    base = {
        "id": "e1",
        "name": "PyCon",
        "kind": "conference",
        "starts_on": "2026-12-01",
        "ends_on": "2026-12-03",
        "timezone": "UTC",
        "venue_label": "Convention Centre",
    }
    return {**base, **over}


def test_event_briefing_lists_every_event_day_even_without_meetings() -> None:
    briefing = build_event_briefing(_event(), [], [])
    assert [d["date"] for d in briefing["days"]] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert briefing["meeting_count"] == 0
    assert briefing["venues"] == ["Convention Centre"]


def test_event_briefing_groups_by_event_timezone_not_utc() -> None:
    # 03:00 UTC on 2 Dec is still 1 Dec evening in Los Angeles.
    meetings = [{"id": "m1", "title": "Keynote", "started_at": "2026-12-02T03:00:00+00:00"}]
    briefing = build_event_briefing(_event(timezone="America/Los_Angeles"), meetings, [])
    day = next(d for d in briefing["days"] if d["meetings"])
    assert day["date"] == "2026-12-01"
    assert day["outside_event_window"] is False


def test_event_briefing_flags_outside_window_and_undated_meetings() -> None:
    meetings = [
        {"id": "m1", "title": "Pre-event", "started_at": "2026-11-29T09:00:00+00:00"},
        {"id": "m2", "title": "No time", "started_at": None},
    ]
    briefing = build_event_briefing(_event(), meetings, [])
    outside = next(d for d in briefing["days"] if d["date"] == "2026-11-29")
    assert outside["outside_event_window"] is True
    assert [m["meeting_id"] for m in briefing["undated_meetings"]] == ["m2"]


def test_event_briefing_dedupes_snapshots_and_counts_entities_across_meetings() -> None:
    meetings = [
        {"id": "m1", "title": "A", "started_at": "2026-12-01T09:00:00+00:00"},
        {"id": "m2", "title": "B", "started_at": "2026-12-02T09:00:00+00:00"},
    ]
    rows = [
        # One snapshot linked to two entities appears twice in raw RPC rows.
        {
            "id": "s1",
            "meeting_id": "m1",
            "boundary": "start",
            "venue_label": "Hall A",
            "precision_level": "approximate",
            "entity_id": "acct",
            "entity_name": "Acme",
            "association_type": "account",
        },
        {
            "id": "s1",
            "meeting_id": "m1",
            "boundary": "start",
            "venue_label": "Hall A",
            "precision_level": "approximate",
            "entity_id": "proj",
            "entity_name": "Apollo",
            "association_type": "project",
        },
        {
            "id": "s2",
            "meeting_id": "m2",
            "boundary": "start",
            "venue_label": "Hall B",
            "precision_level": "approximate",
            "entity_id": "acct",
            "entity_name": "Acme",
            "association_type": "account",
        },
        # A snapshot from a meeting that is not in the event must be ignored.
        {
            "id": "s3",
            "meeting_id": "zzz",
            "boundary": "start",
            "venue_label": "Secret",
            "precision_level": "approximate",
            "entity_id": None,
        },
    ]
    briefing = build_event_briefing(_event(venue_label=None), meetings, rows)
    day1 = briefing["days"][0]
    assert len(day1["meetings"][0]["snapshots"]) == 1
    assert briefing["venues"] == ["Hall A", "Hall B"]
    assert "Secret" not in json.dumps(briefing)
    acme = next(e for e in briefing["linked_entities"] if e["name"] == "Acme")
    assert acme["meeting_count"] == 2
    assert briefing["linked_entities"][0]["name"] == "Acme"  # most meetings first


# --------------------------------------------------------------------------- schemas


def test_event_schema_rejects_bad_windows_zones_and_blank_names() -> None:
    ok = {"name": "Offsite", "kind": "offsite", "starts_on": "2026-12-01", "ends_on": "2026-12-02"}
    assert LocationEventCreate(**ok).timezone == "UTC"
    with pytest.raises(ValidationError):
        LocationEventCreate(**{**ok, "ends_on": "2026-11-30"})
    with pytest.raises(ValidationError):
        LocationEventCreate(**{**ok, "ends_on": "2027-02-01"})
    with pytest.raises(ValidationError):
        LocationEventCreate(**{**ok, "timezone": "Mars/Olympus"})
    with pytest.raises(ValidationError):
        LocationEventCreate(**{**ok, "name": "   "})
    with pytest.raises(ValidationError):
        LocationEventCreate(**{**ok, "kind": "party"})


def test_venue_schemas_validate_inputs() -> None:
    with pytest.raises(ValidationError):
        LocationVenueCreate(snapshot_id=uuid4(), name="  ")
    with pytest.raises(ValidationError):
        LocationVenueCreate(snapshot_id=uuid4(), name="HQ", radius_meters=10)
    with pytest.raises(ValidationError):
        SnapshotVenueUpdate(venue_id=uuid4(), venue_label="also text")
    assert SnapshotVenueUpdate().venue_id is None  # clearing is allowed


# --------------------------------------------------------------------------- repo: venues


def test_create_venue_requires_global_opt_in_and_writes_nothing(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    meeting = make_meeting(db)
    snapshot = make_snapshot(db, meeting["id"])
    with pytest.raises(PermissionError):
        repo.create_venue(OWNER, snapshot["id"], "HQ")
    assert db.writes() == []


def test_create_venue_requires_active_meeting_consent(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"], enabled=False)
    snapshot = make_snapshot(db, meeting["id"])
    with pytest.raises(PermissionError):
        repo.create_venue(OWNER, snapshot["id"], "HQ")
    assert db.writes() == []


def test_create_venue_rounds_exact_coordinates_to_approximate(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    snapshot = make_snapshot(
        db, meeting["id"], precision_level="exact", latitude=18.5204321, longitude=73.8567891
    )
    venue = repo.create_venue(OWNER, snapshot["id"], "  Pune HQ  ", 300)
    assert venue["name"] == "Pune HQ"
    assert (venue["latitude"], venue["longitude"]) == (18.52, 73.857)
    assert venue["radius_meters"] == 300
    assert venue["owner_id"] == OWNER


def test_create_venue_rejects_duplicates_other_users_snapshots_and_coordinate_less(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    snapshot = make_snapshot(db, meeting["id"])
    repo.create_venue(OWNER, snapshot["id"], "HQ")
    with pytest.raises(LocationConflictError):
        repo.create_venue(OWNER, snapshot["id"], "hq")  # case-insensitive duplicate

    other_meeting = make_meeting(db, owner=OTHER)
    other_snapshot = make_snapshot(db, other_meeting["id"], owner=OTHER)
    with pytest.raises(LookupError):
        repo.create_venue(OWNER, other_snapshot["id"], "Stolen")

    label_only = make_snapshot(
        db, meeting["id"], boundary="end", latitude=None, longitude=None, venue_label="Room 4"
    )
    with pytest.raises(ValueError):
        repo.create_venue(OWNER, label_only["id"], "No coordinates")


def test_venue_library_is_owner_scoped(db: FakeSupabase, repo: LocationRepository) -> None:
    db.add("meeting_location_venues", owner_id=OTHER, name="Theirs", latitude=1.0, longitude=1.0)
    mine = db.add(
        "meeting_location_venues", owner_id=OWNER, name="Mine", latitude=1.0, longitude=1.0
    )
    assert [v["name"] for v in repo.list_venues(OWNER)] == ["Mine"]
    assert repo.delete_venue(OWNER, mine["id"]) is True
    assert repo.delete_venue(OWNER, mine["id"]) is False
    other_id = db.tables["meeting_location_venues"][0]["id"]
    assert repo.delete_venue(OWNER, other_id) is False  # cannot delete another user's venue
    assert len(db.tables["meeting_location_venues"]) == 1


def test_suggestions_use_only_own_venues_and_never_apply(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    snapshot = make_snapshot(db, meeting["id"], latitude=18.52, longitude=73.856)
    db.add(
        "meeting_location_venues",
        owner_id=OWNER,
        name="Mine",
        latitude=18.52,
        longitude=73.856,
        radius_meters=250,
    )
    db.add(
        "meeting_location_venues",
        owner_id=OTHER,
        name="Theirs",
        latitude=18.52,
        longitude=73.856,
        radius_meters=250,
    )
    suggestions = repo.suggest_snapshot_venues(OWNER, snapshot["id"])
    assert [s["name"] for s in suggestions] == ["Mine"]
    assert db.writes() == []  # suggesting is read-only
    assert snapshot["venue_label"] is None


def test_suggestions_hidden_when_consent_revoked(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"], enabled=False)
    snapshot = make_snapshot(db, meeting["id"])
    with pytest.raises(PermissionError):
        repo.suggest_snapshot_venues(OWNER, snapshot["id"])


def test_apply_venue_from_library_sets_label_owner_scoped(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    snapshot = make_snapshot(db, meeting["id"])
    mine = db.add(
        "meeting_location_venues", owner_id=OWNER, name="Pune HQ", latitude=1.0, longitude=1.0
    )
    theirs = db.add(
        "meeting_location_venues", owner_id=OTHER, name="Theirs", latitude=1.0, longitude=1.0
    )
    updated = repo.set_snapshot_venue(OWNER, snapshot["id"], mine["id"], None)
    assert updated["venue_label"] == "Pune HQ"
    with pytest.raises(LookupError):
        repo.set_snapshot_venue(OWNER, snapshot["id"], theirs["id"], None)


def test_apply_free_text_clear_and_guard_for_coordinate_less_snapshots(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    with_coords = make_snapshot(db, meeting["id"], venue_label="Old")
    assert (
        repo.set_snapshot_venue(OWNER, with_coords["id"], None, " Cafe ")["venue_label"] == "Cafe"
    )
    assert repo.set_snapshot_venue(OWNER, with_coords["id"], None, None)["venue_label"] is None
    label_only = make_snapshot(
        db, meeting["id"], boundary="end", latitude=None, longitude=None, venue_label="Room 4"
    )
    with pytest.raises(ValueError):
        repo.set_snapshot_venue(OWNER, label_only["id"], None, None)


def test_apply_venue_blocked_after_consent_revoked(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"], enabled=False)
    snapshot = make_snapshot(db, meeting["id"])
    with pytest.raises(PermissionError):
        repo.set_snapshot_venue(OWNER, snapshot["id"], None, "Anything")


# --------------------------------------------------------------------------- repo: map


def test_meeting_map_for_other_users_meeting_is_not_found(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    other = make_meeting(db, owner=OTHER)
    with pytest.raises(LookupError):
        repo.meeting_map(OWNER, other["id"])


def test_meeting_map_without_consent_returns_no_coordinates_and_reads_no_snapshots(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"], enabled=False)
    make_snapshot(db, meeting["id"])
    view = repo.meeting_map(OWNER, meeting["id"])
    assert view["status"] == "consent_required"
    assert view["points"] == []
    assert not any(r.url.path.endswith("meeting_location_snapshots") for r in db.requests), (
        "snapshots must not even be read without consent"
    )


def test_meeting_map_with_consent_plots_start_and_end(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    meeting = make_meeting(db)
    consent(db, meeting["id"])
    make_snapshot(db, meeting["id"], boundary="start", latitude=18.500, longitude=73.800)
    make_snapshot(
        db,
        meeting["id"],
        boundary="end",
        latitude=18.520,
        longitude=73.830,
        captured_at="2026-12-01T11:00:00+00:00",
    )
    view = repo.meeting_map(OWNER, meeting["id"])
    assert view["status"] == "ok"
    assert view["meeting_id"] == meeting["id"]
    assert len(view["points"]) == 2
    assert view["straight_line_distance_meters"] > 3000
    assert view["basemap"] == "none"
    assert "sends these coordinates" in view["handoff_disclosure"]


# --------------------------------------------------------------------------- repo: events


def event_payload(**over: Any) -> dict[str, Any]:
    return {
        "name": "PyCon",
        "kind": "conference",
        "starts_on": "2026-12-01",
        "ends_on": "2026-12-03",
        "timezone": "UTC",
        "venue_label": None,
        **over,
    }


def test_create_event_requires_location_opt_in(db: FakeSupabase, repo: LocationRepository) -> None:
    with pytest.raises(PermissionError):
        repo.create_event(OWNER, event_payload())
    assert db.writes() == []


def test_create_update_and_validate_event_window(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    event = repo.create_event(OWNER, event_payload())
    assert event["owner_id"] == OWNER and event["meeting_count"] == 0
    updated = repo.update_event(OWNER, event["id"], {"name": "PyCon 2026"})
    assert updated["name"] == "PyCon 2026"
    with pytest.raises(ValueError):
        repo.update_event(OWNER, event["id"], {"ends_on": "2026-11-01"})  # before start
    with pytest.raises(ValueError):
        repo.update_event(OWNER, event["id"], {"ends_on": "2027-06-01"})  # too long
    with pytest.raises(LookupError):
        repo.update_event(OTHER, event["id"], {"name": "Hijack"})


def test_attach_requires_owned_event_and_meeting_and_moves_between_events(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    first = repo.create_event(OWNER, event_payload(name="One"))
    second = repo.create_event(OWNER, event_payload(name="Two"))
    mine = make_meeting(db)
    theirs = make_meeting(db, owner=OTHER)

    with pytest.raises(LookupError):
        repo.attach_meeting_to_event(OWNER, first["id"], theirs["id"])
    with pytest.raises(LookupError):
        repo.attach_meeting_to_event(OTHER, first["id"], theirs["id"])  # not their event
    assert db.tables.get("meeting_location_event_meetings", []) == []

    repo.attach_meeting_to_event(OWNER, first["id"], mine["id"])
    repo.attach_meeting_to_event(OWNER, second["id"], mine["id"])  # moves, never duplicates
    links = db.tables["meeting_location_event_meetings"]
    assert len(links) == 1 and links[0]["event_id"] == second["id"]
    counts = {e["name"]: e["meeting_count"] for e in repo.list_events(OWNER)}
    assert counts == {"One": 0, "Two": 1}
    assert repo.detach_meeting_from_event(OWNER, second["id"], mine["id"]) is True
    assert repo.detach_meeting_from_event(OWNER, second["id"], mine["id"]) is False


def test_delete_event_removes_only_the_event(db: FakeSupabase, repo: LocationRepository) -> None:
    enable_location(db)
    event = repo.create_event(OWNER, event_payload())
    meeting = make_meeting(db)
    repo.attach_meeting_to_event(OWNER, event["id"], meeting["id"])
    assert repo.delete_event(OWNER, event["id"]) is True
    assert ("DELETE", "meetings") not in db.writes()
    assert db.tables["meetings"] == [meeting]


def test_event_briefing_is_owner_scoped_and_consent_filtered(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    event = repo.create_event(OWNER, event_payload(venue_label="Convention Centre"))
    meeting = make_meeting(db, title="Keynote", started_at="2026-12-02T09:00:00+00:00")
    repo.attach_meeting_to_event(OWNER, event["id"], meeting["id"])
    db.rpc_rows = [
        {
            "_owner": OWNER,
            "id": "s1",
            "meeting_id": meeting["id"],
            "boundary": "start",
            "precision_level": "approximate",
            "venue_label": "Hall A",
            "entity_id": None,
        },
        {
            "_owner": OTHER,
            "id": "s9",
            "meeting_id": meeting["id"],
            "boundary": "start",
            "precision_level": "approximate",
            "venue_label": "LEAK",
            "entity_id": None,
        },
    ]
    briefing = repo.event_briefing(OWNER, event["id"])
    assert briefing["meeting_count"] == 1
    assert briefing["venues"] == ["Convention Centre", "Hall A"]
    assert "LEAK" not in json.dumps(briefing)
    rpc = next(r for r in db.requests if r.url.path.endswith("search_meeting_locations"))
    assert json.loads(rpc.content)["p_owner_id"] == OWNER
    with pytest.raises(LookupError):
        repo.event_briefing(OTHER, event["id"])


def test_travel_timeline_can_be_limited_to_one_event(
    db: FakeSupabase, repo: LocationRepository
) -> None:
    enable_location(db)
    event = repo.create_event(OWNER, event_payload())
    in_event = make_meeting(db)
    outside = make_meeting(db)
    repo.attach_meeting_to_event(OWNER, event["id"], in_event["id"])
    db.rpc_rows = [
        {
            "_owner": OWNER,
            "id": "a",
            "meeting_id": in_event["id"],
            "boundary": "start",
            "precision_level": "approximate",
            "latitude": 1.0,
            "longitude": 1.0,
            "captured_at": "2026-12-01T10:00:00+00:00",
        },
        {
            "_owner": OWNER,
            "id": "b",
            "meeting_id": outside["id"],
            "boundary": "start",
            "precision_level": "approximate",
            "latitude": 2.0,
            "longitude": 2.0,
            "captured_at": "2026-12-01T12:00:00+00:00",
        },
    ]
    assert [r["id"] for r in repo.travel_timeline(OWNER, event_id=event["id"])] == ["a"]
    assert len(repo.travel_timeline(OWNER)) == 2
    with pytest.raises(LookupError):
        repo.travel_timeline(OTHER, event_id=event["id"])


def test_export_and_delete_all_cover_new_data(db: FakeSupabase, repo: LocationRepository) -> None:
    enable_location(db)
    event = repo.create_event(OWNER, event_payload())
    meeting = make_meeting(db)
    repo.attach_meeting_to_event(OWNER, event["id"], meeting["id"])
    db.add("meeting_location_venues", owner_id=OWNER, name="HQ", latitude=1.0, longitude=1.0)
    db.add("meeting_location_venues", owner_id=OTHER, name="Theirs", latitude=1.0, longitude=1.0)

    exported = repo.export(OWNER)
    assert [v["name"] for v in exported["venues"]] == ["HQ"]
    assert [e["name"] for e in exported["events"]] == ["PyCon"]
    assert len(exported["event_meetings"]) == 1

    counts = repo.delete_all_location_data(OWNER)
    assert counts["venues"] == 1 and counts["location_events"] == 1
    assert counts["event_meetings"] == 1
    assert [v["name"] for v in db.tables["meeting_location_venues"]] == ["Theirs"]
    assert db.tables["meetings"] == [meeting]  # meetings are never deleted


# --------------------------------------------------------------------------- HTTP layer


class StubRepo:
    """Records calls and raises what the real repository would, to test status mapping."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.raise_next: Exception | None = None

    def _maybe_raise(self) -> None:
        if self.raise_next:
            error, self.raise_next = self.raise_next, None
            raise error

    def list_venues(self, owner_id: str) -> list[dict]:
        self.calls.append(("list_venues", (owner_id,)))
        self._maybe_raise()
        return []

    def create_venue(self, owner_id: str, snapshot_id: str, name: str, radius: int) -> dict:
        self.calls.append(("create_venue", (owner_id, snapshot_id, name, radius)))
        self._maybe_raise()
        return {
            "id": str(uuid4()),
            "owner_id": owner_id,
            "name": name,
            "latitude": 18.52,
            "longitude": 73.856,
            "radius_meters": radius,
            "created_at": datetime.now(UTC).isoformat(),
        }

    def meeting_map(self, owner_id: str, meeting_id: str) -> dict:
        self.calls.append(("meeting_map", (owner_id, meeting_id)))
        self._maybe_raise()
        return build_map_view([]) | {"meeting_id": meeting_id}

    def event_briefing(self, owner_id: str, event_id: str) -> dict:
        self.calls.append(("event_briefing", (owner_id, event_id)))
        self._maybe_raise()
        return {"ok": True}

    def delete_venue(self, owner_id: str, venue_id: str) -> bool:
        self.calls.append(("delete_venue", (owner_id, venue_id)))
        return False


@pytest.fixture
def api() -> Any:
    stub = StubRepo()
    app.dependency_overrides[get_current_account] = lambda: AuthenticatedAccount(
        user_id=OWNER, role="authenticated"
    )
    app.dependency_overrides[locations.get_location_repository] = lambda: stub
    yield TestClient(app), stub
    app.dependency_overrides.clear()


def test_new_routes_require_authentication() -> None:
    client = TestClient(app)
    for method, path in [
        ("get", "/api/v1/locations/venues"),
        ("post", "/api/v1/locations/venues"),
        ("get", f"/api/v1/locations/meetings/{uuid4()}/map"),
        ("get", "/api/v1/locations/events"),
        ("get", f"/api/v1/locations/events/{uuid4()}/briefing"),
    ]:
        assert getattr(client, method)(path).status_code == 401, path


def test_create_venue_route_uses_authenticated_owner_and_rejects_client_supplied_owner(
    api: Any,
) -> None:
    client, stub = api
    snapshot_id = str(uuid4())
    ok = client.post("/api/v1/locations/venues", json={"snapshot_id": snapshot_id, "name": "HQ"})
    assert ok.status_code == 201
    assert stub.calls[-1][1][0] == OWNER
    spoofed = client.post(
        "/api/v1/locations/venues",
        json={"snapshot_id": snapshot_id, "name": "HQ", "owner_id": OTHER},
    )
    assert spoofed.status_code == 422  # unknown fields are refused, so owner cannot be spoofed


def test_route_maps_consent_conflict_and_not_found_statuses(api: Any) -> None:
    client, stub = api
    body = {"snapshot_id": str(uuid4()), "name": "HQ"}
    stub.raise_next = PermissionError("Turn on location tagging before using this feature.")
    assert client.post("/api/v1/locations/venues", json=body).status_code == 409
    stub.raise_next = LocationConflictError("A venue with that name already exists.")
    conflict = client.post("/api/v1/locations/venues", json=body)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "LOCATION_CONFLICT"
    stub.raise_next = LookupError("Snapshot not found.")
    assert client.post("/api/v1/locations/venues", json=body).status_code == 404
    assert client.delete(f"/api/v1/locations/venues/{uuid4()}").status_code == 404


def test_unexpected_errors_do_not_leak_internal_details(api: Any) -> None:
    client, stub = api
    stub.raise_next = httpx.HTTPStatusError(
        "Server error '500' for url 'https://secret-project.supabase.co/rest/v1/x?owner_id=eq.1'",
        request=httpx.Request("GET", "https://secret-project.supabase.co/rest/v1/x"),
        response=httpx.Response(500),
    )
    response = client.get("/api/v1/locations/venues")
    assert response.status_code == 400
    assert "supabase" not in response.text.lower()
    assert response.json()["detail"]["code"] == "LOCATION_OPERATION_FAILED"


def test_map_route_returns_the_contract_shape(api: Any) -> None:
    client, _ = api
    meeting_id = str(uuid4())
    response = client.get(f"/api/v1/locations/meetings/{meeting_id}/map")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_location" and body["basemap"] == "none"
    assert body["meeting_id"] == meeting_id
    assert "sends these coordinates" in body["handoff_disclosure"]


def test_event_briefing_groups_meetings_across_spring_forward_dst_transition() -> None:
    meetings = [
        {"id": "before", "title": "Late evening", "started_at": "2026-03-08T04:30:00+00:00"},
        {"id": "after", "title": "Early morning", "started_at": "2026-03-08T07:30:00+00:00"},
    ]
    briefing = build_event_briefing(
        _event(
            starts_on="2026-03-07",
            ends_on="2026-03-09",
            timezone="America/New_York",
        ),
        meetings,
        [],
    )
    by_date = {day["date"]: day for day in briefing["days"]}
    assert [item["meeting_id"] for item in by_date["2026-03-07"]["meetings"]] == ["before"]
    assert [item["meeting_id"] for item in by_date["2026-03-08"]["meetings"]] == ["after"]


def test_event_briefing_keeps_both_fall_back_repeated_hour_meetings() -> None:
    # Both instants are 01:30 in New York, once before and once after the DST offset change.
    meetings = [
        {"id": "first", "title": "First 01:30", "started_at": "2026-11-01T05:30:00+00:00"},
        {"id": "second", "title": "Second 01:30", "started_at": "2026-11-01T06:30:00+00:00"},
    ]
    briefing = build_event_briefing(
        _event(
            starts_on="2026-11-01",
            ends_on="2026-11-02",
            timezone="America/New_York",
        ),
        meetings,
        [],
    )
    day = next(item for item in briefing["days"] if item["date"] == "2026-11-01")
    assert [item["meeting_id"] for item in day["meetings"]] == ["first", "second"]


def test_event_briefing_interprets_naive_meeting_timestamps_as_utc() -> None:
    meetings = [{"id": "m1", "title": "Naive timestamp", "started_at": "2026-12-02T03:00:00"}]
    briefing = build_event_briefing(
        _event(timezone="America/Los_Angeles"),
        meetings,
        [],
    )
    day = next(item for item in briefing["days"] if item["meetings"])
    assert day["date"] == "2026-12-01"
    assert day["meetings"][0]["meeting_id"] == "m1"

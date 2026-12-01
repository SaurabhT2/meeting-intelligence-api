"""Tile-free map view model and venue matching for Phase 6 (P6-03, P6-04).

Nothing here talks to a map provider. The API returns normalised plot positions so every client
(Android, Web, iOS) draws the same picture locally, and coordinates are never sent to a third-party
tile or geocoding service as part of viewing a meeting.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

EARTH_RADIUS_METERS = 6_371_000.0
# Coordinates are rounded to 3 decimals before storage (about 110 m). The worst-case error is the
# half-diagonal of that grid cell, which stays below 80 m at every latitude.
APPROXIMATE_UNCERTAINTY_METERS = 80.0
MIN_EXTENT_EXACT_METERS = 250.0
MIN_EXTENT_APPROXIMATE_METERS = 500.0
EXTENT_PADDING = 1.3
SCALE_BAR_MAX_FRACTION = 0.4
MAX_SUGGESTIONS = 5

HANDOFF_DISCLOSURE = (
    "Opening a map app or website sends these coordinates to that service. "
    "Nothing is sent unless you choose to open it."
)

_NICE_STEPS = (1, 2, 5)


def distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (haversine) distance in metres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_METERS * math.asin(min(1.0, math.sqrt(a)))


def nice_scale_length(max_meters: float) -> float:
    """Largest 1/2/5 x 10^n length that does not exceed ``max_meters``."""
    if max_meters <= 1:
        return 1.0
    exponent = math.floor(math.log10(max_meters))
    best = 1.0
    for power in (exponent - 1, exponent):
        for step in _NICE_STEPS:
            candidate = step * 10.0**power
            if candidate <= max_meters and candidate > best:
                best = candidate
    return best


def _normalise_lon_delta(delta: float) -> float:
    """Wrap a longitude difference into [-180, 180] (antimeridian-safe plotting)."""
    return (delta + 180.0) % 360.0 - 180.0


def build_map_view(snapshots: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build the plot model for one meeting from its (already consent-filtered) snapshots.

    Returns positions in a unit square, north up, with a scale bar and uncertainty radii.
    Venue-only snapshots (no coordinates) are listed as labels so clients can still show them.
    """
    ordered = sorted(snapshots, key=lambda row: 0 if row.get("boundary") == "start" else 1)
    located = [
        row
        for row in ordered
        if row.get("latitude") is not None and row.get("longitude") is not None
    ]
    labels = [
        {"boundary": row.get("boundary"), "venue_label": row.get("venue_label")}
        for row in ordered
        if row.get("venue_label")
    ]
    view: dict[str, Any] = {
        "basemap": "none",
        "handoff_disclosure": HANDOFF_DISCLOSURE,
        "points": [],
        "labels": labels,
        "extent_meters": None,
        "scale_bar_meters": None,
        "scale_bar_fraction": None,
        "straight_line_distance_meters": None,
    }
    if not located:
        view["status"] = "no_location"
        return view

    anchor_lon = float(located[0]["longitude"])
    mean_lat = sum(float(row["latitude"]) for row in located) / len(located)
    mean_lon_offset = sum(
        _normalise_lon_delta(float(row["longitude"]) - anchor_lon) for row in located
    ) / len(located)
    centre_lat = mean_lat
    centre_lon = anchor_lon + mean_lon_offset
    cos_lat = math.cos(math.radians(centre_lat))

    metres: list[tuple[float, float]] = []
    for row in located:
        dx = (
            math.radians(_normalise_lon_delta(float(row["longitude"]) - centre_lon))
            * cos_lat
            * EARTH_RADIUS_METERS
        )
        dy = math.radians(float(row["latitude"]) - centre_lat) * EARTH_RADIUS_METERS
        metres.append((dx, dy))

    any_approximate = any(row.get("precision") != "exact" for row in located)
    min_extent = MIN_EXTENT_APPROXIMATE_METERS if any_approximate else MIN_EXTENT_EXACT_METERS
    spread = max(max(abs(dx), abs(dy)) for dx, dy in metres) * 2 * EXTENT_PADDING
    extent = max(spread, min_extent)

    scale_bar = nice_scale_length(extent * SCALE_BAR_MAX_FRACTION)
    points = []
    for row, (dx, dy) in zip(located, metres, strict=True):
        approximate = row.get("precision") != "exact"
        points.append(
            {
                "boundary": row.get("boundary"),
                "latitude": float(row["latitude"]),
                "longitude": float(row["longitude"]),
                "precision": row.get("precision"),
                "venue_label": row.get("venue_label"),
                "captured_at": row.get("captured_at"),
                "x": round(0.5 + dx / extent, 4),
                "y": round(0.5 - dy / extent, 4),
                "uncertainty_meters": APPROXIMATE_UNCERTAINTY_METERS if approximate else None,
                "uncertainty_fraction": round(APPROXIMATE_UNCERTAINTY_METERS / extent, 4)
                if approximate
                else None,
            }
        )

    start = next((p for p in points if p["boundary"] == "start"), None)
    end = next((p for p in points if p["boundary"] == "end"), None)
    if start and end:
        view["straight_line_distance_meters"] = round(
            distance_meters(
                start["latitude"], start["longitude"], end["latitude"], end["longitude"]
            ),
            1,
        )

    view.update(
        {
            "status": "ok",
            "points": points,
            "extent_meters": round(extent, 1),
            "scale_bar_meters": scale_bar,
            "scale_bar_fraction": round(scale_bar / extent, 4),
        }
    )
    return view


def suggest_venues(
    latitude: float, longitude: float, venues: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Rank the user's own saved venues by distance to a snapshot.

    Suggestions only: the caller must never apply one without an explicit user action, and venues
    are the user's own entries, so no place is inferred from outside data.
    """
    ranked = []
    for venue in venues:
        distance = distance_meters(
            latitude, longitude, float(venue["latitude"]), float(venue["longitude"])
        )
        radius = float(venue.get("radius_meters") or 250)
        ranked.append(
            {
                "venue_id": venue["id"],
                "name": venue["name"],
                "distance_meters": round(distance, 1),
                "within_radius": distance <= radius,
            }
        )
    ranked.sort(key=lambda item: item["distance_meters"])
    nearby = [item for item in ranked if item["within_radius"]]
    return nearby[:MAX_SUGGESTIONS]

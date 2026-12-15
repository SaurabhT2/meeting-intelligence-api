from datetime import datetime

from app.api.assistant_jobs import _meeting_ids_for_intent_scope


class FakeLibrary:
    def __init__(self, ids):
        self.ids = ids
        self.calls = []

    def get_meetings_between(self, owner_id, start, end, limit):
        self.calls.append((owner_id, start, end, limit))
        return {"meetings": [{"id": value} for value in self.ids]}


def test_date_range_scope_limits_full_library_retrieval_to_period_meetings():
    library = FakeLibrary(["in-range-1", "in-range-2", "outside-range"])
    result = _meeting_ids_for_intent_scope(
        "owner-1",
        {
            "scope": {
                "kind": "date_range",
                "start_date": "2026-12-01",
                "end_date": "2026-12-07",
            }
        },
        True,
        [],
        library,
        "Asia/Kolkata",
    )

    assert result == ["in-range-1", "in-range-2", "outside-range"]
    owner, start, end, limit = library.calls[0]
    assert owner == "owner-1"
    assert start.isoformat() == "2026-12-01T00:00:00+05:30"
    assert end.isoformat() == "2026-12-08T00:00:00+05:30"
    assert limit == 1000


def test_date_range_scope_intersects_selected_meetings_outer_boundary():
    library = FakeLibrary(["selected-1", "not-selected", "selected-2"])
    result = _meeting_ids_for_intent_scope(
        "owner-1",
        {
            "scope": {
                "kind": "date_range",
                "start_date": "2026-12-01",
                "end_date": "2026-12-07",
            }
        },
        False,
        ["selected-2", "selected-1", "selected-2"],
        library,
        "Asia/Kolkata",
    )

    assert result == ["selected-1", "selected-2"]


def test_selected_meeting_scope_never_expands_to_full_library():
    library = FakeLibrary(["unrelated"])
    result = _meeting_ids_for_intent_scope(
        "owner-1",
        {"scope": {"kind": "selected_meetings"}},
        True,
        ["selected-1"],
        library,
        "Asia/Kolkata",
    )

    assert result == ["selected-1"]
    assert library.calls == []


def test_all_time_full_library_scope_keeps_unbounded_library_retrieval():
    result = _meeting_ids_for_intent_scope(
        "owner-1",
        {"scope": {"kind": "all_time"}},
        True,
        [],
        None,
        "Asia/Kolkata",
    )
    assert result is None


def test_unspecified_selected_scope_keeps_only_selected_meetings():
    result = _meeting_ids_for_intent_scope(
        "owner-1",
        {"scope": {"kind": "unspecified"}},
        False,
        ["meeting-1", "meeting-2"],
        None,
        "Asia/Kolkata",
    )
    assert result == ["meeting-1", "meeting-2"]

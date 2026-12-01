from datetime import UTC, datetime, timedelta

import pytest

from app.services.executive_insights import (
    PRIORITY_TRANSITIONS,
    build_decision_dashboard,
    build_escalation_suggestions,
    build_promise_delivery,
    detect_cross_meeting_risks,
    detect_decision_conflict,
    find_decision_conflicts,
    is_valid_priority_transition,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def day(days_from_now: int) -> str:
    return (NOW + timedelta(days=days_from_now)).date().isoformat()


def commitment(cid: str, **overrides):
    base = {
        "id": cid,
        "meeting_id": f"meeting-{cid}",
        "text": f"Deliver report {cid}",
        "assignee": "Asha",
        "due_date": None,
        "status": "open",
        "review_state": "confirmed",
        "carried_from": None,
        "carried_to": None,
        "completed_at": None,
        "created_at": iso(30),
        "updated_at": iso(1),
    }
    return {**base, **overrides}


def decision(did: str, text: str, status: str = "proposed", **overrides):
    base = {
        "id": did,
        "title": text,
        "decision_text": text,
        "status": status,
        "entity_id": None,
        "source_meeting_id": f"meeting-{did}",
        "created_at": iso(2),
        "updated_at": iso(2),
    }
    return {**base, **overrides}


# ----------------------------------------------------------------- P4-11 conflict detection


def test_detects_antonym_conflict_on_same_subject() -> None:
    result = detect_decision_conflict(
        "Approve the Pune office expansion for next quarter",
        "Reject the Pune office expansion for next quarter",
    )
    assert result is not None
    assert result["conflict_type"] == "antonym"
    assert result["similarity"] >= 0.5
    assert result["reasons"]


def test_detects_negation_conflict() -> None:
    result = detect_decision_conflict(
        "We will migrate the billing service to the new platform this year",
        "We will not migrate the billing service to the new platform this year",
    )
    assert result is not None
    assert result["conflict_type"] == "opposite_action"


def test_detects_contracted_negation() -> None:
    result = detect_decision_conflict(
        "We will migrate the billing service to the new platform",
        "We won't migrate the billing service to the new platform",
    )
    assert result is not None
    assert result["conflict_type"] == "opposite_action"


def test_detects_value_mismatch_for_same_subject() -> None:
    result = detect_decision_conflict(
        "Set the marketing campaign budget to 50000 for the quarter",
        "Set the marketing campaign budget to 80000 for the quarter",
    )
    assert result is not None
    assert result["conflict_type"] == "value_mismatch"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # Different subjects must never conflict, even with opposing verbs.
        ("Approve the hiring plan", "Reject the vendor invoice"),
        # Same subject, compatible statements.
        (
            "Launch the pricing page redesign in December",
            "Launch the pricing page redesign in December with new copy",
        ),
        # Same figures.
        (
            "Set the marketing campaign budget to 50000 for the quarter",
            "Keep the marketing campaign budget at 50000 for the quarter",
        ),
        # Both negated is agreement, not conflict.
        (
            "We will not extend the vendor contract this year",
            "We will not extend the vendor contract this year either",
        ),
        ("", "Approve the launch"),
    ],
)
def test_conservative_detector_does_not_flag_compatible_or_unrelated(first, second) -> None:
    assert detect_decision_conflict(first, second) is None


def test_find_conflicts_orders_pair_ids_and_skips_inactive_and_self() -> None:
    new = [decision("b-new", "Approve the Pune office expansion for next quarter")]
    existing = [
        decision("a-old", "Reject the Pune office expansion for next quarter", "accepted"),
        decision("c-old", "Reject the Pune office expansion for next quarter", "superseded"),
        decision("d-old", "Reject the Pune office expansion for next quarter", "rejected"),
        new[0],
    ]
    found = find_decision_conflicts(new, existing)
    assert len(found) == 1
    assert (found[0]["decision_a_id"], found[0]["decision_b_id"]) == ("a-old", "b-new")
    assert found[0]["decision_a_id"] < found[0]["decision_b_id"]


def test_find_conflicts_dedupes_symmetric_pairs() -> None:
    both = [
        decision("a", "Approve the Pune office expansion for next quarter"),
        decision("b", "Reject the Pune office expansion for next quarter"),
    ]
    assert len(find_decision_conflicts(both, both)) == 1


# ----------------------------------------------------------------- P4-16 dashboard


def test_dashboard_ranks_conflicts_first_then_oldest_and_flags_stale() -> None:
    decisions = [
        decision("fresh", "Fresh decision", created_at=iso(1)),
        decision("old", "Old decision", created_at=iso(40)),
        decision("conflicted", "Conflicted decision", created_at=iso(3), entity_id="e1"),
        decision("done", "Accepted recently", "accepted", updated_at=iso(5)),
        decision("done-old", "Accepted long ago", "accepted", updated_at=iso(90)),
    ]
    conflicts = [{"id": "c1", "decision_a_id": "conflicted", "decision_b_id": "x"}]
    dashboard = build_decision_dashboard(decisions, conflicts, NOW)
    order = [item["decision"]["id"] for item in dashboard["pending_decisions"]]
    assert order == ["conflicted", "old", "fresh"]
    summary = dashboard["summary"]
    assert summary["pending"] == 3
    assert summary["stale"] == 1
    assert summary["with_open_conflicts"] == 1
    assert summary["oldest_age_days"] == 40
    assert summary["by_age_bucket"] == {"0-7": 2, "8-14": 0, "15-30": 0, "31+": 1}
    assert summary["by_entity"] == {"e1": 1, "unlinked": 2}
    assert summary["decided_last_30_days"]["accepted"] == 1
    first = dashboard["pending_decisions"][0]
    assert first["needs_attention"] is True
    assert first["open_conflict_ids"] == ["c1"]


def test_dashboard_is_empty_safe() -> None:
    dashboard = build_decision_dashboard([], [], NOW)
    assert dashboard["summary"]["pending"] == 0
    assert dashboard["summary"]["oldest_age_days"] == 0
    assert dashboard["pending_decisions"] == []


# ----------------------------------------------------------------- P4-22 promise delivery


def test_promise_delivery_classifies_on_time_late_overdue_and_dropped() -> None:
    items = [
        commitment("on-time", status="done", due_date=day(-10), completed_at=iso(12)),
        commitment("late", status="done", due_date=day(-20), completed_at=iso(15)),
        commitment("overdue", due_date=day(-3)),
        commitment("upcoming", due_date=day(5)),
        commitment("undated"),
        commitment("dropped", status="dropped", updated_at=iso(2)),
        commitment("suggested", review_state="suggested", due_date=day(-9)),
        commitment("rejected", review_state="rejected", due_date=day(-9)),
    ]
    report = build_promise_delivery(items, NOW)
    overall = report["overall"]
    assert overall["total"] == 6
    assert overall["delivered_on_time"] == 1
    assert overall["delivered_late"] == 1
    assert overall["open_overdue"] == 1
    assert overall["open_not_yet_due"] == 1
    assert overall["open_without_due_date"] == 1
    assert overall["dropped"] == 1
    assert overall["on_time_rate"] == 0.5
    assert overall["average_days_late"] == 5.0
    # delivered 2 / (delivered 2 + dropped 1 + overdue 1)
    assert overall["delivery_rate"] == 0.5


def test_promise_delivery_does_not_double_count_carried_items() -> None:
    items = [
        commitment("v1", carried_to="v2", due_date=day(-30)),
        commitment("v2", carried_from="v1", carried_to="v3", due_date=day(-20)),
        commitment("v3", carried_from="v2", due_date=day(-1)),
    ]
    report = build_promise_delivery(items, NOW)
    assert report["overall"]["total"] == 1
    assert report["overall"]["carried_forward"] == 1
    assert report["repeatedly_carried_forward"] == [
        {"commitment_id": "v3", "carry_forward_depth": 2}
    ]


def test_promise_delivery_groups_by_assignee_and_flags_chronic_lateness() -> None:
    items = [commitment(f"b{i}", assignee="  Bala ", due_date=day(-i - 1)) for i in range(3)] + [
        commitment("n1", assignee="Neha", status="done", due_date=day(-5), completed_at=iso(8))
    ]
    report = build_promise_delivery(items, NOW)
    by_name = {row["assignee"]: row for row in report["by_assignee"]}
    assert by_name["Bala"]["open_overdue"] == 3
    assert by_name["Bala"]["needs_attention"] is True
    assert by_name["Neha"]["on_time_rate"] == 1.0
    assert by_name["Neha"]["needs_attention"] is False
    assert report["by_assignee"][0]["assignee"] == "Bala"


def test_promise_delivery_respects_window_for_closed_items_only() -> None:
    items = [
        commitment("old-done", status="done", due_date=day(-200), completed_at=iso(150)),
        commitment("still-open", due_date=day(-150)),
    ]
    report = build_promise_delivery(items, NOW, window_days=90)
    assert report["overall"]["total"] == 1
    assert report["overall"]["open_overdue"] == 1


def test_promise_delivery_empty_has_null_rates() -> None:
    overall = build_promise_delivery([], NOW)["overall"]
    assert overall["total"] == 0
    assert overall["on_time_rate"] is None
    assert overall["delivery_rate"] is None


# ----------------------------------------------------------------- P4-23 risks


def test_risks_cover_overdue_carry_forward_stale_conflict_and_priority() -> None:
    commitments = [
        commitment("a", carried_to="b", meeting_id="m1"),
        commitment("b", carried_from="a", carried_to="c", meeting_id="m2"),
        commitment("c", carried_from="b", meeting_id="m3", due_date=day(-15)),
        commitment("soon", due_date=day(-2)),
    ]
    decisions = [
        decision("d-old", "Needs review", created_at=iso(45)),
        decision("d-mid", "Needs review soon", created_at=iso(15)),
        decision("d-new", "Brand new", created_at=iso(1)),
        decision("d1", "x", "accepted", source_meeting_id="m8"),
        decision("d2", "y", "accepted", source_meeting_id="m9"),
    ]
    conflicts = [
        {
            "id": "k1",
            "decision_a_id": "d1",
            "decision_b_id": "d2",
            "conflict_type": "antonym",
            "reasons": ["Opposing actions."],
        }
    ]
    priorities = [
        {"id": "p1", "title": "Ship v2", "status": "at_risk", "target_date": day(10)},
        {"id": "p2", "title": "Hire lead", "status": "active", "target_date": day(-4)},
        {"id": "p3", "title": "Fine", "status": "active", "target_date": day(30)},
        {"id": "p4", "title": "Done", "status": "achieved", "target_date": day(-30)},
    ]
    report = detect_cross_meeting_risks(commitments, decisions, conflicts, priorities, [], NOW)
    by_key = {(r["risk_type"], r["subject_id"]): r for r in report["risks"]}

    overdue = by_key[("overdue_commitment", "c")]
    assert overdue["severity"] == "high"
    assert overdue["evidence"]["days_overdue"] == 15
    assert set(overdue["meeting_ids"]) == {"m1", "m2", "m3"}
    assert by_key[("overdue_commitment", "soon")]["severity"] == "low"
    assert by_key[("repeated_carry_forward", "c")]["evidence"]["carry_forward_depth"] == 2
    assert by_key[("repeated_carry_forward", "c")]["severity"] == "medium"
    assert by_key[("stale_decision", "d-old")]["severity"] == "high"
    assert by_key[("stale_decision", "d-mid")]["severity"] == "medium"
    assert ("stale_decision", "d-new") not in by_key
    assert by_key[("decision_conflict", "d2")]["severity"] == "high"
    assert set(by_key[("decision_conflict", "d2")]["meeting_ids"]) == {"m8", "m9"}
    assert ("priority_at_risk", "p1") in by_key
    assert by_key[("priority_at_risk", "p2")]["evidence"]["days_past_target"] == 4
    assert ("priority_at_risk", "p3") not in by_key
    assert ("priority_at_risk", "p4") not in by_key
    severities = [r["severity"] for r in report["risks"]]
    assert severities == sorted(severities, key=["high", "medium", "low"].index)
    assert report["summary"]["total"] == len(report["risks"])


def test_risks_ignore_unconfirmed_closed_and_carried_commitments() -> None:
    items = [
        commitment("s", review_state="suggested", due_date=day(-30)),
        commitment("done", status="done", due_date=day(-30)),
        commitment("moved", carried_to="next", due_date=day(-30)),
    ]
    assert detect_cross_meeting_risks(items, [], [], [], [], NOW)["risks"] == []


def test_recurring_risk_theme_requires_multiple_meetings_and_skips_rejected() -> None:
    def risk(oid: str, meeting: str, text: str, state: str = "suggested"):
        return {
            "id": oid,
            "source_meeting_id": meeting,
            "observation_type": "risk",
            "content": text,
            "review_state": state,
        }

    observations = [
        risk("o1", "m1", "Vendor delivery delays may block the launch"),
        risk("o2", "m2", "Vendor delivery delay could block the launch"),
        risk("o3", "m3", "Vendor delivery delays still block the launch", "rejected"),
        risk("o4", "m4", "Unrelated budget overrun on travel"),
        risk("o5", "m4", "Unrelated budget overrun on travel again"),
        {
            **risk("o6", "m5", "Vendor delivery delays block launch"),
            "observation_type": "key_point",
        },
    ]
    report = detect_cross_meeting_risks([], [], [], [], observations, NOW)
    themes = [r for r in report["risks"] if r["risk_type"] == "recurring_risk_theme"]
    assert len(themes) == 1
    assert themes[0]["severity"] == "medium"
    assert set(themes[0]["meeting_ids"]) == {"m1", "m2"}
    assert themes[0]["evidence"]["observation_ids"] == ["o1", "o2"]


def test_carry_forward_lineage_cycle_is_safe() -> None:
    items = [
        commitment("x", carried_from="y"),
        commitment("y", carried_from="x"),
    ]
    detect_cross_meeting_risks(items, [], [], [], [], NOW)  # must terminate


# ----------------------------------------------------------------- P4-24 escalations


def test_escalations_only_for_medium_high_risks_with_subjects() -> None:
    commitments = [
        commitment("c", due_date=day(-15), assignee="Asha"),
        commitment("low", due_date=day(-2)),
    ]
    decisions = [decision("d", "Stale one", created_at=iso(20))]
    observations = [
        {
            "id": f"o{n}",
            "source_meeting_id": f"m{n}",
            "observation_type": "risk",
            "content": "Vendor delivery delays may block the launch",
            "review_state": "suggested",
        }
        for n in range(3)
    ]
    risks = detect_cross_meeting_risks(commitments, decisions, [], [], observations, NOW)["risks"]
    suggestions = build_escalation_suggestions(risks)
    keys = {s["source_key"] for s in suggestions}
    assert keys == {"overdue_commitment:c", "stale_decision:d"}
    overdue = next(s for s in suggestions if s["subject_id"] == "c")
    assert overdue["severity"] == "high"
    assert overdue["suggested_recipient"] == "Asha"
    assert "15 day(s)" in overdue["suggested_message"]
    assert overdue["evidence"]["meeting_ids"] == ["meeting-c"]
    stale = next(s for s in suggestions if s["subject_id"] == "d")
    assert stale["suggested_recipient"] is None


def test_escalation_keys_are_stable_for_idempotent_generation() -> None:
    risks = detect_cross_meeting_risks([commitment("c", due_date=day(-15))], [], [], [], [], NOW)
    first = build_escalation_suggestions(risks["risks"])
    second = build_escalation_suggestions(risks["risks"] + risks["risks"])
    assert [s["source_key"] for s in first] == [s["source_key"] for s in second]


# ----------------------------------------------------------------- P4-21 priority lifecycle


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        ("proposed", "active", True),
        ("proposed", "achieved", False),
        ("active", "at_risk", True),
        ("at_risk", "active", True),
        ("active", "paused", True),
        ("paused", "achieved", False),
        ("achieved", "active", False),
        ("dropped", "proposed", False),
        ("active", "proposed", False),
        ("unknown", "active", False),
    ],
)
def test_priority_transition_rules(current, target, allowed) -> None:
    assert is_valid_priority_transition(current, target) is allowed


def test_priority_terminal_states_have_no_exits() -> None:
    assert PRIORITY_TRANSITIONS["achieved"] == frozenset()
    assert PRIORITY_TRANSITIONS["dropped"] == frozenset()


# Columns of public.memory_decision_conflicts that a detected candidate may populate. Candidates
# are inserted as-is, so an extra key (for example "shared_terms") makes PostgREST reject the row
# with PGRST204 even though in-memory test doubles accept it.
CONFLICT_CANDIDATE_COLUMNS = {
    "decision_a_id",
    "decision_b_id",
    "conflict_type",
    "similarity",
    "reasons",
}


def test_conflict_candidates_only_contain_table_columns() -> None:
    first = "00000000-0000-0000-0000-0000000000a1"
    second = "00000000-0000-0000-0000-0000000000a2"
    decisions = [
        {"id": first, "status": "accepted", "decision_text": "Approve the Phoenix launch for Q1"},
        {"id": second, "status": "proposed", "decision_text": "Reject the Phoenix launch for Q1"},
    ]
    candidates = find_decision_conflicts(decisions, decisions)
    assert candidates
    for candidate in candidates:
        assert set(candidate) <= CONFLICT_CANDIDATE_COLUMNS
        assert any("Shared subject terms" in reason for reason in candidate["reasons"])

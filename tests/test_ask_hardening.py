"""Regression tests for the Ask Your Meetings hardening changes.

Covers: qualified to-do requests, per-intent scope isolation, one checkpointed timezone,
cross-intent evidence dedupe, citation quote validation, lost-race handling and the
server-side advancer.
"""

from datetime import datetime
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from test_assistant_api_owned_inference import (
    JOB_ID,
    OWNER,
    FakeAssistantRepository,
    FakeInferenceRepository,
    FakeLibraryRepository,
    setup_dependencies,
)

from app.api import assistant_jobs
from app.jobs.assistant_job_repository import MeetingAssistantJobRepository, TransitionRejected
from app.main import app
from app.services.ask_intent_planner import (
    compose_intent_results,
    has_scope_qualifier,
    is_deterministic_request_fully_covered,
    plan_ask_intents,
)
from app.services.meeting_qa import quote_is_supported

MEETING = "33333333-3333-4333-8333-333333333333"
AUTH = {"Authorization": "Bearer test-token"}


# --------------------------------------------------------------------------------------
# 1. Qualified to-do requests must not be answered from the unfiltered listing
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "qualified"),
    [
        ("What are the open action items for Acme?", True),
        ("Show action items about pricing", True),
        ("pending tasks assigned to Priya", True),
        ("open tasks from the Acme call", True),
        ("What are my open action items?", False),
        ("Show overdue tasks", False),
        ("open to-dos from last week", False),
        ("action items for this week", False),
        ("to-dos for today", False),
        ("action items for 2026-12-01", False),
    ],
)
def test_scope_qualifier_detection(question, qualified):
    assert has_scope_qualifier(question) is qualified


def test_qualified_todo_request_is_not_a_zero_inference_deterministic_request():
    question = "What are the open action items for Acme?"
    plan = plan_ask_intents(question)
    assert [item["execution"] for item in plan] == ["grounded_semantic"]
    assert is_deterministic_request_fully_covered(question)  # pattern-covered, but...
    assert any(item["execution"] == "grounded_semantic" for item in plan)  # ...not deterministic

    unqualified = plan_ask_intents("What are my open action items?")
    assert [item["execution"] for item in unqualified] == ["deterministic_commitments"]


def test_acme_todo_question_goes_to_planning_and_never_reads_the_unfiltered_listing(
    monkeypatch,
):
    assistant_repo = FakeAssistantRepository()
    inference_repo = FakeInferenceRepository()
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)

    class Library(FakeLibraryRepository):
        def search(self, owner_id, question, limit):
            return [{"meeting_id": MEETING}]

    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: Library()

    class ExplodingStore:
        def list_open_commitments(self, owner_id, limit):
            raise AssertionError("A qualified request must not use the unfiltered listing")

    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: SimpleNamespace(
            supabase_url="https://supabase.local",
            supabase_service_role_key="service-role",
            meeting_embedding_model="nomic-embed-text",
            meeting_notes_model="qwen2.5:7b",
        ),
    )
    monkeypatch.setattr(assistant_jobs, "CommitmentRepository", lambda *a, **k: ExplodingStore())
    client = TestClient(app)
    try:
        response = client.post(
            "/api/v1/assistant/jobs",
            json={"question": "What are the open action items for Acme?"},
            headers=AUTH,
        )
        assert response.status_code == 202
        assert response.json()["status"] != "succeeded"
        assert inference_repo.enqueued[0][2] == f"meeting-assistant:{JOB_ID}:intent-planning"
        assert all(call[0] != "complete_metadata" for call in assistant_repo.calls)
        # The checkpoint carries the owner's timezone for every later stage.
        start = next(call for call in assistant_repo.calls if call[0] == "start_inference")
        assert start[-1]["timezone"] == "Asia/Kolkata"
    finally:
        app.dependency_overrides.clear()


# --------------------------------------------------------------------------------------
# 2. One unresolvable scope must not erase the other intents
# --------------------------------------------------------------------------------------


def test_unresolvable_scope_is_reported_alone_and_other_intents_still_retrieve(monkeypatch):
    class Library(FakeLibraryRepository):
        def search(self, owner_id, question, limit):
            return [{"meeting_id": MEETING}]

    class Assistant(FakeAssistantRepository):
        def __init__(self):
            super().__init__(
                {
                    "id": JOB_ID,
                    "operation": "ask",
                    "status": "queued",
                    "created_at": "2026-12-14T00:00:00Z",
                    "updated_at": "2026-12-14T00:00:00Z",
                    "completed_at": None,
                    "result": None,
                    "error_code": None,
                }
            )
            self.search_calls = []

        def search_chunks(self, owner_id, embedding, embedding_model, meeting_ids, limit):
            self.search_calls.append(meeting_ids)
            return [
                {
                    "evidence_id": "chunk-1",
                    "meeting_id": MEETING,
                    "title": "Planning",
                    "start_seconds": 10,
                    "end_seconds": 15,
                    "content": "We decided to ship the pilot on Friday.",
                }
            ]

    class Inference(FakeInferenceRepository):
        PLANNER_ID = "55555555-5555-4555-8555-555555555555"
        EMBEDDING_ID = "66666666-6666-4666-8666-666666666666"

        def enqueue(self, request, operation, idempotency_key, priority):
            self.enqueued.append((request, operation, idempotency_key, priority))
            return self.PLANNER_ID if len(self.enqueued) == 1 else self.EMBEDDING_ID

        def get(self, job_id):
            if job_id == self.PLANNER_ID:
                return {
                    "status": "succeeded",
                    "result": {
                        "response": {
                            "intents": [
                                {
                                    "id": "decisions",
                                    "type": "decisions",
                                    "query": "What did we decide?",
                                    "scope": {"kind": "all_time"},
                                },
                                {
                                    "id": "risks",
                                    "type": "risks",
                                    "query": "What risks came up last quarter?",
                                    "scope": {
                                        "kind": "relative_day",
                                        "relative_day": "last_quarter",
                                    },
                                },
                            ],
                            "overall_scope": "mixed",
                            "clarifications": ["Which quarter did you mean?"],
                        }
                    },
                }
            return {
                "status": "succeeded",
                "result": {"response": {"data": [{"index": 0, "embedding": [0.1] * 768}]}},
            }

    assistant_repo = Assistant()
    inference_repo = Inference(status="queued")
    setup_dependencies(monkeypatch, assistant_repo, inference_repo)
    app.dependency_overrides[assistant_jobs.get_library_repository] = lambda: Library()
    monkeypatch.setattr(
        assistant_jobs,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "meeting_embedding_model": "nomic-embed-text",
                "meeting_notes_model": "qwen2.5:7b",
                "supabase_url": None,
                "supabase_service_role_key": None,
            },
        )(),
    )
    client = TestClient(app)
    try:
        assert (
            client.post(
                "/api/v1/assistant/jobs", json={"question": "decisions and risks?"}, headers=AUTH
            ).status_code
            == 202
        )
        planned = client.get(f"/api/v1/assistant/jobs/{JOB_ID}", headers=AUTH)
        assert planned.status_code == 200
        # Only the resolvable intent is embedded; the other is never searched.
        assert inference_repo.enqueued[1][1] == "embeddings"
        assert inference_repo.enqueued[1][0]["input"] == ["What did we decide?"]

        retrieved = client.get(f"/api/v1/assistant/jobs/{JOB_ID}", headers=AUTH)
        assert retrieved.status_code == 200
        assert len(assistant_repo.search_calls) == 1
        state = assistant_repo.calls[-1][-1]
        assert state["stage"] == "answer_generation"
        assert [item["id"] for item in state["semantic_intent_plan"]] == ["decisions"]
        fragment = state["deterministic_result"]["by_intent"]["risks"]
        assert fragment["status"] == "unavailable"
        assert "time period" in fragment["answer"]
        assert state["deterministic_result"]["clarifications"] == ["Which quarter did you mean?"]
        assert state["timezone"] == "Asia/Kolkata"

        composed = compose_intent_results(
            {"answer": "", "citations": [], "intent_results": []},
            state["deterministic_result"],
            state["intent_plan"],
        )
        assert "Which quarter did you mean?" in composed["clarifications"]
        assert any(
            item["intent_id"] == "risks" and item["status"] == "unavailable"
            for item in composed["intent_results"]
        )
    finally:
        app.dependency_overrides.clear()


def test_resolver_failure_is_isolated_by_merge_helper():
    intents = [{"id": "a", "label": "Decisions"}, {"id": "b", "label": "Risks"}]
    merged = assistant_jobs._merge_scope_outcomes(
        {"by_intent": {"x": {"answer": "kept"}}, "errors": {}},
        {"b": "scope_resolution_failed"},
        intents,
        {"a": {"meetings_in_scope": 4, "scope_truncated": False}},
    )
    assert merged["by_intent"]["x"] == {"answer": "kept"}
    assert merged["by_intent"]["b"]["status"] == "unavailable"
    assert "a" not in merged["by_intent"]
    assert merged["scope_coverage"]["a"]["meetings_in_scope"] == 4


# --------------------------------------------------------------------------------------
# 3. Timezone resolved once
# --------------------------------------------------------------------------------------


class _Library:
    def __init__(self, zone):
        self.zone = zone

    def get_owner_timezone(self, owner_id):
        if isinstance(self.zone, Exception):
            raise self.zone
        return self.zone


def _settings(zone):
    return lambda: SimpleNamespace(ask_default_timezone=zone)


def test_owner_timezone_resolution_order(monkeypatch):
    monkeypatch.setattr(assistant_jobs, "get_settings", _settings("Europe/Berlin"))
    resolve = assistant_jobs._resolve_owner_timezone
    assert resolve(_Library("America/Los_Angeles"), OWNER) == "America/Los_Angeles"
    # Invalid owner zone, lookup failure and no library all use the configured default.
    assert resolve(_Library("Not/AZone"), OWNER) == "Europe/Berlin"
    assert resolve(_Library(RuntimeError("down")), OWNER) == "Europe/Berlin"
    assert resolve(None, OWNER) == "Europe/Berlin"
    monkeypatch.setattr(assistant_jobs, "get_settings", _settings("Also/Invalid"))
    assert resolve(None, OWNER) == "UTC"


def test_checkpointed_timezone_wins_over_a_changed_owner_preference(monkeypatch):
    monkeypatch.setattr(assistant_jobs, "get_settings", _settings("UTC"))
    state = {"timezone": "Pacific/Auckland"}
    library = _Library("America/Los_Angeles")
    assert assistant_jobs._state_timezone(state, library, OWNER) == "Pacific/Auckland"
    # Older checkpoints without the key resolve the owner's zone instead.
    assert assistant_jobs._state_timezone({}, library, OWNER) == "America/Los_Angeles"


def test_relative_day_boundaries_follow_the_supplied_zone():
    class Library:
        def __init__(self):
            self.seen = None

        def get_meetings_between(self, owner_id, start, end, limit):
            self.seen = (start, end)
            return {"meeting_count": 3, "meetings": [{"id": "m1"}, {"id": "m2"}], "truncated": True}

    intent = {"scope": {"kind": "relative_day", "relative_day": "yesterday"}}
    for zone in ("America/Los_Angeles", "Asia/Kolkata", "Pacific/Auckland"):
        library = Library()
        resolution = assistant_jobs._resolve_intent_scope(OWNER, intent, True, [], library, zone)
        start, end = library.seen
        assert start.tzinfo.key == zone and end.tzinfo.key == zone
        assert (end - start).total_seconds() in {23 * 3600, 24 * 3600, 25 * 3600}
        # Exact count is reported even though only two IDs were returned.
        assert resolution.meetings_in_scope == 3
        assert resolution.meeting_ids == ["m1", "m2"]
        assert resolution.truncated is True


def test_selected_meetings_remain_an_outer_boundary_with_coverage():
    class Library:
        def get_meetings_between(self, owner_id, start, end, limit):
            return {"meeting_count": 3, "meetings": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}

    intent = {"scope": {"kind": "relative_day", "relative_day": "last_week"}}
    resolution = assistant_jobs._resolve_intent_scope(
        OWNER, intent, False, ["b", "z"], Library(), "UTC"
    )
    assert resolution.meeting_ids == ["b"]
    assert resolution.meetings_in_scope == 1
    # The legacy wrapper keeps its contract.
    assert assistant_jobs._meeting_ids_for_intent_scope(
        OWNER, intent, False, ["b", "z"], Library(), "UTC"
    ) == ["b"]
    unbounded = assistant_jobs._resolve_intent_scope(
        OWNER, {"scope": {"kind": "all_time"}}, True, [], None, "UTC"
    )
    assert unbounded.meeting_ids is None and unbounded.meetings_in_scope is None


def test_unsupported_scope_raises_instead_of_widening():
    with pytest.raises(ValueError):
        assistant_jobs._resolve_intent_scope(
            OWNER,
            {"scope": {"kind": "relative_day", "relative_day": "last_quarter"}},
            True,
            [],
            SimpleNamespace(get_meetings_between=lambda *a, **k: {}),
            "UTC",
        )


# --------------------------------------------------------------------------------------
# 4. Evidence deduplication across intents
# --------------------------------------------------------------------------------------


def test_same_passage_for_two_intents_uses_one_budget_slot_and_both_may_cite_it():
    shared = {"meeting_id": "m1", "text": "We will ship  Friday."}
    union, remapped = assistant_jobs._dedupe_union(
        {
            "SEM-a-1": {"evidence_id": "SEM-a-1", **shared},
            "SEM-b-1": {"evidence_id": "SEM-b-1", **shared, "text": "we will ship friday."},
            "SEM-b-2": {"evidence_id": "SEM-b-2", "meeting_id": "m1", "text": "Different."},
        },
        {"a": ["SEM-a-1"], "b": ["SEM-b-1", "SEM-b-2"]},
    )
    assert [item["evidence_id"] for item in union] == ["SEM-a-1", "SEM-b-2"]
    assert remapped == {"a": ["SEM-a-1"], "b": ["SEM-a-1", "SEM-b-2"]}


def test_same_text_in_different_meetings_is_not_merged():
    union, _ = assistant_jobs._dedupe_union(
        {
            "x": {"evidence_id": "x", "meeting_id": "m1", "text": "Same words."},
            "y": {"evidence_id": "y", "meeting_id": "m2", "text": "Same words."},
        },
        {"a": ["x", "y"]},
    )
    assert len(union) == 2


# --------------------------------------------------------------------------------------
# 5. Citation quote validation
# --------------------------------------------------------------------------------------

SOURCE = "The pilot date is Friday.\nWe agreed to review the budget next week."


@pytest.mark.parametrize(
    ("quote", "supported"),
    [
        ("The pilot date is Friday.", True),
        ("pilot date is friday", True),
        ("The pilot date is\nFriday.", True),  # line break differs from the source
        ("agreed   to review the budget", True),  # whitespace differs
        ("“The pilot date is Friday.”", True),  # typographic quotes and ellipsis tolerated
        ("the", False),  # trivial one-word quote proves nothing
        ("is Friday", False),  # two words in a long source
        ("The pilot date is Monday.", False),
        ("", False),
        (None, False),
    ],
)
def test_quote_validation(quote, supported):
    assert quote_is_supported(quote, SOURCE) is supported


def test_a_short_source_may_be_cited_whole():
    assert quote_is_supported("Ship Friday", "Ship Friday") is True
    assert quote_is_supported("Ship", "Ship Friday") is False


# --------------------------------------------------------------------------------------
# 6. Deterministic meeting list
# --------------------------------------------------------------------------------------


def test_meeting_list_fragment_is_cited_and_bounded():
    rows = [{"id": f"m{index}", "title": f"Meeting {index}"} for index in range(25)]
    fragment = assistant_jobs._meeting_list_fragment("list", rows, 25, "last week", False)
    assert fragment["status"] == "completed"
    assert fragment["answer"].startswith("You have 25 meetings recorded last week:")
    assert "…and 5 more." in fragment["answer"]
    assert len(fragment["citations"]) == 20
    assert fragment["citations"][0]["source_type"] == "meeting_metadata"
    empty = assistant_jobs._meeting_list_fragment("list", [], 0, "today", False)
    assert empty["answer"] == "You have no meetings recorded today."
    capped = assistant_jobs._meeting_list_fragment("list", rows[:2], 5000, "this month", True)
    assert "only the newest meetings" in capped["answer"]


# --------------------------------------------------------------------------------------
# 7. Lost races and the server-side advancer
# --------------------------------------------------------------------------------------


def test_a_lost_race_reloads_the_job_instead_of_failing(monkeypatch):
    winner = {"id": JOB_ID, "status": "succeeded", "result": {"answer": "done"}}

    class Repository:
        def get(self, owner_id, job_id):
            return winner

    def reject(*_args, **_kwargs):
        raise TransitionRejected("Ask workflow inference transition was rejected.")

    monkeypatch.setattr(assistant_jobs, "_advance_ask_job_once", reject)
    stale = {"id": JOB_ID, "status": "waiting_inference"}
    updated = assistant_jobs._advance_ask_job(
        SimpleNamespace(user_id=OWNER), stale, UUID(JOB_ID), Repository(), None, None, None
    )
    assert updated is winner


def test_repository_signals_a_rejected_transition_distinctly(monkeypatch):
    repository = MeetingAssistantJobRepository("https://supabase.local", "key")
    monkeypatch.setattr(repository, "_request", lambda *args, **kwargs: [])
    with pytest.raises(TransitionRejected):
        repository.advance_inference(JOB_ID, OWNER, "old", "new", {})
    with pytest.raises(TransitionRejected):
        repository.complete_from_inference(JOB_ID, OWNER, "old", {})
    assert issubclass(TransitionRejected, RuntimeError)  # existing handlers keep working


def test_server_side_advancer_isolates_failures_per_job(monkeypatch):
    good, bad = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    class Repository:
        def list_waiting_ask_jobs(self, limit):
            return [{"id": good, "owner_id": OWNER}, {"id": bad, "owner_id": OWNER}]

        def get(self, owner_id, job_id):
            return {"id": job_id, "status": "waiting_inference"}

    def fake_advance(account, job, job_id, *_args):
        assert account.user_id == OWNER
        if str(job_id) == bad:
            raise RuntimeError("boom")
        return {**job, "status": "succeeded"}

    monkeypatch.setattr(assistant_jobs, "get_assistant_job_repository", lambda: Repository())
    monkeypatch.setattr(assistant_jobs, "get_local_inference_repository", lambda: object())
    monkeypatch.setattr(assistant_jobs, "get_job_repository", lambda: None)
    monkeypatch.setattr(assistant_jobs, "get_library_repository", lambda: None)
    monkeypatch.setattr(assistant_jobs, "_advance_ask_job", fake_advance)

    outcome = assistant_jobs.advance_waiting_ask_jobs()
    assert outcome["checked"] == 2
    assert outcome["results"][0] == {"job_id": good, "status": "succeeded"}
    assert outcome["results"][1] == {"job_id": bad, "error": "ASK_ADVANCE_FAILED"}


def test_server_side_advancer_skips_when_stores_are_not_configured(monkeypatch):
    monkeypatch.setattr(assistant_jobs, "get_assistant_job_repository", lambda: None)
    monkeypatch.setattr(assistant_jobs, "get_local_inference_repository", lambda: None)
    assert assistant_jobs.advance_waiting_ask_jobs()["skipped"] == "store_unavailable"

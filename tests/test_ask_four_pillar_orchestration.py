from app.api.assistant_jobs import _fuse_ask_evidence, _memory_evidence_for_question


class FakeExecutiveMemory:
    def __init__(self):
        self.queries = []

    def search_memory(self, owner_id, query, limit):
        assert owner_id == "owner-1"
        assert limit == 12
        self.queries.append(query)
        if "acme" in query.casefold():
            return {
                "entities": [
                    {
                        "id": "entity-1",
                        "entity_type": "account",
                        "canonical_name": "Acme",
                    }
                ],
                "aliases": [],
                "observations": [],
                "decisions": [],
                "timeline": [],
            }
        return {
            "entities": [],
            "aliases": [],
            "observations": [],
            "decisions": [],
            "timeline": [],
        }

    def get_entity_context(self, owner_id, entity_id, limit):
        assert owner_id == "owner-1"
        assert limit in {12, 20}
        if entity_id == "entity-2":
            return {
                "entity": {
                    "id": "entity-2",
                    "entity_type": "project",
                    "canonical_name": "Project Beta",
                },
                "aliases": [],
                "observations": [
                    {
                        "id": "observation-2",
                        "source_meeting_id": "meeting-4",
                        "content": "Project Beta delivery milestones remain on track.",
                        "evidence_start_seconds": 44.0,
                    }
                ],
                "decisions": [],
                "relationships": [],
                "recent_interactions": [],
            }
        assert entity_id == "entity-1"
        return {
            "entity": {
                "id": "entity-1",
                "entity_type": "account",
                "canonical_name": "Acme",
            },
            "aliases": [{"id": "alias-1", "alias": "ACME", "entity": {"canonical_name": "Acme"}}],
            "observations": [
                {
                    "id": "observation-1",
                    "source_meeting_id": "meeting-1",
                    "content": "Acme approved the pilot.",
                    "evidence_start_seconds": 12.0,
                }
            ],
            "decisions": [
                {
                    "id": "decision-1",
                    "source_meeting_id": "meeting-2",
                    "title": "Pilot",
                    "decision_text": "Proceed with the Acme pilot.",
                    "status": "accepted",
                    "evidence_start_seconds": 20.0,
                }
            ],
            "relationships": [
                {
                    "id": "relationship-1",
                    "source_entity_id": "entity-1",
                    "target_entity_id": "entity-2",
                    "relationship_type": "customer_of",
                }
            ],
            "recent_interactions": [
                {
                    "id": "timeline-1",
                    "meeting_id": "meeting-3",
                    "summary": "Reviewed Acme account progress.",
                }
            ],
        }


class FakeCommitments:
    def search_commitments(self, owner_id, query, limit):
        assert owner_id == "owner-1"
        assert limit == 12
        if "acme" in query.casefold():
            return [
                {
                    "id": "commitment-1",
                    "meeting_id": "meeting-3",
                    "text": "Send Acme the revised pilot plan.",
                    "due_date": "2026-12-18",
                    "evidence_start_seconds": 31.0,
                }
            ]
        return []


def test_memory_retrieval_expands_entity_context_and_commitments():
    memory = FakeExecutiveMemory()
    evidence, commitments = _memory_evidence_for_question(
        "owner-1",
        "What did Acme decide about the pilot?",
        memory,
        FakeCommitments(),
    )

    source_types = {item["source_type"] for item in evidence}
    assert {
        "memory_entity",
        "memory_alias",
        "memory_observation",
        "memory_decision",
        "memory_relationship",
        "interaction_timeline",
        "commitment",
    }.issubset(source_types)
    assert len(commitments) == 1
    assert any(item["meeting_id"] == "meeting-2" for item in evidence)
    related = next(item for item in evidence if item["source_record_id"] == "observation-2")
    assert related["meeting_id"] == "meeting-4"
    assert related["entity_expanded"] is True
    expanded = _fuse_ask_evidence("When is the pilot date?", [], [], [related])
    assert expanded[0]["evidence_id"] == related["evidence_id"]
    assert any("acme" in query.casefold() for query in memory.queries)


def test_hybrid_fusion_keeps_semantic_matches_and_deduplicates_shared_evidence():
    lexical = [
        {
            "evidence_id": "LEX-E1",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 12.0,
            "text": "The pilot date is Friday.",
            "source_type": "transcript_segment",
        }
    ]
    semantic = [
        {
            "evidence_id": "SEM-meeting-1:0",
            "meeting_id": "meeting-1",
            "title": "Planning",
            "start_seconds": 12.0,
            "text": "The pilot date is Friday.",
            "source_type": "semantic_chunk",
        },
        {
            "evidence_id": "SEM-meeting-2:0",
            "meeting_id": "meeting-2",
            "title": "Follow-up",
            "start_seconds": 4.0,
            "text": "We expect the release to ship at the end of the week.",
            "source_type": "semantic_chunk",
        },
    ]
    memory = [
        {
            "evidence_id": "P4-observation-1",
            "meeting_id": "meeting-3",
            "source_type": "memory_observation",
            "source_record_id": "observation-1",
            "text": "Acme approved the pilot.",
        }
    ]

    selected = _fuse_ask_evidence(
        "When is the pilot date?",
        lexical,
        semantic,
        memory,
        limit=10,
    )

    assert len(selected) == 3
    assert {item["evidence_id"] for item in selected} == {
        "LEX-E1",
        "SEM-meeting-2:0",
        "P4-observation-1",
    }


def test_semantic_only_evidence_is_not_discarded_by_keyword_ranker():
    semantic = [
        {
            "evidence_id": "SEM-meeting-4:2",
            "meeting_id": "meeting-4",
            "title": "Release planning",
            "text": "The team expects deployment late this week.",
            "source_type": "semantic_chunk",
        }
    ]
    selected = _fuse_ask_evidence(
        "When is the rollout expected?",
        [],
        semantic,
        [],
    )
    assert len(selected) == 1
    assert selected[0]["evidence_id"] == "SEM-meeting-4:2"

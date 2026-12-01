"""Deterministic, evidence-preserving Phase 4 analytics.

Everything here is a pure function over owner-scoped rows already fetched by a repository.
Nothing calls a model, nothing mutates data, and every output carries the identifiers of the
records it was derived from so a user can verify and correct it. Outputs are suggestions:
a conflict candidate, risk or escalation never changes a decision, commitment or priority.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

# --------------------------------------------------------------------------- helpers


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _days_between(later: datetime, earlier: datetime) -> int:
    return max(int((later - earlier).total_seconds() // 86400), 0)


_STOPWORDS = frozenset(
    """a an and are as at be been being but by for from had has have if in into is it its of on
    or our so that the their then there these they this those to was we were will with would
    should shall can could may might also just than too very us i you he she them his her""".split()
)
_NEGATIONS = frozenset({"not", "no", "never", "without", "cannot"})
_NUMBER = re.compile(r"^\d[\d.,]*[a-z%]*$")


def _normalise(text: str) -> str:
    lowered = text.casefold().replace("\u2019", "'")
    lowered = re.sub(r"\bwon't\b", "will not", lowered)
    lowered = re.sub(r"\bcan't\b", "can not", lowered)
    lowered = re.sub(r"n't\b", " not", lowered)
    return lowered


def stem(word: str) -> str:
    """Very small suffix stripper; good enough to align 'approved'/'approve'/'approving'."""
    if len(word) <= 4:
        return word
    for suffix in ("ing", "ed", "es", "e", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:[.,][^\W_]+)*", _normalise(text), flags=re.UNICODE)


# --------------------------------------------------------------------------- P4-11 conflicts

_ANTONYM_SOURCE = (
    ("approve", "reject"),
    ("approve", "decline"),
    ("accept", "reject"),
    ("launch", "delay"),
    ("launch", "cancel"),
    ("launch", "postpone"),
    ("start", "stop"),
    ("proceed", "cancel"),
    ("proceed", "halt"),
    ("continue", "stop"),
    ("continue", "discontinue"),
    ("adopt", "abandon"),
    ("adopt", "drop"),
    ("hire", "freeze"),
    ("increase", "decrease"),
    ("increase", "reduce"),
    ("raise", "lower"),
    ("expand", "reduce"),
    ("expand", "cut"),
    ("enable", "disable"),
    ("keep", "remove"),
    ("add", "remove"),
    ("buy", "sell"),
)
_ANTONYMS = frozenset(frozenset((stem(a), stem(b))) for a, b in _ANTONYM_SOURCE)
_ANTONYM_WORDS = frozenset(word for pair in _ANTONYMS for word in pair)

# Decisions in these states still express current intent, so they can conflict.
ACTIVE_DECISION_STATES = frozenset({"proposed", "accepted", "implemented"})


def _decision_profile(text: str) -> dict[str, Any]:
    tokens = tokenize(text)
    negated = sum(1 for token in tokens if token in _NEGATIONS)
    stems = [stem(token) for token in tokens if token not in _STOPWORDS]
    numbers = {token for token in tokens if _NUMBER.match(token)}
    topic = {
        item
        for item in stems
        if item not in _ANTONYM_WORDS and item not in _NEGATIONS and not _NUMBER.match(item)
    }
    return {
        "negated": negated % 2 == 1,
        "stems": set(stems),
        "numbers": numbers,
        "topic": topic,
    }


def detect_decision_conflict(first_text: str, second_text: str) -> dict[str, Any] | None:
    """Return a conflict candidate for two decision statements, or None.

    Deliberately conservative: the two statements must share subject matter, and then differ
    by explicit negation, a known opposing verb pair, or different figures. Anything subtler is
    left to the user and to the on-demand cross-meeting analysis.
    """
    first, second = _decision_profile(first_text), _decision_profile(second_text)
    shared = first["topic"] & second["topic"]
    smaller = min(len(first["topic"]), len(second["topic"]))
    if smaller == 0 or len(shared) < 2:
        return None
    containment = len(shared) / smaller
    if containment < 0.5:
        return None

    reasons: list[str] = []
    conflict_type: str | None = None

    if first["negated"] != second["negated"]:
        conflict_type = "opposite_action"
        reasons.append("One decision is negated and the other is not.")

    for pair in _ANTONYMS:
        a, b = tuple(pair)
        if (a in first["stems"] and b in second["stems"]) or (
            b in first["stems"] and a in second["stems"]
        ):
            conflict_type = conflict_type or "antonym"
            reasons.append(f"Opposing actions: '{a}' versus '{b}'.")
            break

    if (
        first["numbers"]
        and second["numbers"]
        and not (first["numbers"] & second["numbers"])
        and len(shared) >= 3
    ):
        conflict_type = conflict_type or "value_mismatch"
        reasons.append(
            "Different figures for the same subject: "
            f"{sorted(first['numbers'])} versus {sorted(second['numbers'])}."
        )

    if conflict_type is None:
        return None
    # Only keys that exist as memory_decision_conflicts columns may be returned: both the
    # ingestion path and the on-demand scan insert these dicts directly. Shared terms are kept
    # as readable evidence inside ``reasons`` instead of a separate (non-existent) column.
    reasons.append("Shared subject terms: " + ", ".join(sorted(shared)[:20]) + ".")
    return {
        "conflict_type": conflict_type,
        "similarity": round(containment, 3),
        "reasons": reasons,
    }


def find_decision_conflicts(
    new_decisions: list[dict[str, Any]], existing_decisions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Compare newly ingested decisions with the owner's other active decisions.

    Pairs are emitted once with decision_a_id < decision_b_id to match the database constraint.
    """
    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    for new in new_decisions:
        new_id = str(new.get("id") or "")
        if not new_id:
            continue
        new_text = f"{new.get('title') or ''}. {new.get('decision_text') or ''}"
        for other in existing_decisions:
            other_id = str(other.get("id") or "")
            if not other_id or other_id == new_id:
                continue
            if other.get("status") not in ACTIVE_DECISION_STATES:
                continue
            result = detect_decision_conflict(
                new_text, f"{other.get('title') or ''}. {other.get('decision_text') or ''}"
            )
            if result is None:
                continue
            first, second = sorted((new_id, other_id))
            candidates[(first, second)] = {
                "decision_a_id": first,
                "decision_b_id": second,
                **result,
            }
    return list(candidates.values())


# --------------------------------------------------------------------------- P4-16 dashboard

_AGE_BUCKETS = ((7, "0-7"), (14, "8-14"), (30, "15-30"))


def _age_bucket(age_days: int) -> str:
    for upper, label in _AGE_BUCKETS:
        if age_days <= upper:
            return label
    return "31+"


def build_decision_dashboard(
    decisions: list[dict[str, Any]],
    open_conflicts: list[dict[str, Any]],
    now: datetime,
    stale_after_days: int = 14,
) -> dict[str, Any]:
    conflicts_by_decision: dict[str, list[str]] = defaultdict(list)
    for conflict in open_conflicts:
        for key in ("decision_a_id", "decision_b_id"):
            if conflict.get(key):
                conflicts_by_decision[str(conflict[key])].append(str(conflict["id"]))

    pending: list[dict[str, Any]] = []
    decided_last_30d = {"accepted": 0, "rejected": 0, "implemented": 0}
    cutoff = now - timedelta(days=30)
    for decision in decisions:
        state = decision.get("status")
        if state == "proposed":
            created = parse_datetime(decision.get("created_at")) or now
            age = _days_between(now, created)
            conflict_ids = conflicts_by_decision.get(str(decision["id"]), [])
            pending.append(
                {
                    "decision": decision,
                    "age_days": age,
                    "age_bucket": _age_bucket(age),
                    "stale": age > stale_after_days,
                    "open_conflict_ids": conflict_ids,
                    "needs_attention": age > stale_after_days or bool(conflict_ids),
                }
            )
        elif state in decided_last_30d:
            changed = parse_datetime(decision.get("updated_at"))
            if changed and changed >= cutoff:
                decided_last_30d[state] += 1

    pending.sort(
        key=lambda item: (
            not item["open_conflict_ids"],
            -item["age_days"],
            str(item["decision"]["id"]),
        )
    )
    by_bucket = {label: 0 for _, label in _AGE_BUCKETS}
    by_bucket["31+"] = 0
    by_entity: dict[str, int] = defaultdict(int)
    for item in pending:
        by_bucket[item["age_bucket"]] += 1
        by_entity[str(item["decision"].get("entity_id") or "unlinked")] += 1
    return {
        "generated_at": now.isoformat(),
        "stale_after_days": stale_after_days,
        "summary": {
            "pending": len(pending),
            "stale": sum(1 for item in pending if item["stale"]),
            "with_open_conflicts": sum(1 for item in pending if item["open_conflict_ids"]),
            "oldest_age_days": max((item["age_days"] for item in pending), default=0),
            "by_age_bucket": by_bucket,
            "by_entity": dict(by_entity),
            "decided_last_30_days": decided_last_30d,
        },
        "pending_decisions": pending,
    }


# --------------------------------------------------------------------------- P4-22 delivery


def carry_forward_lineage(
    commitment: dict[str, Any], by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Ancestors of a commitment, nearest first, following carried_from. Cycle-safe."""
    lineage: list[dict[str, Any]] = []
    seen = {str(commitment.get("id"))}
    parent_id = commitment.get("carried_from")
    while parent_id and str(parent_id) in by_id and str(parent_id) not in seen:
        parent = by_id[str(parent_id)]
        lineage.append(parent)
        seen.add(str(parent_id))
        parent_id = parent.get("carried_from")
    return lineage


def _assignee_key(commitment: dict[str, Any]) -> str:
    name = " ".join(str(commitment.get("assignee") or "").split())
    return name or "Unassigned"


def _empty_delivery_bucket() -> dict[str, Any]:
    return {
        "total": 0,
        "delivered_on_time": 0,
        "delivered_late": 0,
        "delivered_without_due_date": 0,
        "open_overdue": 0,
        "open_not_yet_due": 0,
        "open_without_due_date": 0,
        "dropped": 0,
        "carried_forward": 0,
        "_days_late": [],
        "_days_to_close": [],
    }


def _finish_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    days_late = bucket.pop("_days_late")
    days_to_close = bucket.pop("_days_to_close")
    dated = bucket["delivered_on_time"] + bucket["delivered_late"]
    delivered = dated + bucket["delivered_without_due_date"]
    failed = bucket["dropped"] + bucket["open_overdue"]
    bucket["on_time_rate"] = round(bucket["delivered_on_time"] / dated, 3) if dated else None
    bucket["delivery_rate"] = (
        round(delivered / (delivered + failed), 3) if delivered + failed else None
    )
    bucket["average_days_late"] = round(sum(days_late) / len(days_late), 1) if days_late else None
    bucket["average_days_to_close"] = (
        round(sum(days_to_close) / len(days_to_close), 1) if days_to_close else None
    )
    return bucket


def build_promise_delivery(
    commitments: list[dict[str, Any]], now: datetime, window_days: int = 90
) -> dict[str, Any]:
    """Promise-to-delivery analytics over confirmed commitments.

    Suggested and rejected items are excluded: only commitments the user confirmed count as
    promises. Items already carried forward are represented by their latest successor, so a
    promise is never double counted, but the carry-forward history is reflected in
    `carried_forward` and `carry_forward_depth`.
    """
    today = now.date()
    window_start = now - timedelta(days=window_days)
    by_id = {str(item["id"]): item for item in commitments if item.get("id")}
    overall = _empty_delivery_bucket()
    per_assignee: dict[str, dict[str, Any]] = defaultdict(_empty_delivery_bucket)
    chronic_depths: list[dict[str, Any]] = []

    for item in commitments:
        if item.get("review_state") != "confirmed" or item.get("carried_to"):
            continue
        status = item.get("status")
        due = parse_date(item.get("due_date"))
        completed = parse_datetime(item.get("completed_at"))
        created = parse_datetime(item.get("created_at")) or now
        if status in ("done", "dropped"):
            finished = completed or parse_datetime(item.get("updated_at")) or created
            if finished < window_start:
                continue

        depth = len(carry_forward_lineage(item, by_id))
        for bucket in (overall, per_assignee[_assignee_key(item)]):
            bucket["total"] += 1
            if depth:
                bucket["carried_forward"] += 1
            if status == "done":
                if due is None:
                    bucket["delivered_without_due_date"] += 1
                elif completed and completed.date() <= due:
                    bucket["delivered_on_time"] += 1
                else:
                    bucket["delivered_late"] += 1
                    if completed:
                        bucket["_days_late"].append((completed.date() - due).days)
                if completed:
                    bucket["_days_to_close"].append(_days_between(completed, created))
            elif status == "dropped":
                bucket["dropped"] += 1
            elif due is None:
                bucket["open_without_due_date"] += 1
            elif due < today:
                bucket["open_overdue"] += 1
            else:
                bucket["open_not_yet_due"] += 1
        if depth >= 2 and status == "open":
            chronic_depths.append({"commitment_id": str(item["id"]), "carry_forward_depth": depth})

    assignees = []
    for name, bucket in per_assignee.items():
        finished = _finish_bucket(bucket)
        finished["assignee"] = name
        finished["needs_attention"] = (
            finished["delivered_late"] + finished["open_overdue"] >= 3
            and (finished["on_time_rate"] or 0) < 0.5
        )
        assignees.append(finished)
    assignees.sort(key=lambda row: (-row["open_overdue"], -row["delivered_late"], row["assignee"]))
    return {
        "generated_at": now.isoformat(),
        "window_days": window_days,
        "overall": _finish_bucket(overall),
        "by_assignee": assignees,
        "repeatedly_carried_forward": sorted(
            chronic_depths, key=lambda row: -row["carry_forward_depth"]
        ),
    }


# --------------------------------------------------------------------------- P4-23 risks

_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
STALE_DECISION_DAYS = 14


def _risk(
    risk_type: str,
    severity: str,
    title: str,
    detail: str,
    subject_type: str | None,
    subject_id: str | None,
    meeting_ids: list[str],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    return {
        "risk_type": risk_type,
        "severity": severity,
        "title": title,
        "detail": detail,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "meeting_ids": sorted({str(meeting_id) for meeting_id in meeting_ids if meeting_id}),
        "evidence": evidence,
    }


def _cluster_risk_observations(
    observations: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    clusters: list[tuple[set[str], list[dict[str, Any]]]] = []
    for observation in observations:
        if observation.get("observation_type") != "risk":
            continue
        if observation.get("review_state") == "rejected":
            continue
        terms = {
            stem(token)
            for token in tokenize(str(observation.get("content") or ""))
            if token not in _STOPWORDS and not _NUMBER.match(token)
        }
        if len(terms) < 2:
            continue
        for representative, members in clusters:
            overlap = len(terms & representative)
            if overlap >= 2 and overlap / min(len(terms), len(representative)) >= 0.6:
                members.append(observation)
                break
        else:
            clusters.append((terms, [observation]))
    return [members for _, members in clusters]


def detect_cross_meeting_risks(
    commitments: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    open_conflicts: list[dict[str, Any]],
    priorities: list[dict[str, Any]],
    observations: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    today = now.date()
    by_id = {str(item["id"]): item for item in commitments if item.get("id")}
    decisions_by_id = {str(item["id"]): item for item in decisions if item.get("id")}
    risks: list[dict[str, Any]] = []

    for item in commitments:
        if (
            item.get("review_state") != "confirmed"
            or item.get("status") != "open"
            or item.get("carried_to")
        ):
            continue
        lineage = carry_forward_lineage(item, by_id)
        meeting_ids = [item.get("meeting_id"), *(parent.get("meeting_id") for parent in lineage)]
        due = parse_date(item.get("due_date"))
        if due and due < today:
            days_overdue = (today - due).days
            severity = "high" if days_overdue >= 14 else "medium" if days_overdue >= 7 else "low"
            risks.append(
                _risk(
                    "overdue_commitment",
                    severity,
                    f"Overdue by {days_overdue} day(s): {item.get('text', '')[:120]}",
                    "A confirmed commitment passed its due date without closure evidence.",
                    "commitment",
                    str(item["id"]),
                    meeting_ids,
                    {
                        "days_overdue": days_overdue,
                        "due_date": due.isoformat(),
                        "assignee": item.get("assignee"),
                        "text": item.get("text"),
                    },
                )
            )
        if len(lineage) >= 2:
            risks.append(
                _risk(
                    "repeated_carry_forward",
                    "high" if len(lineage) >= 3 else "medium",
                    f"Carried forward {len(lineage)} times: {item.get('text', '')[:120]}",
                    "The same commitment has been deferred across several meetings.",
                    "commitment",
                    str(item["id"]),
                    meeting_ids,
                    {
                        "carry_forward_depth": len(lineage),
                        "assignee": item.get("assignee"),
                        "text": item.get("text"),
                        "lineage_ids": [str(parent["id"]) for parent in lineage],
                    },
                )
            )

    for decision in decisions:
        if decision.get("status") != "proposed":
            continue
        created = parse_datetime(decision.get("created_at")) or now
        age = _days_between(now, created)
        if age >= STALE_DECISION_DAYS:
            risks.append(
                _risk(
                    "stale_decision",
                    "high" if age >= 30 else "medium",
                    f"Decision awaiting review for {age} days: {decision.get('title', '')[:120]}",
                    "A proposed decision has not been accepted or rejected.",
                    "decision",
                    str(decision["id"]),
                    [decision.get("source_meeting_id")],
                    {"age_days": age, "title": decision.get("title")},
                )
            )

    for conflict in open_conflicts:
        first = decisions_by_id.get(str(conflict.get("decision_a_id")), {})
        second = decisions_by_id.get(str(conflict.get("decision_b_id")), {})
        risks.append(
            _risk(
                "decision_conflict",
                "high",
                "Possibly conflicting decisions awaiting review",
                "; ".join(conflict.get("reasons") or []) or "Decisions may contradict.",
                "decision",
                str(conflict.get("decision_b_id")),
                [first.get("source_meeting_id"), second.get("source_meeting_id")],
                {
                    "conflict_id": str(conflict.get("id")),
                    "decision_ids": [
                        str(conflict.get("decision_a_id")),
                        str(conflict.get("decision_b_id")),
                    ],
                    "conflict_type": conflict.get("conflict_type"),
                },
            )
        )

    for priority in priorities:
        status = priority.get("status")
        target = parse_date(priority.get("target_date"))
        if status == "at_risk":
            risks.append(
                _risk(
                    "priority_at_risk",
                    "high",
                    f"Priority marked at risk: {priority.get('title', '')[:120]}",
                    "The owner flagged this strategic priority as at risk.",
                    "priority",
                    str(priority["id"]),
                    [],
                    {"target_date": target.isoformat() if target else None},
                )
            )
        elif status == "active" and target and target < today:
            risks.append(
                _risk(
                    "priority_at_risk",
                    "high",
                    f"Priority past target date: {priority.get('title', '')[:120]}",
                    "An active priority is still open after its target date.",
                    "priority",
                    str(priority["id"]),
                    [],
                    {"target_date": target.isoformat(), "days_past_target": (today - target).days},
                )
            )

    for members in _cluster_risk_observations(observations):
        meetings = {str(member["source_meeting_id"]) for member in members}
        if len(meetings) < 2:
            continue
        risks.append(
            _risk(
                "recurring_risk_theme",
                "high" if len(meetings) >= 3 else "medium",
                f"Risk raised in {len(meetings)} meetings: {members[0].get('content', '')[:120]}",
                "Similar risk statements recur across meetings and may need explicit ownership.",
                None,
                None,
                list(meetings),
                {"observation_ids": [str(member["id"]) for member in members]},
            )
        )

    risks.sort(
        key=lambda risk: (
            _SEVERITY_RANK[risk["severity"]],
            risk["risk_type"],
            str(risk["subject_id"] or ""),
        )
    )
    by_severity = {"high": 0, "medium": 0, "low": 0}
    by_type: dict[str, int] = defaultdict(int)
    for risk in risks:
        by_severity[risk["severity"]] += 1
        by_type[risk["risk_type"]] += 1
    return {
        "generated_at": now.isoformat(),
        "method": "rules-v1",
        "summary": {"total": len(risks), "by_severity": by_severity, "by_type": dict(by_type)},
        "risks": risks,
    }


# --------------------------------------------------------------------------- P4-24 escalation

ESCALATABLE_RISK_TYPES = frozenset(
    {
        "overdue_commitment",
        "repeated_carry_forward",
        "stale_decision",
        "decision_conflict",
        "priority_at_risk",
    }
)
_SUBJECT_TYPES = {"commitment", "decision", "priority"}


def _draft_message(risk: dict[str, Any]) -> str:
    evidence = risk["evidence"]
    if risk["risk_type"] == "overdue_commitment":
        return (
            f"Following up on an open commitment that is {evidence['days_overdue']} day(s) "
            f'past its {evidence["due_date"]} due date: "{evidence.get("text", "")}". '
            "Can you confirm the status and a revised date, or tell me what is blocking it?"
        )
    if risk["risk_type"] == "repeated_carry_forward":
        return (
            f"This commitment has been carried forward {evidence['carry_forward_depth']} times: "
            f'"{evidence.get("text", "")}". Should we assign new ownership, re-scope it, or '
            "drop it?"
        )
    if risk["risk_type"] == "stale_decision":
        return (
            f"A proposed decision has waited {evidence['age_days']} days for review: "
            f'"{evidence.get("title", "")}". Please confirm, revise, or reject it.'
        )
    if risk["risk_type"] == "decision_conflict":
        return (
            "Two recorded decisions may contradict each other. Please review them and "
            "mark one as superseding the other, or dismiss the conflict if they are compatible."
        )
    return (
        "A strategic priority needs attention. Please confirm whether the target date or "
        "scope should change."
    )


def build_escalation_suggestions(risks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn medium/high risks into reviewable escalation suggestions.

    The suggestion is a draft only: no message is sent and no record is changed. The
    suggested recipient is the commitment's assignee (a first-line nudge), never inferred.
    """
    suggestions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for risk in risks:
        if (
            risk["risk_type"] not in ESCALATABLE_RISK_TYPES
            or risk["severity"] not in ("medium", "high")
            or risk["subject_type"] not in _SUBJECT_TYPES
            or not risk["subject_id"]
        ):
            continue
        source_key = f"{risk['risk_type']}:{risk['subject_id']}"
        if source_key in seen:
            continue
        seen.add(source_key)
        suggestions.append(
            {
                "source_key": source_key,
                "trigger_type": risk["risk_type"],
                "severity": risk["severity"],
                "subject_type": risk["subject_type"],
                "subject_id": risk["subject_id"],
                "title": risk["title"][:240],
                "rationale": risk["detail"],
                "evidence": {**risk["evidence"], "meeting_ids": risk["meeting_ids"]},
                "suggested_recipient": (
                    risk["evidence"].get("assignee")
                    if risk["subject_type"] == "commitment"
                    else None
                ),
                "suggested_message": _draft_message(risk),
            }
        )
    return suggestions


# --------------------------------------------------------------------------- P4-21 priorities

PRIORITY_TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset({"active", "dropped"}),
    "active": frozenset({"at_risk", "paused", "achieved", "dropped"}),
    "at_risk": frozenset({"active", "paused", "achieved", "dropped"}),
    "paused": frozenset({"active", "dropped"}),
    "achieved": frozenset(),
    "dropped": frozenset(),
}


def is_valid_priority_transition(current: str, target: str) -> bool:
    return target in PRIORITY_TRANSITIONS.get(current, frozenset())

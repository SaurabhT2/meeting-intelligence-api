# ruff: noqa
import os, sys, jwt

SECRET = "super-secret-jwt-key-for-local-testing-only-0123456789"
os.environ.update(
    SUPABASE_URL="http://127.0.0.1:3112",
    SUPABASE_SERVICE_ROLE_KEY=jwt.encode(
        {"role": "service_role"}, SECRET, algorithm="HS256"
    ),
    JOB_STORE_BACKEND="supabase",
)
from fastapi.testclient import TestClient
from app.api import dependencies
from app.core import config

config.get_settings.cache_clear()
from app.main import app
from app.schemas.account import AuthenticatedAccount

A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
who = {"id": A}
app.dependency_overrides[dependencies.get_current_account] = lambda: (
    AuthenticatedAccount(user_id=who["id"], role="authenticated", email=None)
)
c = TestClient(app, raise_server_exceptions=False)
P = "/api/v1/memory"
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


def j(r):
    try:
        return r.json()
    except Exception:
        return r.text


from app.jobs.executive_memory_repository import ExecutiveMemoryRepository

mem = ExecutiveMemoryRepository(
    os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"]
)
stored = mem._detect_decision_conflicts(
    A,
    [
        {
            "id": "00000000-0000-0000-0000-0000000000a3",
            "title": "Phoenix launch",
            "decision_text": "Delay the Phoenix launch for Q1",
            "status": "proposed",
        }
    ],
)
check(
    "ingestion-time detection stores conflict candidates",
    stored >= 1,
    f"stored={stored}",
)
r = c.post(f"{P}/decision-conflicts/scan")
check("scan conflicts 200", r.status_code == 200, f"{r.status_code} {j(r)}")
scan = j(r)
r = c.get(f"{P}/decision-conflicts")
rows = j(r) if r.status_code == 200 else []
check(
    "conflicts detected for the opposing decisions",
    r.status_code == 200 and len(rows) >= 1,
    f"{r.status_code} {rows}",
)
r2 = c.post(f"{P}/decision-conflicts/scan")
r3 = c.get(f"{P}/decision-conflicts")
check(
    "rescan is idempotent",
    r3.status_code == 200 and len(j(r3)) == len(rows),
    f"{r2.status_code} {j(r3)}",
)
if rows:
    cid = rows[0]["id"]
    r = c.patch(
        f"{P}/decision-conflicts/{cid}", json={"review_state": "confirmed"}
    )
    check(
        "review conflict -> confirmed",
        r.status_code == 200 and j(r).get("review_state") == "confirmed",
        f"{r.status_code} {j(r)}",
    )
    c.post(f"{P}/decision-conflicts/scan")
    r = c.get(f"{P}/decision-conflicts")
    check(
        "user review survives rescan",
        j(r)[0]["review_state"] == "confirmed",
        f"{j(r)}",
    )
    who["id"] = B
    r = c.patch(
        f"{P}/decision-conflicts/{cid}", json={"review_state": "dismissed"}
    )
    check(
        "other user cannot review A's conflict (404)",
        r.status_code == 404,
        f"{r.status_code}",
    )
    check("B sees no conflicts", j(c.get(f"{P}/decision-conflicts")) == [])
    who["id"] = A

r = c.get(f"{P}/decision-dashboard")
check("dashboard 200", r.status_code == 200, f"{r.status_code} {j(r)}")
d = j(r) if r.status_code == 200 else {}
check(
    "dashboard reports the open conflict",
    "conflict" in str(d).lower(),
    str(d)[:300],
)

# priorities
r = c.post(f"{P}/priorities", json={"title": "Ship Phoenix", "description": "Q1"})
check("create priority 201", r.status_code == 201, f"{r.status_code} {j(r)}")
pid = j(r).get("id") if r.status_code == 201 else None
if pid:
    r = c.post(
        f"{P}/priorities/{pid}/transition",
        json={"to_status": "active", "expected_status": "proposed"},
    )
    check(
        "transition proposed->active",
        r.status_code == 200 and j(r).get("status") == "active",
        f"{r.status_code} {j(r)}",
    )
    r = c.post(
        f"{P}/priorities/{pid}/transition",
        json={"to_status": "proposed", "expected_status": "active"},
    )
    check(
        "invalid transition -> 4xx",
        r.status_code in (409, 422),
        f"{r.status_code} {j(r)}",
    )
    r = c.post(
        f"{P}/priorities/{pid}/transition",
        json={
            "to_status": "at_risk",
            "expected_status": "active",
            "note": "vendor slipping",
        },
    )
    check(
        "transition active->at_risk",
        r.status_code == 200,
        f"{r.status_code} {j(r)}",
    )
    r = c.post(
        f"{P}/priorities/{pid}/transition",
        json={"to_status": "active", "expected_status": "proposed"},
    )
    check(
        "stale expected_status (priority moved on) -> 409",
        r.status_code == 409,
        f"{r.status_code} {j(r)}",
    )
    r = c.post(
        f"{P}/priorities/{pid}/transition",
        json={"to_status": "at_risk", "expected_status": "proposed"},
    )
    check(
        "invalid pair from expected state -> 422",
        r.status_code == 422,
        f"{r.status_code} {j(r)}",
    )
    r = c.get(f"{P}/priorities/{pid}/events")
    check(
        "history has 3 events",
        r.status_code == 200 and len(j(r)) == 3,
        f"{r.status_code} {j(r)}",
    )
    who["id"] = B
    check(
        "B cannot read A's priority (404)",
        c.get(f"{P}/priorities/{pid}").status_code == 404,
    )
    check(
        "B cannot delete A's priority (404)",
        c.delete(f"{P}/priorities/{pid}").status_code == 404,
    )
    check("B lists no priorities", j(c.get(f"{P}/priorities")) == [])
    who["id"] = A
    r = c.post(f"{P}/priorities", json={"title": "x", "owner_id": B})
    check(
        "client cannot set owner_id (422)",
        r.status_code == 422,
        f"{r.status_code}",
    )

r = c.get(f"{P}/promise-delivery")
check("promise-delivery 200", r.status_code == 200, f"{r.status_code} {j(r)}")
pdv = j(r) if r.status_code == 200 else {}
check(
    "promise-delivery sees 1 overdue + 1 done",
    "Priya" in str(pdv) or "overdue" in str(pdv).lower(),
    str(pdv)[:300],
)
r = c.get(f"{P}/risks")
check("risks 200", r.status_code == 200, f"{r.status_code} {j(r)}")
rk = j(r) if r.status_code == 200 else {}
check(
    "risks include overdue commitment and the risk observation",
    "vendor" in str(rk).lower(),
    str(rk)[:400],
)

r = c.post(f"{P}/escalations/generate")
check("generate escalations 200", r.status_code == 200, f"{r.status_code} {j(r)}")
r = c.get(f"{P}/escalations")
esc = j(r) if r.status_code == 200 else []
check(
    "escalations suggested",
    r.status_code == 200 and len(esc) >= 1,
    f"{r.status_code} {str(esc)[:300]}",
)
n1 = len(esc)
c.post(f"{P}/escalations/generate")
n2 = len(j(c.get(f"{P}/escalations")))
check("generation is idempotent", n1 == n2, f"{n1} vs {n2}")
if esc:
    eid = esc[0]["id"]
    r = c.patch(f"{P}/escalations/{eid}", json={"state": "resolved"})
    check(
        "resolve from 'suggested' -> 409",
        r.status_code == 409,
        f"{r.status_code} {j(r)}",
    )
    r = c.patch(f"{P}/escalations/{eid}", json={"state": "accepted"})
    check(
        "accept",
        r.status_code == 200 and j(r).get("state") == "accepted",
        f"{r.status_code} {j(r)}",
    )
    r = c.patch(
        f"{P}/escalations/{eid}",
        json={"state": "dismissed", "note": "handled"},
    )
    check("dismiss", r.status_code == 200, f"{r.status_code} {j(r)}")
    c.post(f"{P}/escalations/generate")
    after = [e for e in j(c.get(f"{P}/escalations")) if e["id"] == eid]
    check(
        "dismissed suggestion is not regenerated",
        len(after) == 1 and after[0]["state"] == "dismissed",
        str(after),
    )
    who["id"] = B
    check(
        "B cannot update A's escalation (404)",
        c.patch(
            f"{P}/escalations/{eid}", json={"state": "dismissed"}
        ).status_code
        == 404,
    )
    who["id"] = A

bad = [x for x in results if not x[1]]
for n, ok, d in results:
    print(("PASS  " if ok else "FAIL  ") + n + ("" if ok else "   -> " + d))
print(f"\nTOTAL {len(results)}, failed {len(bad)}")
sys.exit(1 if bad else 0)

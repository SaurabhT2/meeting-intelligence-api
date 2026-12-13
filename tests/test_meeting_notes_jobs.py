import httpx

from app.jobs.meeting_notes_repository import MeetingNotesJobRepository


def _repository(handler):
    client = httpx.Client(
        base_url="https://project.supabase.co/rest/v1",
        transport=httpx.MockTransport(handler),
    )
    return MeetingNotesJobRepository("https://project.supabase.co", "server-secret", client)


def test_enqueue_uses_server_rpc_and_owner_scoped_arguments():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path == "/rest/v1/rpc/enqueue_meeting_notes_job"
        assert request.headers["apikey"] == "server-secret"
        assert request.headers["authorization"] == "Bearer server-secret"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-1",
                    "owner_id": "owner-1",
                    "meeting_id": "meeting-1",
                    "status": "queued",
                }
            ],
        )

    job = _repository(handler).enqueue("owner-1", "meeting-1", "qwen2.5:7b")

    assert job["id"] == "job-1"
    assert calls[0].read()
    assert b'"p_owner_id":"owner-1"' in calls[0].content
    assert b'"p_meeting_id":"meeting-1"' in calls[0].content


def test_get_filters_by_owner_meeting_and_job():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/meeting_notes_jobs"
        assert request.url.params["id"] == "eq.job-1"
        assert request.url.params["owner_id"] == "eq.owner-1"
        assert request.url.params["meeting_id"] == "eq.meeting-1"
        return httpx.Response(200, json=[])

    assert _repository(handler).get("owner-1", "meeting-1", "job-1") is None


def test_claim_and_complete_use_lease_checked_rpcs():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/rpc/claim_meeting_notes_job"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "job-2",
                        "owner_id": "owner-1",
                        "meeting_id": "meeting-2",
                        "requested_model": "qwen2.5:7b",
                        "attempt_count": 1,
                        "max_attempts": 3,
                        "tone": "warm",
                        "output_language": "hi",
                    }
                ],
            )
        if request.url.path.endswith("/rpc/complete_meeting_notes_job"):
            return httpx.Response(200, json=[{"id": "job-2", "status": "succeeded"}])
        raise AssertionError(f"Unexpected request: {request.url}")

    repository = _repository(handler)
    claimed = repository.claim_next("worker-1", 300)
    assert claimed is not None
    assert claimed.job_id == "job-2"
    assert claimed.owner_id == "owner-1"
    assert claimed.requested_model == "qwen2.5:7b"
    assert claimed.tone == "warm"
    assert claimed.output_language == "hi"

    completed = repository.complete(
        "job-2",
        "worker-1",
        {"title": "Planning", "executive_summary": "Agreed plan"},
        "qwen2.5:7b",
    )
    assert completed["status"] == "succeeded"
    assert calls[1].url.path.endswith("/rpc/complete_meeting_notes_job")
    assert b'"p_worker_id":"worker-1"' in calls[1].content
    assert b'"title":"Planning"' in calls[1].content


def test_enqueue_passes_selected_template_id_to_rpc():
    template_id = "00000000-0000-0000-0000-000000000009"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/rpc/enqueue_meeting_notes_job")
        assert b'"p_template_id":"' + template_id.encode() + b'"' in request.content
        assert b'"p_tone":"executive"' in request.content
        assert b'"p_output_language":"hi"' in request.content
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-3",
                    "status": "queued",
                    "template_id": template_id,
                    "tone": "executive",
                    "output_language": "hi",
                }
            ],
        )

    job = _repository(handler).enqueue(
        "owner-1",
        "meeting-1",
        "qwen2.5:7b",
        template_id=template_id,
        tone="executive",
        output_language="hi",
    )
    assert job["template_id"] == template_id
    assert job["tone"] == "executive"
    assert job["output_language"] == "hi"


def test_get_latest_filters_by_template_tone_and_output_language():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/meeting_notes_jobs"
        assert request.url.params["template_id"] == "eq.00000000-0000-0000-0000-000000000009"
        assert request.url.params["tone"] == "eq.executive"
        assert request.url.params["output_language"] == "eq.hi"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "job-4",
                    "owner_id": "owner-1",
                    "meeting_id": "meeting-1",
                    "status": "succeeded",
                    "tone": "executive",
                    "output_language": "hi",
                }
            ],
        )

    result = _repository(handler).get_latest(
        "owner-1",
        "meeting-1",
        "00000000-0000-0000-0000-000000000009",
        tone="executive",
        output_language="hi",
    )
    assert result is not None
    assert result["tone"] == "executive"
    assert result["output_language"] == "hi"


def test_get_template_is_scoped_to_builtin_or_current_owner():
    template_id = "00000000-0000-0000-0000-000000000009"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/notes_templates")
        assert request.url.params["id"] == f"eq.{template_id}"
        assert request.url.params["or"] == "(owner_id.is.null,owner_id.eq.owner-1)"
        return httpx.Response(
            200,
            json=[
                {
                    "id": template_id,
                    "owner_id": None,
                    "name": "General",
                    "description": "General",
                    "prompt": "Summarize.",
                    "sections": [],
                    "is_builtin": True,
                }
            ],
        )

    template = _repository(handler).get_template("owner-1", template_id)
    assert template is not None
    assert template["is_builtin"] is True


def test_canonical_intelligence_lookup_and_version_insert_use_source_fingerprint():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            assert request.url.path.endswith("/meeting_intelligence_versions")
            assert request.url.params["owner_id"] == "eq.owner-1"
            assert request.url.params["meeting_id"] == "eq.meeting-1"
            assert request.url.params["source_fingerprint"] == "eq.fingerprint-1"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "intelligence-1",
                        "version": 1,
                        "content": {"title": "Canonical"},
                        "generated_by": "qwen2.5:7b",
                    }
                ],
            )
        assert request.method == "POST"
        assert request.url.path.endswith("/meeting_intelligence_versions")
        assert b'"source_fingerprint":"fingerprint-1"' in request.content
        assert b'"content":{"title":"Canonical"}' in request.content
        return httpx.Response(
            201,
            json=[{"id": "intelligence-2", "version": 2}],
        )

    repository = _repository(handler)
    latest = repository.get_latest_intelligence("owner-1", "meeting-1", "fingerprint-1")
    assert latest["id"] == "intelligence-1"
    saved = repository.save_intelligence(
        owner_id="owner-1",
        meeting_id="meeting-1",
        transcript_id="transcript-1",
        source_fingerprint="fingerprint-1",
        intelligence={"title": "Canonical"},
        generated_by="qwen2.5:7b",
    )
    assert saved["version"] == 2
    assert len(calls) == 2



def test_release_workflow_lease_uses_exact_job_and_worker_rpc():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/rpc/release_meeting_notes_job_workflow_lease")
        assert b'"p_job_id":"job-5"' in request.content
        assert b'"p_worker_id":"workflow-worker-1"' in request.content
        return httpx.Response(200, json=[{"id": "job-5", "status": "processing"}])

    _repository(handler).release_workflow_lease("job-5", "workflow-worker-1")

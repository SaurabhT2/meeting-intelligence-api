from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_calendar_background_worker_uses_existing_cron_and_vault_credentials():
    source = (ROOT / "supabase/functions/phase5-workflow-worker/index.ts").read_text(
        encoding="utf-8"
    )
    assert 'Deno.env.get("GOOGLE_OAUTH_CLIENT_ID")' in source
    assert 'Deno.env.get("GOOGLE_OAUTH_CLIENT_SECRET")' in source
    assert 'rpc("claim_due_google_calendar_syncs"' in source
    assert 'rpc("get_integration_oauth_credentials"' in source
    assert "calendar/v3/calendars/primary/events" in source
    assert "response.status === 410" in source
    assert "google_calendar_events?on_conflict=owner_id%2Cprovider_event_id" in source
    assert "AbortSignal.timeout(4000)" in source
    assert "while (pages < 2)" in source
    assert 'maxResults: "500"' in source
    assert 'singleEvents: "true"' in source
    assert 'showDeleted: "true"' in source
    assert 'params.set("orderBy"' not in source
    assert "p_limit: 1" in source


def test_calendar_background_sync_docs_keep_deployment_as_an_acceptance_gate():
    docs = (ROOT / "docs/google-calendar-event-sync.md").read_text(encoding="utf-8")
    assert "GOOGLE_OAUTH_CLIENT_ID" in docs
    assert "GOOGLE_OAUTH_CLIENT_SECRET" in docs
    assert "do not alter a hosted database" in docs
    assert "expected_etag" in docs
    assert "GOOGLE_CALENDAR_EVENT_CONFLICT" in docs
    assert "85% circuit breaker" in docs

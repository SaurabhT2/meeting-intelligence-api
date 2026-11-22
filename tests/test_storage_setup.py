from app.storage import setup


def test_storage_setup_allows_browser_reported_mp4_mime(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeSettings:
        supabase_url = "https://project.supabase.co"
        supabase_service_role_key = "service-secret"
        audio_storage_bucket = "meeting-audio"
        audio_max_size_bytes = 52_428_800

    class FakeStorage:
        def __init__(self, supabase_url: str, service_role_key: str, bucket: str) -> None:
            captured["bucket"] = bucket

        def ensure_bucket(self, file_size_limit: int, allowed_mime_types: list[str]) -> None:
            captured["file_size_limit"] = file_size_limit
            captured["allowed_mime_types"] = allowed_mime_types

    monkeypatch.setattr(setup, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(setup, "SupabaseStorage", FakeStorage)

    setup.main()

    assert captured["bucket"] == "meeting-audio"
    assert captured["file_size_limit"] == 52_428_800
    assert "video/mp4" in captured["allowed_mime_types"]
    assert "audio/mp4" in captured["allowed_mime_types"]

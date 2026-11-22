import httpx

from app.storage.supabase import SupabaseStorage


def test_signed_upload_url_uses_supabase_rest_response_and_extracts_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/storage/v1/object/upload/sign/meeting-audio/user-1/audio.wav"
        assert request.headers["apikey"] == "service-secret"
        assert request.headers["x-upsert"] == "false"
        return httpx.Response(
            200,
            json={
                "url": "/object/upload/sign/meeting-audio/user-1/audio.wav?token=abc",
            },
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "service-secret",
        "meeting-audio",
        client,
    )

    result = storage.create_upload_url("user-1/audio.wav")

    assert result["token"] == "abc"
    assert result["signed_url"] == (
        "https://project.supabase.co/storage/v1"
        "/object/upload/sign/meeting-audio/user-1/audio.wav?token=abc"
    )
    assert result["path"] == "user-1/audio.wav"


def test_signed_upload_url_accepts_legacy_signed_url_and_token_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "signedURL": "/object/upload/sign/meeting-audio/user-1/audio.wav?token=abc",
                "token": "abc",
            },
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage("https://project.supabase.co", "secret", "meeting-audio", client)

    result = storage.create_upload_url("user-1/audio.wav")

    assert result["token"] == "abc"
    assert result["signed_url"].endswith("?token=abc")


def test_object_exists_handles_missing_object() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "HEAD"
        return httpx.Response(404)

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage("https://project.supabase.co", "secret", "meeting-audio", client)

    assert storage.object_exists("user-1/missing.wav") is False

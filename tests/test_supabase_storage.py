import json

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
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    result = storage.create_upload_url("user-1/audio.wav")

    assert result["token"] == "abc"
    assert result["signed_url"].endswith("?token=abc")


def test_object_exists_uses_get_info_endpoint_for_existing_object() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == ("/storage/v1/object/info/meeting-audio/user-1/audio.wav")
        return httpx.Response(200, json={"name": "audio.wav", "size": 1024})

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    assert storage.object_exists("user-1/audio.wav") is True


def test_object_exists_handles_missing_object_with_current_storage_error_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(
            404,
            json={"code": "NoSuchKey", "message": "Object not found"},
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    assert storage.object_exists("user-1/missing.wav") is False


def test_object_exists_handles_legacy_404_without_error_code() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={
                "statusCode": 404,
                "error": "not_found",
                "message": "Object not found",
            },
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    assert storage.object_exists("user-1/missing.wav") is False


def test_object_exists_handles_supabase_wrapped_missing_object_400() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "statusCode": 404,
                "error": "not_found",
                "message": "Object not found",
            },
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    assert storage.object_exists("user-1/missing.wav") is False


def test_object_exists_does_not_hide_unrelated_400_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "statusCode": 400,
                "error": "invalid_request",
                "message": "Invalid request",
            },
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    try:
        storage.object_exists("user-1/audio.wav")
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 400
    else:
        raise AssertionError("An unrelated 400 response must remain an error")


def test_object_exists_does_not_hide_missing_bucket() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"code": "NoSuchBucket", "message": "Bucket not found"},
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    try:
        storage.object_exists("user-1/audio.wav")
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 404
    else:
        raise AssertionError("Missing bucket must not be treated as a missing object")


def test_object_exists_does_not_hide_invalid_jwt() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"code": "InvalidJWT", "message": "Invalid JWT"},
        )

    client = httpx.Client(
        base_url="https://project.supabase.co/storage/v1",
        transport=httpx.MockTransport(handler),
    )
    storage = SupabaseStorage(
        "https://project.supabase.co",
        "secret",
        "meeting-audio",
        client,
    )

    try:
        storage.object_exists("user-1/audio.wav")
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 401
    else:
        raise AssertionError("Invalid JWT must not be treated as a missing object")


def test_list_objects_uses_private_storage_list_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/storage/v1/object/list-v2/meeting-audio"
        assert request.headers["apikey"] == "service-secret"
        payload = json.loads(request.content)
        assert payload["prefix"] == "live/"
        assert payload["with_delimiter"] is False
        return httpx.Response(
            200,
            json={
                "objects": [
                    {
                        "name": "live/user/session/chunk.aac",
                        "id": "object-1",
                        "created_at": "2026-11-29T10:00:00Z",
                    }
                ],
                "folders": [],
                "hasNext": False,
                "nextCursor": None,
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

    result = storage.list_objects("live")

    assert result["objects"][0]["name"] == "live/user/session/chunk.aac"
    assert result["objects"][0]["id"] == "object-1"


def test_delete_treats_missing_storage_object_as_already_cleaned() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Object not found"})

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

    storage.delete("live/user/session/0.aac")

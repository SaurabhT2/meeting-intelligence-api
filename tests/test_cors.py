from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app


def test_cors_preflight_allows_configured_origin(monkeypatch) -> None:
    origin = "https://whisper-web.example"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", origin)
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        response = client.options(
            "/api/v1/transcriptions/upload",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
    assert "content-type" in response.headers["access-control-allow-headers"].lower()


def test_cors_preflight_rejects_unconfigured_origin(monkeypatch) -> None:
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "https://allowed.example")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        response = client.options(
            "/api/v1/meta",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers



def test_options_fallback_returns_no_content_for_non_preflight(monkeypatch) -> None:
    origin = "https://whisper-web.example"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", origin)
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        response = client.options(
            "/api/v1/transcriptions/upload",
            headers={"Origin": origin},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"

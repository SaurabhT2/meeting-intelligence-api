from urllib.parse import parse_qs, urlparse

from app.providers.google_meet_capture import (
    GOOGLE_MEET_READONLY_SCOPE,
    build_google_meet_authorization_url,
)


def test_google_meet_oauth_requests_only_the_separate_readonly_scope() -> None:
    url = build_google_meet_authorization_url(
        "client-id",
        "https://api.example.test/api/v1/meeting-capture/google-meet/oauth/callback",
        "opaque-state",
        "pkce-challenge",
    )
    params = parse_qs(urlparse(url).query)

    assert params["scope"] == [f"openid email profile {GOOGLE_MEET_READONLY_SCOPE}"]
    assert params["include_granted_scopes"] == ["false"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == ["opaque-state"]


def test_google_meet_calendar_oauth_requests_explicit_readonly_scopes() -> None:
    from app.providers.google_meet_capture import (
        GOOGLE_CALENDAR_READONLY_SCOPE,
        build_google_meet_calendar_authorization_url,
    )

    url = build_google_meet_calendar_authorization_url(
        "client-id",
        "https://api.example.test/api/v1/meeting-capture/google-meet/calendar/oauth/callback",
        "calendar-state",
        "calendar-pkce",
    )
    params = parse_qs(urlparse(url).query)

    assert set(params["scope"][0].split()) == {
        "openid",
        "email",
        "profile",
        GOOGLE_MEET_READONLY_SCOPE,
        GOOGLE_CALENDAR_READONLY_SCOPE,
    }
    assert params["include_granted_scopes"] == ["false"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["state"] == ["calendar-state"]

from typing import Literal

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError

from app.core.auth import (
    AuthenticationNotConfigured,
    PyJWKClientError,
    verify_access_token,
)
from app.core.config import get_settings
from app.schemas.account import AuthenticatedAccount

bearer_scheme = HTTPBearer(auto_error=False)
bearer_credentials = Depends(bearer_scheme)


def get_current_account(
    credentials: HTTPAuthorizationCredentials | None = bearer_credentials,
) -> AuthenticatedAccount:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTHENTICATION_REQUIRED", "message": "A bearer token is required."},
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = verify_access_token(credentials.credentials)
    except AuthenticationNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "AUTHENTICATION_NOT_CONFIGURED", "message": str(exc)},
        ) from exc
    except (InvalidTokenError, PyJWKClientError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_ACCESS_TOKEN", "message": "The access token is invalid."},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    return AuthenticatedAccount(
        user_id=claims["sub"],
        role=str(claims.get("role", "authenticated")),
        email=claims.get("email"),
    )


def require_feature_enabled(
    feature: Literal["shared_gpu_transcription", "meeting_notes", "meeting_assistant"],
) -> None:
    """Enforce optional capabilities at the API boundary, not only in client UI."""
    settings = get_settings()
    enabled = {
        "shared_gpu_transcription": settings.feature_shared_gpu_transcription_enabled,
        "meeting_notes": (
            settings.feature_meeting_notes_enabled and bool(settings.meeting_notes_base_url)
        ),
        "meeting_assistant": (
            settings.feature_meeting_assistant_enabled
            and bool(settings.meeting_notes_base_url)
            and bool(settings.meeting_assistant_owner_id)
        ),
    }[feature]
    if not enabled:
        label = feature.replace("_", " ")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FEATURE_DISABLED",
                "message": f"The {label} capability is disabled by release configuration.",
            },
        )

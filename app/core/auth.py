from functools import lru_cache
from typing import Any

import jwt
from jwt import InvalidTokenError, PyJWKClient, PyJWKClientError

from app.core.config import get_settings


class AuthenticationNotConfigured(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_keys=True, lifespan=300)


def verify_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    if not settings.supabase_url:
        raise AuthenticationNotConfigured("Supabase authentication is not configured.")

    issuer = f"{settings.supabase_url.rstrip('/')}/auth/v1"
    jwks_url = f"{issuer}/.well-known/jwks.json"
    signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token,
        signing_key.key,
        algorithms=["ES256", "RS256"],
        audience=settings.supabase_jwt_audience,
        issuer=issuer,
        options={"require": ["exp", "iss", "sub", "aud"]},
    )
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise InvalidTokenError("Token subject is missing.")
    return claims


def clear_jwks_cache() -> None:
    _jwks_client.cache_clear()


__all__ = ["AuthenticationNotConfigured", "PyJWKClientError", "verify_access_token"]

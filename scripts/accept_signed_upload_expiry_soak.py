#!/usr/bin/env python3
"""Prove Supabase rejects a signed-upload token after its actual expiry.

This is an intentionally long-running, local-only acceptance test. It creates a
signed-upload token against local Supabase, waits until the JWT exp claim plus a
small clock-skew allowance, then attempts the upload and requires HTTP rejection.
It never targets a hosted Supabase project and removes any synthetic object.
"""

from __future__ import annotations

import base64
import json
import os
import time
from urllib.parse import quote, urlparse
from uuid import uuid4

import httpx


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} before running this acceptance test.")
    return value


def token_expiry(token: str) -> int:
    parts = token.split(".")
    if len(parts) != 3:
        raise RuntimeError("Signed-upload token is not a three-part JWT.")
    payload_part = parts[1]
    payload_part += "=" * (-len(payload_part) % 4)
    payload = json.loads(base64.urlsafe_b64decode(payload_part))
    if not isinstance(payload, dict):
        raise RuntimeError("Signed-upload JWT payload must be a JSON object.")
    expires_at = payload.get("exp")
    if type(expires_at) is not int:
        raise RuntimeError("Signed-upload JWT does not contain an integer exp claim.")
    return expires_at


def main() -> int:
    base_url = required_env("SUPABASE_URL").rstrip("/")
    parsed = urlparse(base_url)
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit(
            "Refusing to run the two-hour expiry soak against a hosted Supabase URL; "
            "use the local Supabase URL from 'supabase status -o env'."
        )

    service_role_key = required_env("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.environ.get("SUPABASE_AUDIO_BUCKET", "meeting-audio").strip()
    object_path = f"p0-03-expiry-soak/{uuid4()}.aac"
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
    }

    with httpx.Client(base_url=base_url, headers=headers, timeout=30.0) as client:
        bucket_response = client.get(f"/storage/v1/bucket/{quote(bucket, safe='')}")
        bucket_response.raise_for_status()
        if bucket_response.json().get("public") is not False:
            raise RuntimeError("The meeting-audio bucket must remain private.")

        try:
            signed = client.post(
                (
                    f"/storage/v1/object/upload/sign/{quote(bucket, safe='')}/"
                    f"{quote(object_path, safe='/')}"
                ),
                json={"upsert": False},
            )
            signed.raise_for_status()
            token = signed.json().get("token")
            if not token:
                raise RuntimeError("Supabase Storage did not return a signed-upload token.")

            expires_at = token_expiry(str(token))
            remaining = expires_at - int(time.time())
            if not 7000 <= remaining <= 7230:
                raise RuntimeError(
                    "Expected the documented two-hour signed-upload lifetime; "
                    f"observed {remaining} seconds remaining."
                )

            print(
                f"Token issued with exp={expires_at}; waiting {remaining + 5}s "
                "before testing actual HTTP rejection."
            )
            while int(time.time()) < expires_at + 5:
                time.sleep(min(30, max(1, expires_at + 5 - int(time.time()))))

            response = client.put(
                (
                    f"/storage/v1/object/upload/sign/{quote(bucket, safe='')}/"
                    f"{quote(object_path, safe='/')}"
                ),
                params={"token": str(token)},
                content=b"phase0-expired-signed-upload-acceptance",
                headers={"Content-Type": "audio/aac"},
            )
            if 200 <= response.status_code < 300:
                raise RuntimeError(
                    f"Expired signed-upload token was accepted (HTTP {response.status_code})."
                )
            if response.status_code not in (400, 401, 403, 404, 409, 410):
                raise RuntimeError(
                    "Expired token rejection returned an unexpected status: "
                    f"HTTP {response.status_code}."
                )
            print(
                "PASS: Storage rejected the expired signed-upload token "
                f"(HTTP {response.status_code})."
            )
        finally:
            cleanup = client.request(
                "DELETE",
                f"/storage/v1/object/{quote(bucket, safe='')}",
                json={"prefixes": [object_path]},
            )
            if cleanup.status_code not in (200, 204):
                raise RuntimeError(
                    "Could not remove the synthetic expiry-soak object "
                    f"(HTTP {cleanup.status_code})."
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

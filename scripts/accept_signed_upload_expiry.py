#!/usr/bin/env python3
"""Verify Supabase signed-upload token expiry against an ephemeral local project.

The test uses only the local Supabase service-role key emitted by `supabase status`.
It creates one synthetic object, proves a fresh token works, proves an expired token
is rejected, and removes the synthetic object in a finally block.
"""

from __future__ import annotations

import os
import time
from urllib.parse import quote
from uuid import uuid4

import httpx


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Set {name} before running this acceptance test.")
    return value


def signed_upload_token(
    client: httpx.Client, bucket: str, object_path: str, expires_in: int
) -> str:
    response = client.post(
        f"/storage/v1/object/upload/sign/{quote(bucket, safe='')}/{quote(object_path, safe='/')}",
        json={"expiresIn": expires_in, "upsert": False},
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("token")
    if not token:
        raise RuntimeError("Supabase Storage did not return a signed-upload token.")
    return str(token)


def upload_with_token(
    client: httpx.Client, bucket: str, object_path: str, token: str
) -> httpx.Response:
    return client.put(
        f"/storage/v1/object/upload/sign/{quote(bucket, safe='')}/{quote(object_path, safe='/')}",
        params={"token": token},
        content=b"phase0-signed-upload-acceptance",
        headers={"Content-Type": "audio/aac"},
    )


def main() -> int:
    base_url = required_env("SUPABASE_URL").rstrip("/")
    service_role_key = required_env("SUPABASE_SERVICE_ROLE_KEY")
    bucket = os.environ.get("SUPABASE_AUDIO_BUCKET", "meeting-audio").strip()
    object_path = f"p0-03-acceptance/{uuid4()}.aac"
    expired_path = f"p0-03-acceptance/{uuid4()}-expired.aac"
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
    }

    with httpx.Client(base_url=base_url, headers=headers, timeout=20.0) as client:
        bucket_response = client.get(f"/storage/v1/bucket/{quote(bucket, safe='')}")
        bucket_response.raise_for_status()
        bucket_config = bucket_response.json()
        if bucket_config.get("public") is not False:
            raise RuntimeError("The meeting-audio bucket must remain private for Phase 0.")

        try:
            fresh_token = signed_upload_token(client, bucket, object_path, 30)
            fresh_upload = upload_with_token(client, bucket, object_path, fresh_token)
            if fresh_upload.status_code not in (200, 201):
                raise RuntimeError(
                    "A fresh signed-upload token was rejected "
                    f"(HTTP {fresh_upload.status_code})."
                )

            expired_token = signed_upload_token(client, bucket, expired_path, 1)
            time.sleep(2.2)
            expired_upload = upload_with_token(client, bucket, expired_path, expired_token)
            if 200 <= expired_upload.status_code < 300:
                raise RuntimeError(
                    "An expired signed-upload token was accepted; expected HTTP 4xx."
                )
            if expired_upload.status_code not in (400, 401, 403, 404, 410):
                raise RuntimeError(
                    "Expired-token rejection returned an unexpected status: "
                    f"HTTP {expired_upload.status_code}."
                )

            print("PASS: fresh signed-upload token accepted.")
            print(
                "PASS: expired signed-upload token rejected "
                f"(HTTP {expired_upload.status_code})."
            )
        finally:
            cleanup = client.delete(
                f"/storage/v1/object/{quote(bucket, safe='')}",
                json={"prefixes": [object_path]},
            )
            if cleanup.status_code not in (200, 204):
                raise RuntimeError(
                    "Could not remove the synthetic signed-upload acceptance object "
                    f"(HTTP {cleanup.status_code})."
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

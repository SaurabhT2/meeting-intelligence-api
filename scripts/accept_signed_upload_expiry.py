#!/usr/bin/env python3
"""Verify the local Supabase signed-upload contract for the private audio bucket.

Supabase documents signed-upload tokens as having a fixed two-hour lifetime. The
acceptance checks the issued JWT expiry claim, rejects use against another object
path, proves a fresh token can upload, and removes all synthetic objects.
Actual post-expiry rejection requires a two-hour soak and is tracked separately.
"""

from __future__ import annotations

import base64
import json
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
    client: httpx.Client, bucket: str, object_path: str
) -> str:
    response = client.post(
        f"/storage/v1/object/upload/sign/{quote(bucket, safe='')}/{quote(object_path, safe='/')}",
        json={"upsert": False},
    )
    response.raise_for_status()
    token = response.json().get("token")
    if not token:
        raise RuntimeError("Supabase Storage did not return a signed-upload token.")
    return str(token)


def verify_two_hour_expiry_claim(token: str) -> int:
    parts = token.split(".")
    if len(parts) != 3:
        raise RuntimeError("Signed-upload token is not a three-part JWT.")
    payload_part = parts[1]
    payload_part += "=" * (-len(payload_part) % 4)
    payload = json.loads(base64.urlsafe_b64decode(payload_part))
    expires_at = payload.get("exp")
    if not isinstance(expires_at, int):
        raise RuntimeError("Signed-upload JWT does not contain an integer exp claim.")
    remaining = expires_at - int(time.time())
    if not 7000 <= remaining <= 7230:
        raise RuntimeError(
            "Expected Supabase's documented two-hour signed-upload lifetime; "
            f"observed {remaining} seconds remaining."
        )
    return remaining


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
    wrong_path = f"p0-03-acceptance/{uuid4()}-wrong-path.aac"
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
            scoped_token = signed_upload_token(client, bucket, object_path)
            remaining = verify_two_hour_expiry_claim(scoped_token)
            wrong_path_upload = upload_with_token(client, bucket, wrong_path, scoped_token)
            if 200 <= wrong_path_upload.status_code < 300:
                raise RuntimeError(
                    "A signed-upload token was accepted for a different object path."
                )
            if wrong_path_upload.status_code not in (400, 401, 403, 404, 409, 410):
                raise RuntimeError(
                    "Wrong-path token rejection returned an unexpected status: "
                    f"HTTP {wrong_path_upload.status_code}."
                )

            fresh_token = signed_upload_token(client, bucket, object_path)
            verify_two_hour_expiry_claim(fresh_token)
            fresh_upload = upload_with_token(client, bucket, object_path, fresh_token)
            if fresh_upload.status_code not in (200, 201):
                raise RuntimeError(
                    "A fresh signed-upload token was rejected "
                    f"(HTTP {fresh_upload.status_code})."
                )

            print("PASS: meeting-audio bucket is private.")
            print(
                "PASS: signed-upload token carries the documented two-hour expiry "
                f"({remaining}s remaining)."
            )
            print(
                "PASS: signed-upload token rejected for a different object path "
                f"(HTTP {wrong_path_upload.status_code})."
            )
            print("PASS: fresh signed-upload token accepted for its intended object.")
            print("NOTE: post-expiry HTTP rejection requires a separate two-hour soak.")
        finally:
            cleanup = client.delete(
                f"/storage/v1/object/{quote(bucket, safe='')}",
                json={"prefixes": [object_path, wrong_path]},
            )
            if cleanup.status_code not in (200, 204):
                raise RuntimeError(
                    "Could not remove the synthetic signed-upload acceptance objects "
                    f"(HTTP {cleanup.status_code})."
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

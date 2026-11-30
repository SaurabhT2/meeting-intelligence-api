#!/usr/bin/env python3
"""Provision the documented private meeting-audio bucket in local Supabase CI only."""

from __future__ import annotations

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BUCKET = "meeting-audio"
FILE_SIZE_LIMIT = 52_428_800
ALLOWED_MIME_TYPES = [
    "audio/mpeg",
    "audio/mp4",
    "audio/m4a",
    "audio/x-m4a",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "audio/ogg",
    "audio/flac",
    "audio/aac",
    "audio/3gpp",
    "video/mp4",
]


def request(api_url: str, key: str, method: str, path: str, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(api_url.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=20) as response:
            payload = response.read()
            return response.status, json.loads(payload) if payload else {}
    except HTTPError as error:
        payload = error.read()
        try:
            parsed = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            parsed = {}
        return error.code, parsed


def verify_bucket(bucket: dict) -> None:
    if bucket.get("public") is not False:
        raise RuntimeError("Local meeting-audio bucket must be private.")
    if bucket.get("file_size_limit") != FILE_SIZE_LIMIT:
        raise RuntimeError("Local meeting-audio bucket has an unexpected file-size limit.")
    actual_types = set(bucket.get("allowed_mime_types") or [])
    if actual_types != set(ALLOWED_MIME_TYPES):
        raise RuntimeError(
            "Local meeting-audio bucket MIME allowlist differs from the test project."
        )


def main() -> int:
    api_url = (
        os.environ.get("API_URL")
        or os.environ.get("SUPABASE_URL")
        or ""
    ).strip()
    service_role_key = (
        os.environ.get("SERVICE_ROLE_KEY")
        or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        or os.environ.get("SECRET_KEY")
        or ""
    ).strip()
    if not api_url or not service_role_key:
        raise SystemExit(
            "Run with the local API URL and service-role/secret key from supabase status."
        )

    path = f"/storage/v1/bucket/{BUCKET}"
    status, existing = request(api_url, service_role_key, "GET", path)
    if status == 404:
        status, _ = request(
            api_url,
            service_role_key,
            "POST",
            "/storage/v1/bucket",
            {
                "id": BUCKET,
                "name": BUCKET,
                "public": False,
                "file_size_limit": FILE_SIZE_LIMIT,
                "allowed_mime_types": ALLOWED_MIME_TYPES,
            },
        )
        if status not in (200, 201):
            raise RuntimeError(f"Could not create local private audio bucket (HTTP {status}).")
        status, existing = request(api_url, service_role_key, "GET", path)

    if status != 200:
        raise RuntimeError(f"Could not inspect local meeting-audio bucket (HTTP {status}).")
    verify_bucket(existing)
    print("PASS: local meeting-audio bucket matches the private 50 MiB test-project configuration.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

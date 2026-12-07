from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

import httpx


class SupabaseStorage:
    """Private Supabase Storage adapter using server-only credentials."""

    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        bucket: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not supabase_url or not service_role_key or not bucket:
            raise ValueError("Supabase URL, service-role key, and bucket are required.")
        self.bucket = bucket
        headers = {
            "apikey": service_role_key,
            "Authorization": f"Bearer {service_role_key}",
        }
        self._client = client or httpx.Client(
            base_url=f"{supabase_url.rstrip('/')}/storage/v1",
            headers=headers,
            timeout=60.0,
        )
        if client is not None:
            self._client.headers.update(headers)

    def close(self) -> None:
        self._client.close()

    def ensure_bucket(
        self,
        file_size_limit: int,
        allowed_mime_types: list[str],
    ) -> None:
        bucket_config = {
            "id": self.bucket,
            "name": self.bucket,
            "public": False,
            "file_size_limit": file_size_limit,
            "allowed_mime_types": allowed_mime_types,
        }
        existing = self._client.get(f"/bucket/{quote(self.bucket, safe='')}")
        if existing.status_code == 404:
            response = self._client.post("/bucket", json=bucket_config)
        else:
            existing.raise_for_status()
            response = self._client.put(
                f"/bucket/{quote(self.bucket, safe='')}",
                json=bucket_config,
            )
        response.raise_for_status()

    def create_upload_url(self, object_path: str) -> dict[str, str]:
        response = self._client.post(
            f"/object/upload/sign/{quote(self.bucket, safe='')}/{quote(object_path, safe='/')}",
            headers={"x-upsert": "false"},
        )
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Supabase Storage returned an invalid signed-upload response.")

        # The Storage REST API returns {"url": "...?token=..."}. The SDK
        # derives the token from that URL; keep the older field variants as
        # compatibility fallbacks for existing mocks or alternate gateways.
        raw_signed_url = payload.get("url") or payload.get("signedURL") or payload.get("signedUrl")
        if not isinstance(raw_signed_url, str) or not raw_signed_url:
            raise RuntimeError("Supabase Storage did not return a signed upload URL.")

        base_url = str(self._client.base_url).rstrip("/")
        if raw_signed_url.startswith(("http://", "https://")):
            signed_url = raw_signed_url
        elif raw_signed_url.startswith("/"):
            signed_url = f"{base_url}{raw_signed_url}"
        else:
            signed_url = f"{base_url}/{raw_signed_url.lstrip('/')}"

        token = payload.get("token")
        if not isinstance(token, str) or not token:
            token = parse_qs(urlsplit(signed_url).query).get("token", [None])[0]
        if not token:
            raise RuntimeError("Supabase Storage signed upload URL did not include a token.")

        return {"signed_url": signed_url, "token": token, "path": object_path}

    def create_signed_download_url(
        self, object_path: str, expires_in_seconds: int = 900
    ) -> dict[str, Any]:
        response = self._client.post(
            f"/object/sign/{quote(self.bucket, safe='')}/{quote(object_path, safe='/')}",
            json={"expiresIn": expires_in_seconds},
        )
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Supabase Storage returned an invalid signed-download response.")
        raw_url = payload.get("signedURL") or payload.get("signedUrl") or payload.get("url")
        if not isinstance(raw_url, str) or not raw_url:
            raise RuntimeError("Supabase Storage did not return a signed download URL.")
        base_url = str(self._client.base_url).rstrip("/")
        if raw_url.startswith(("http://", "https://")):
            signed_url = raw_url
        elif raw_url.startswith("/"):
            signed_url = f"{base_url}{raw_url}"
        else:
            signed_url = f"{base_url}/{raw_url.lstrip('/')}"
        return {"signed_url": signed_url, "expires_in_seconds": expires_in_seconds}

    def object_exists(self, object_path: str) -> bool:
        response = self._client.get(
            f"/object/info/{quote(self.bucket, safe='')}/{quote(object_path, safe='/')}"
        )
        if response.status_code in {400, 404}:
            try:
                payload: Any = response.json()
            except ValueError:
                payload = {}
            if isinstance(payload, dict):
                code = payload.get("code")
                legacy_code = payload.get("error")
                message = str(payload.get("message", "")).strip().lower()
                embedded_status = str(
                    payload.get("statusCode") or payload.get("httpStatusCode") or ""
                )
                if code == "NoSuchKey":
                    return False
                if (
                    legacy_code == "not_found"
                    and message == "object not found"
                    and embedded_status == "404"
                ):
                    return False
            if response.status_code == 404 and not isinstance(payload, dict):
                return False
            if response.status_code == 404 and not payload:
                return False
        response.raise_for_status()
        return True

    def download(self, object_path: str, destination: Path) -> None:
        with self._client.stream(
            "GET",
            f"/object/{quote(self.bucket, safe='')}/{quote(object_path, safe='/')}",
        ) as response:
            response.raise_for_status()
            with destination.open("wb") as output:
                for chunk in response.iter_bytes():
                    output.write(chunk)

    def list_objects(
        self,
        prefix: str,
        limit: int = 1000,
        cursor: str | None = None,
        with_delimiter: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "prefix": f"{prefix.strip('/')}/" if prefix.strip("/") else "",
            "limit": limit,
            "with_delimiter": with_delimiter,
        }
        if cursor:
            payload["cursor"] = cursor
        response = self._client.post(
            f"/object/list-v2/{quote(self.bucket, safe='')}",
            json=payload,
        )
        response.raise_for_status()
        result: Any = response.json()
        if not isinstance(result, dict) or not isinstance(result.get("objects"), list):
            raise RuntimeError("Supabase Storage returned an invalid cursor-list response.")
        return result

    def delete(self, object_path: str) -> None:
        response = self._client.request(
            "DELETE",
            f"/object/{quote(self.bucket, safe='')}",
            json={"prefixes": [object_path]},
        )
        if response.status_code == 404:
            return
        response.raise_for_status()

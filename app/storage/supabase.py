from pathlib import Path
from typing import Any
from urllib.parse import quote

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
        payload: dict[str, Any] = response.json()
        signed_url = payload.get("signedURL") or payload.get("signedUrl")
        token = payload.get("token")
        if not signed_url or not token:
            raise RuntimeError("Supabase Storage did not return a signed upload URL and token.")
        if signed_url.startswith("/"):
            signed_url = f"{str(self._client.base_url).rstrip('/')}{signed_url}"
        return {"signed_url": signed_url, "token": token, "path": object_path}

    def object_exists(self, object_path: str) -> bool:
        response = self._client.head(
            f"/object/info/{quote(self.bucket, safe='')}/{quote(object_path, safe='/')}"
        )
        if response.status_code == 404:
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

    def delete(self, object_path: str) -> None:
        response = self._client.delete(
            f"/object/{quote(self.bucket, safe='')}",
            json={"prefixes": [object_path]},
        )
        response.raise_for_status()

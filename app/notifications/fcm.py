from typing import Any

import httpx


class FCMNotifier:
    """Optional Firebase HTTP v1 sender for user-enabled Android push subscriptions."""

    SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

    def __init__(
        self,
        project_id: str,
        credentials: Any,
        client: httpx.Client | None = None,
        request_factory: Any | None = None,
    ) -> None:
        self.project_id = project_id
        self.credentials = credentials
        self.client = client or httpx.Client(timeout=15.0)
        self._owns_client = client is None
        if request_factory is None:
            from google.auth.transport.requests import Request

            request_factory = Request
        self.request_factory = request_factory

    @classmethod
    def from_service_account_json(
        cls,
        project_id: str,
        service_account_json: str,
        client: httpx.Client | None = None,
    ) -> "FCMNotifier":
        import json

        from google.oauth2.service_account import Credentials

        try:
            info = json.loads(service_account_json)
        except json.JSONDecodeError as exc:
            raise ValueError("FCM service account configuration is not valid JSON.") from exc
        credentials = Credentials.from_service_account_info(info, scopes=[cls.SCOPE])
        return cls(project_id, credentials, client=client)

    def send(self, token: str, data: dict[str, str]) -> None:
        if not token.strip():
            return
        self.credentials.refresh(self.request_factory())
        access_token = self.credentials.token
        if not access_token:
            raise RuntimeError("Firebase did not return an access token.")
        response = self.client.post(
            f"https://fcm.googleapis.com/v1/projects/{self.project_id}/messages:send",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"message": {"token": token, "data": data}},
        )
        response.raise_for_status()

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

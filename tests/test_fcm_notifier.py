import json

import httpx

from app.notifications.fcm import FCMNotifier


class FakeCredentials:
    token = "oauth-access-token"

    def __init__(self) -> None:
        self.refreshed = False

    def refresh(self, _request) -> None:
        self.refreshed = True


def test_fcm_notifier_sends_data_message_with_oauth_bearer():
    requests: list[httpx.Request] = []
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: (requests.append(request) or httpx.Response(200, json={"name": "sent"}))
        )
    )
    credentials = FakeCredentials()
    notifier = FCMNotifier(
        "firebase-project",
        credentials,
        client=client,
        request_factory=lambda: object(),
    )

    notifier.send(
        "device-token",
        {"notification_id": "n-1", "title": "Transcription complete"},
    )

    assert credentials.refreshed is True
    assert requests[0].url.path.endswith("/projects/firebase-project/messages:send")
    assert requests[0].headers["authorization"] == "Bearer oauth-access-token"
    assert json.loads(requests[0].content) == {
        "message": {
            "token": "device-token",
            "data": {
                "notification_id": "n-1",
                "title": "Transcription complete",
            },
        }
    }
    client.close()

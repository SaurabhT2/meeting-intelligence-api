from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import create_app


def make_client():
    application = create_app()

    @application.get("/_test/http-error")
    async def http_error():
        raise HTTPException(status_code=409, detail="test conflict")

    @application.post("/_test/validation-error")
    async def validation_error(count: int):
        return {"count": count}

    @application.get("/_test/unhandled-error")
    async def unhandled_error():
        raise RuntimeError("private internal detail")

    return TestClient(application, raise_server_exceptions=False)


def test_http_errors_include_stable_code_retryability_and_request_id():
    response = make_client().get(
        "/_test/http-error",
        headers={"X-Request-ID": "p0-test-request-1"},
    )

    assert response.status_code == 409
    assert response.headers["x-request-id"] == "p0-test-request-1"
    assert response.json()["error"] == {
        "code": "HTTP_409",
        "message": "test conflict",
        "retryable": False,
    }
    assert response.json()["detail"] == "test conflict"


def test_validation_errors_are_structured_and_do_not_echo_input_values():
    response = make_client().post("/_test/validation-error?count=not-an-int")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert response.json()["error"]["retryable"] is False
    assert "input" not in response.text


def test_unhandled_errors_hide_internal_details_and_are_retryable():
    response = make_client().get("/_test/unhandled-error")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert response.json()["error"]["retryable"] is True
    assert "private internal detail" not in response.text

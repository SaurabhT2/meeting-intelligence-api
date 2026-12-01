import base64
import json

import pytest

from scripts.accept_signed_upload_expiry_soak import token_expiry


def make_token(payload: dict) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8"))
    return f"header.{encoded.decode('ascii').rstrip('=')}.signature"


def test_token_expiry_reads_integer_exp_claim() -> None:
    assert token_expiry(make_token({"exp": 1_900_000_000})) == 1_900_000_000


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        "header.!.signature",
        make_token({}),
        make_token([]),
        make_token(None),
        make_token({"exp": "1900000000"}),
        make_token({"exp": True}),
        make_token({"exp": 1900000000.0}),
    ],
)
def test_token_expiry_rejects_malformed_or_non_integer_exp_claim(token: str) -> None:
    with pytest.raises((RuntimeError, ValueError, json.JSONDecodeError)):
        token_expiry(token)

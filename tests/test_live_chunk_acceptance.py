import pytest

from scripts.accept_live_chunk_pipeline import chunk_windows


@pytest.mark.parametrize(
    ("duration", "chunk_seconds", "expected"),
    [
        (1.0, 30, [(0, 1.0)]),
        (30.0, 30, [(0, 30.0)]),
        (30.5, 30, [(0, 30.5)]),
        (31.5, 30, [(0, 30.0), (30, 1.5)]),
        (60.5, 30, [(0, 30.0), (30, 30.5)]),
        (75.0, 30, [(0, 30.0), (30, 30.0), (60, 15.0)]),
    ],
)
def test_chunk_windows_preserve_entire_audio_without_subsecond_tail(
    duration: float,
    chunk_seconds: int,
    expected: list[tuple[float, float]],
) -> None:
    windows = chunk_windows(duration, chunk_seconds)
    assert windows == expected
    assert sum(length for _, length in windows) == pytest.approx(duration)
    assert all(length >= 1.0 for _, length in windows)


@pytest.mark.parametrize("status_code", [200, 201])
def test_acceptance_allows_new_storage_upload_statuses(status_code: int) -> None:
    import httpx

    from scripts.accept_live_chunk_pipeline import require_http_status

    require_http_status(httpx.Response(status_code), {200, 201}, "Storage chunk upload")


@pytest.mark.parametrize("status_code", [200, 201, 204])
def test_acceptance_allows_successful_chunk_row_insert_statuses(status_code: int) -> None:
    import httpx

    from scripts.accept_live_chunk_pipeline import require_http_status

    require_http_status(
        httpx.Response(status_code),
        {200, 201, 204},
        "Live chunk row insert",
    )


@pytest.mark.parametrize("status_code", [204, 409, 500])
def test_acceptance_rejects_unexpected_storage_upload_status(status_code: int) -> None:
    import httpx

    from scripts.accept_live_chunk_pipeline import require_http_status

    with pytest.raises(RuntimeError, match="Storage chunk upload returned unexpected HTTP"):
        require_http_status(httpx.Response(status_code), {200, 201}, "Storage chunk upload")


@pytest.mark.parametrize("status_code", [409, 500])
def test_acceptance_rejects_duplicate_or_failed_chunk_row_insert(status_code: int) -> None:
    import httpx

    from scripts.accept_live_chunk_pipeline import require_http_status

    with pytest.raises(RuntimeError, match="Live chunk row insert returned unexpected HTTP"):
        require_http_status(
            httpx.Response(status_code),
            {200, 201, 204},
            "Live chunk row insert",
        )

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

import pytest

from scripts.measure_gpu_vram import parse_gpu_metrics


def test_parse_gpu_metrics_returns_typed_memory_and_utilization() -> None:
    assert parse_gpu_metrics("8192, 4096, 4096, 73") == (8192, 4096, 4096, 73.0)


@pytest.mark.parametrize(
    "output",
    [
        "",
        "8192,4096,4096",
        "8192,4096,4096,73,extra",
        "unknown,4096,4096,73",
        "8192,unknown,4096,73",
        "8192,4096,unknown,73",
        "8192,4096,4096,unknown",
        "8192,-1,8193,73",
        "8192,4096,4096,101",
        "8192,4096,4096,nan",
    ],
)
def test_parse_gpu_metrics_rejects_malformed_or_out_of_range_values(output: str) -> None:
    with pytest.raises(ValueError):
        parse_gpu_metrics(output)

import time
from types import SimpleNamespace

from app.jobs.live_chunk_repository import ClaimedLiveChunk
from app.worker.live_chunks import LiveChunkWorker
from app.worker.processor import ProcessingError


class FakeRepository:
    def __init__(self, claimed):
        self.claimed = claimed
        self.completed = None
        self.failed = None
        self.renew_count = 0
        self.renew_error = None

    def claim_next(self, _worker_id, _lease_seconds):
        return self.claimed

    def renew_lease(self, *_args):
        self.renew_count += 1
        if self.renew_error is not None:
            raise self.renew_error

    def complete(self, claimed, worker_id, result, segments):
        self.completed = (claimed, worker_id, result, segments)

    def fail(self, claimed, worker_id, code, retryable, delay):
        self.failed = (claimed, worker_id, code, retryable, delay)


class FakeProcessor:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    def process(self, claimed):
        assert claimed.audio_object_path.endswith(".aac")
        if self.error:
            raise self.error
        return self.result


def claimed_chunk():
    return ClaimedLiveChunk(
        session_id="session-1",
        chunk_index=2,
        owner_id="owner-1",
        audio_object_path="live/owner-1/session-1/2.aac",
        start_seconds=60.0,
        duration_seconds=30.0,
        attempt_count=1,
        max_attempts=3,
        language="en",
        requested_model="large-v3",
        previous_text="previous chunk",
    )


def test_live_worker_offsets_segment_and_word_timestamps(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.worker.live_chunks.get_settings",
        lambda: SimpleNamespace(
            worker_heartbeat_seconds=60,
            worker_lease_seconds=300,
            worker_retry_delay_seconds=30,
        ),
    )
    repository = FakeRepository(claimed_chunk())
    processor = FakeProcessor(
        {
            "text": "hello world",
            "language": "en",
            "language_probability": 0.98,
            "segments": [
                {
                    "start": 0.5,
                    "end": 2.0,
                    "text": "hello world",
                    "words": [{"start": 0.5, "end": 1.0, "word": "hello"}],
                }
            ],
        }
    )
    worker = LiveChunkWorker(repository, processor, worker_id="live-test")

    assert worker.run_once() is True
    segments = repository.completed[3]
    assert segments[0]["start"] == 60.5
    assert segments[0]["end"] == 62.0
    assert segments[0]["words"][0]["start"] == 60.5
    assert segments[0]["words"][0]["end"] == 61.0


def test_live_worker_records_retryable_processing_error(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.worker.live_chunks.get_settings",
        lambda: SimpleNamespace(
            worker_heartbeat_seconds=60,
            worker_lease_seconds=300,
            worker_retry_delay_seconds=30,
        ),
    )
    repository = FakeRepository(claimed_chunk())
    processor = FakeProcessor(error=ProcessingError("WHISPER_INFERENCE_FAILED", retryable=True))
    worker = LiveChunkWorker(repository, processor, worker_id="live-test")

    assert worker.run_once() is True
    assert repository.failed[2:] == ("WHISPER_INFERENCE_FAILED", True, 30)


def test_live_worker_returns_false_when_no_chunk_is_queued(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.worker.live_chunks.get_settings",
        lambda: SimpleNamespace(
            worker_heartbeat_seconds=60,
            worker_lease_seconds=300,
            worker_retry_delay_seconds=30,
        ),
    )
    worker = LiveChunkWorker(FakeRepository(None), FakeProcessor(), worker_id="live-test")
    assert worker.run_once() is False


def test_absolute_segments_preserve_timestamps_when_words_are_missing() -> None:
    result = LiveChunkWorker._absolute_segments(
        [{"start": 1.0, "end": 2.0, "text": "ok"}],
        30.0,
    )
    assert result == [{"start": 31.0, "end": 32.0, "text": "ok"}]



def test_live_worker_renews_lease_during_long_running_inference(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.worker.live_chunks.get_settings",
        lambda: SimpleNamespace(
            worker_heartbeat_seconds=0.01,
            worker_lease_seconds=1,
            worker_retry_delay_seconds=0.01,
        ),
    )
    repository = FakeRepository(claimed_chunk())

    class SlowProcessor(FakeProcessor):
        def process(self, claimed):
            time.sleep(0.05)
            return {
                "text": "long inference completed",
                "language": "en",
                "language_probability": 0.99,
                "segments": [],
            }

    worker = LiveChunkWorker(repository, SlowProcessor(), worker_id="live-long-running")

    assert worker.run_once() is True
    assert repository.renew_count >= 1
    assert repository.completed is not None


def test_live_worker_does_not_commit_after_lease_renewal_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.worker.live_chunks.get_settings",
        lambda: SimpleNamespace(
            worker_heartbeat_seconds=0.01,
            worker_lease_seconds=1,
            worker_retry_delay_seconds=0.01,
        ),
    )
    repository = FakeRepository(claimed_chunk())
    repository.renew_error = RuntimeError("simulated lease renewal failure")

    class SlowProcessor(FakeProcessor):
        def process(self, claimed):
            time.sleep(0.05)
            return {
                "text": "must not be committed",
                "language": "en",
                "language_probability": 0.99,
                "segments": [],
            }

    worker = LiveChunkWorker(repository, SlowProcessor(), worker_id="live-lease-lost")

    assert worker.run_once() is True
    assert repository.renew_count >= 1
    assert repository.completed is None
    assert repository.failed is None

from app.worker.scheduler import PriorityWorkerScheduler


class FakeWorker:
    def __init__(self, name, result, calls):
        self.name = name
        self.result = result
        self.calls = calls

    def run_once(self):
        self.calls.append(self.name)
        return self.result


def test_scheduler_uses_live_then_interactive_then_batch_priority() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("live", True, calls),
            FakeWorker("assistant", True, calls),
            FakeWorker("notes", True, calls),
            FakeWorker("transcription", True, calls),
        ]
    )

    assert scheduler.run_once() is True
    assert calls == ["live"]


def test_scheduler_falls_through_only_when_higher_priority_queue_is_empty() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("live", False, calls),
            FakeWorker("assistant", False, calls),
            FakeWorker("notes", True, calls),
            FakeWorker("transcription", True, calls),
        ]
    )

    assert scheduler.run_once() is True
    assert calls == ["live", "assistant", "notes"]


def test_scheduler_returns_false_when_all_queues_are_empty() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("live", False, calls),
            FakeWorker("transcription", False, calls),
        ]
    )

    assert scheduler.run_once() is False
    assert calls == ["live", "transcription"]


def test_scheduler_ignores_disabled_workers() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler([None, FakeWorker("batch", True, calls)])

    assert scheduler.run_once() is True
    assert calls == ["batch"]

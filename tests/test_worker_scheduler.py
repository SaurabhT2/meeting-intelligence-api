from app.worker.scheduler import PriorityWorkerScheduler


class FakeWorker:
    def __init__(self, name, result, calls):
        self.name = name
        self.result = result
        self.calls = calls

    def run_once(self):
        self.calls.append(self.name)
        return self.result


def test_api_scheduler_prioritizes_interactive_assistant_jobs_over_notes() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", True, calls),
            FakeWorker("notes", True, calls),
        ]
    )

    assert scheduler.run_once() is True
    assert calls == ["assistant"]


def test_api_scheduler_falls_through_to_notes_only_when_assistant_queue_is_empty() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", False, calls),
            FakeWorker("notes", True, calls),
        ]
    )

    assert scheduler.run_once() is True
    assert calls == ["assistant", "notes"]


def test_scheduler_returns_false_when_all_queues_are_empty() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", False, calls),
            FakeWorker("notes", False, calls),
        ]
    )

    assert scheduler.run_once() is False
    assert calls == ["assistant", "notes"]


def test_scheduler_ignores_disabled_workers() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler([None, FakeWorker("batch", True, calls)])

    assert scheduler.run_once() is True
    assert calls == ["batch"]


def test_scheduler_serializes_concurrent_dispatch_calls() -> None:
    from threading import Event, Lock, Thread

    active = 0
    max_active = 0
    guard = Lock()
    first_started = Event()
    second_call_started = Event()
    release_worker = Event()

    class BlockingWorker:
        def run_once(self) -> bool:
            nonlocal active, max_active
            with guard:
                active += 1
                max_active = max(max_active, active)
                first_started.set()
            release_worker.wait(timeout=2)
            with guard:
                active -= 1
            return True

    scheduler = PriorityWorkerScheduler([BlockingWorker()])
    first = Thread(target=scheduler.run_once)
    second = Thread(target=lambda: (second_call_started.set(), scheduler.run_once()))

    first.start()
    assert first_started.wait(timeout=1)
    second.start()
    assert second_call_started.wait(timeout=1)
    release_worker.set()
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert max_active == 1


def test_scheduler_bounds_notes_starvation_under_continuous_assistant_backlog() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", True, calls),
            FakeWorker("notes", True, calls),
        ],
        max_consecutive_priority_jobs=2,
    )

    assert [scheduler.run_once() for _ in range(4)] == [True, True, True, True]
    assert calls == ["assistant", "assistant", "notes", "assistant"]


def test_scheduler_rotates_lower_priority_queues_after_each_priority_streak() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", True, calls),
            FakeWorker("notes", True, calls),
            FakeWorker("batch", True, calls),
        ],
        max_consecutive_priority_jobs=1,
    )

    assert [scheduler.run_once() for _ in range(4)] == [True, True, True, True]
    assert calls == ["assistant", "notes", "assistant", "batch"]


def test_scheduler_falls_back_to_assistant_when_lower_queues_are_empty() -> None:
    calls = []
    scheduler = PriorityWorkerScheduler(
        [
            FakeWorker("assistant", True, calls),
            FakeWorker("notes", False, calls),
        ],
        max_consecutive_priority_jobs=1,
    )

    assert [scheduler.run_once() for _ in range(3)] == [True, True, True]
    assert calls == ["assistant", "notes", "assistant", "notes", "assistant"]


def test_scheduler_requires_positive_priority_streak() -> None:
    import pytest

    with pytest.raises(ValueError, match="max_consecutive_priority_jobs"):
        PriorityWorkerScheduler([], max_consecutive_priority_jobs=0)

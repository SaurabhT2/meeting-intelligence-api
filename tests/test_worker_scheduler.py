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

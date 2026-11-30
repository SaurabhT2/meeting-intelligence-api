from threading import BoundedSemaphore
from typing import Protocol


class RunnableWorker(Protocol):
    def run_once(self) -> bool: ...


class PriorityWorkerScheduler:
    """Serializes model work and checks workers in strict priority order."""

    def __init__(self, workers: list[RunnableWorker | None]) -> None:
        self._workers = tuple(worker for worker in workers if worker is not None)
        self._gpu_slot = BoundedSemaphore(value=1)

    def run_once(self) -> bool:
        for worker in self._workers:
            # A single permit prevents concurrent local inference if a future
            # runner invokes this scheduler from more than one thread.
            with self._gpu_slot:
                if worker.run_once():
                    return True
        return False

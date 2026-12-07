from threading import BoundedSemaphore
from typing import Protocol


class RunnableWorker(Protocol):
    def run_once(self) -> bool: ...


class PriorityWorkerScheduler:
    """Prioritize interactive work while bounding starvation of lower-priority queues."""

    def __init__(
        self,
        workers: list[RunnableWorker | None],
        *,
        max_consecutive_priority_jobs: int = 3,
    ) -> None:
        if max_consecutive_priority_jobs < 1:
            raise ValueError("max_consecutive_priority_jobs must be positive.")
        self._workers = tuple(worker for worker in workers if worker is not None)
        self._lower_workers = tuple(range(1, len(self._workers)))
        self._max_priority_streak = max_consecutive_priority_jobs
        self._priority_streak = 0
        self._lower_cursor = 0
        self._gpu_slot = BoundedSemaphore(value=1)

    def run_once(self) -> bool:
        if not self._lower_workers:
            order = (0,) if self._workers else ()
        else:
            rotated_lower = (
                self._lower_workers[self._lower_cursor :]
                + self._lower_workers[: self._lower_cursor]
            )
            order = (
                (*rotated_lower, 0)
                if self._priority_streak >= self._max_priority_streak
                else (0, *rotated_lower)
            )

        for index in order:
            worker = self._workers[index]
            # A single permit prevents concurrent local inference if a future
            # runner invokes this scheduler from more than one thread.
            with self._gpu_slot:
                if worker.run_once():
                    if index == 0:
                        self._priority_streak += 1
                    else:
                        self._priority_streak = 0
                        self._lower_cursor = (
                            self._lower_workers.index(index) + 1
                        ) % len(self._lower_workers)
                    return True
        return False

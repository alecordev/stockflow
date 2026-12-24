"""Where runs execute: in a process pool of the API, or in separate Celery workers."""

from __future__ import annotations

import logging
import multiprocessing
import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import connection
from multiprocessing.process import BaseProcess
from typing import Literal, Protocol

import redis
from celery import Celery
from kombu.exceptions import OperationalError

from stockflow_jobs import Store
from stockflow_jobs.execution import HEARTBEAT_SECONDS, execute, ready, warm_up
from stockflow_jobs.queue import QUEUE, RUN_TASK, RUNS_PER_PROCESS

from .settings import Settings

log = logging.getLogger(__name__)
#: Six missed heartbeats: the worker was killed or its machine is gone.
SILENT_SECONDS = 6 * HEARTBEAT_SECONDS
#: Time that cancelled runs get to stop by themselves when the API ends.
CLOSE_SECONDS = 10
#: A run that waits longer may have lost its message, if the queue is empty.
LOST_SECONDS = 30


class QueueUnavailable(Exception):
    """The run could not be handed to a worker."""


class Runner(Protocol):
    name: Literal["local", "celery"]

    def start(self) -> None:
        """Deal with the runs that an earlier process left unfinished."""

    def submit(self, run_id: str) -> None:
        """Hand over a queued run. Raises :class:`QueueUnavailable`."""

    def maintain(self) -> None:
        """Called every few seconds."""

    def close(self) -> None:
        """Called at shutdown."""


class LocalRunner:
    """Owns a pool of processes. Only one API process may use the data folder."""

    name: Literal["local", "celery"] = "local"

    def __init__(self, store: Store, settings: Settings) -> None:
        self.store = store
        self.settings = settings
        self._lock = threading.Lock()
        self._again: set[str] = set()  # runs that were waiting when a pool broke
        self._closing = False
        self._unfinished = 0
        self._executed = 0  # by the present pool
        # A pool reports the end of a run while it holds its own lock, which `submit` needs too.
        self._reports = ThreadPoolExecutor(1, thread_name_prefix="run-reports")
        self._pool = self._new_pool()

    def _new_pool(self) -> ProcessPoolExecutor:
        # "spawn" behaves the same on every platform and is safe with threads.
        pool = ProcessPoolExecutor(
            self.settings.workers, multiprocessing.get_context("spawn"), initializer=warm_up
        )
        # Start every worker now: importing SciPy would otherwise delay the first runs.
        for _ in range(self.settings.workers):
            pool.submit(ready)
        return pool

    def start(self) -> None:
        for run_id in self.store.active_runs():
            self.store.finish_run(run_id, "failed", "Failed", "interrupted by a server restart")

    def submit(self, run_id: str) -> None:
        arguments = (run_id, str(self.store.folder), self.settings.run_timeout_seconds)
        with self._lock:
            if self._closing:  # a new pool would outlive the application
                raise QueueUnavailable("the server is stopping")
            try:
                future = self._pool.submit(execute, *arguments)
            except BrokenProcessPool:
                self._pool = self._new_pool()
                self._executed = 0
                future = self._pool.submit(execute, *arguments)
            self._unfinished += 1
        future.add_done_callback(lambda done: self._reports.submit(self._finished, run_id, done))

    def _finished(self, run_id: str, future: Future[None]) -> None:
        with self._lock:
            self._unfinished -= 1
            self._executed += 1
        if future.cancelled():
            return
        error = future.exception()
        if error is None:
            self._again.discard(run_id)
        elif not self._closing:  # the process died, for example when out of memory
            log.error("worker for run %s stopped: %r", run_id, error)
            if self._waited(run_id) and run_id not in self._again:
                # One process that dies takes the whole pool with it. Runs that had not begun get
                # a second chance, but only one: they may be the reason.
                self._again.add(run_id)
                try:
                    self.submit(run_id)
                    return
                except (QueueUnavailable, RuntimeError):  # the API is closing
                    pass
            self._again.discard(run_id)
            self.store.finish_run(run_id, "failed", "Failed", "the worker process stopped")

    def _waited(self, run_id: str) -> bool:
        row = self.store.run(run_id)
        return row is not None and row["status"] == "queued"

    def maintain(self) -> None:
        """Replace processes that did much work. The pool itself reports those that die.

        Only while nothing runs. ``max_tasks_per_child`` of the executor is no alternative: with
        Python 3.13 it stopped starting runs in every trial.
        """
        with self._lock:
            enough = self._executed >= RUNS_PER_PROCESS * self.settings.workers
            if self._closing or self._unfinished or not enough:
                return
            old, self._pool = self._pool, self._new_pool()
            self._executed = 0
        old.shutdown(wait=False)

    def close(self) -> None:
        with self._lock:
            self._closing = True
        for run_id in self.store.active_runs():
            self.store.request_cancel(run_id)
        # The executor has no public way to end its processes before Python 3.14.
        processes = list((getattr(self._pool, "_processes", None) or {}).values())
        self._pool.shutdown(wait=False, cancel_futures=True)
        _end(processes, CLOSE_SECONDS)
        self._reports.shutdown(cancel_futures=True)
        for run_id in self.store.active_runs():
            self.store.finish_run(run_id, "cancelled", "Cancelled by a server shutdown")


def _end(processes: Sequence[BaseProcess], seconds: float) -> None:
    """Wait for processes, and kill those that do not end in time."""
    waiting = {process.sentinel: process for process in processes}
    end = time.monotonic() + seconds
    while waiting and (left := end - time.monotonic()) > 0:
        for sentinel in connection.wait(list(waiting), left):
            del waiting[sentinel]  # type: ignore[arg-type]
    for process in waiting.values():
        log.warning("process %s did not stop in time and is killed", process.pid)
        process.kill()


class CeleryRunner:
    """Sends runs to workers that live on their own; API restarts do not affect them."""

    name: Literal["local", "celery"] = "celery"

    def __init__(self, store: Store, app: Celery, client: redis.Redis) -> None:
        self.store = store
        self._app = app
        self._client = client
        self._checked = time.time()  # not monotonic, which can stand still while a computer sleeps

    def start(self) -> None:
        """Send waiting runs again, in case Redis lost them. Duplicates are ignored by workers."""
        self._send(self.store.active_runs("queued"))

    def _send(self, run_ids: Sequence[str]) -> None:
        for run_id in run_ids:
            try:
                self.submit(run_id)
            except QueueUnavailable:
                log.exception("Redis is not reachable: waiting runs were not sent again")
                return

    def submit(self, run_id: str) -> None:
        try:
            self._app.send_task(RUN_TASK, [run_id], task_id=run_id)
        except OperationalError as error:
            raise QueueUnavailable(str(error)) from error

    def maintain(self) -> None:
        late = time.time() - self._checked > SILENT_SECONDS
        self._checked = time.time()
        if late:  # the computer slept: workers get a round to show that they are alive
            return
        for run_id in self.store.fail_abandoned(SILENT_SECONDS):
            log.error("run %s failed: its worker stopped responding", run_id)
        waiting = self.store.waiting_runs(LOST_SECONDS)
        if waiting and not self._client.llen(QUEUE):
            log.warning("%d waiting runs are sent again: the queue is empty", len(waiting))
            self._send(waiting)

    def close(self) -> None:
        self._app.close()

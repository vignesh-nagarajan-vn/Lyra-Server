"""Priority lanes for model slots and the background job runner."""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .store import Store

log = logging.getLogger("lyrad.scheduler")

CLASS_RANK = {"owner": 0, "friends": 1, "background": 2}


def rank(cls: str) -> int:
    return CLASS_RANK.get(cls, 99)


class Lane:
    """A semaphore whose waiters are served by class rank, then arrival. No preemption."""

    def __init__(self, name: str, capacity: int):
        self.name = name
        self.capacity = capacity
        self.in_use = 0
        self._waiters: list[tuple[int, int, asyncio.Future]] = []
        self._seq = itertools.count()

    @property
    def waiting(self) -> int:
        return sum(1 for *_, f in self._waiters if not f.done())

    async def acquire(self, cls: str) -> None:
        if self.in_use < self.capacity and not self.waiting:
            self.in_use += 1
            return
        fut = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waiters, (rank(cls), next(self._seq), fut))
        try:
            await fut
        except asyncio.CancelledError:
            if fut.done() and not fut.cancelled():
                self.release()  # slot was handed over just as we were cancelled
            raise

    def release(self) -> None:
        while self._waiters:
            *_, fut = heapq.heappop(self._waiters)
            if not fut.done():
                fut.set_result(None)  # hand the slot over directly
                return
        self.in_use -= 1

    @contextlib.asynccontextmanager
    async def slot(self, cls: str):
        await self.acquire(cls)
        try:
            yield
        finally:
            self.release()

    def snapshot(self) -> dict:
        return {"capacity": self.capacity, "in_use": self.in_use, "waiting": self.waiting}


@dataclass
class JobContext:
    job: dict
    store: Store

    @property
    def id(self) -> str:
        return self.job["id"]

    @property
    def cls(self) -> str:
        return self.job["cls"]

    def progress(self, fraction: float, message: str | None = None) -> None:
        self.store.update_job(self.id, progress=max(0.0, min(1.0, fraction)), message=message)


Handler = Callable[[JobContext], Awaitable[Any]]


class Scheduler:
    """Runs queued jobs, highest class first. Model calls inside jobs still wait on lanes."""

    def __init__(self, store: Store, handlers: dict[str, Handler], max_running: int = 16):
        self.store = store
        self.handlers = handlers
        self.max_running = max_running
        self._running: dict[str, asyncio.Task] = {}
        self._wake = asyncio.Event()
        self._stopped = False

    def submit(self, owner: str, cls: str, kind: str, payload: dict) -> str:
        if kind not in self.handlers:
            raise ValueError(f"unknown job kind {kind!r}")
        job_id = self.store.add_job(owner, cls, kind, payload)
        self._wake.set()
        return job_id

    def cancel(self, job_id: str) -> bool:
        job = self.store.get_job(job_id)
        if not job or job["state"] in ("done", "failed", "cancelled"):
            return False
        task = self._running.get(job_id)
        if task:
            task.cancel()
        self.store.update_job(job_id, state="cancelled", finished=time.time())
        return True

    @property
    def running(self) -> int:
        return len(self._running)

    async def _run_job(self, job: dict) -> None:
        ctx = JobContext(job, self.store)
        try:
            result = await self.handlers[job["kind"]](ctx)
            self.store.update_job(job["id"], state="done", progress=1.0, result=result,
                                  finished=time.time())
        except asyncio.CancelledError:
            if self._stopped:  # shutting down: run it again next start
                self.store.update_job(job["id"], state="queued", started=None)
            else:
                self.store.update_job(job["id"], state="cancelled", finished=time.time())
            raise
        except Exception as e:  # noqa: BLE001 - a job failure must not kill the runner
            log.warning("job %s failed: %s", job["id"], traceback.format_exc(limit=3))
            self.store.update_job(job["id"], state="failed", error=f"{type(e).__name__}: {e}",
                                  finished=time.time())
        finally:
            self._running.pop(job["id"], None)
            self._wake.set()

    def _dispatch(self) -> None:
        free = self.max_running - len(self._running)
        if free <= 0:
            return
        for job in self.store.queued_jobs(CLASS_RANK)[:free]:
            self.store.update_job(job["id"], state="running", started=time.time())
            self._running[job["id"]] = asyncio.create_task(self._run_job(job))

    async def run(self) -> None:
        n = self.store.requeue_running()
        if n:
            log.info("requeued %d job(s) left running at shutdown", n)
        while not self._stopped:
            self._dispatch()
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=5)

    async def stop(self) -> None:
        self._stopped = True
        self._wake.set()
        tasks = list(self._running.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def wait(self, job_id: str, poll: float = 0.05, timeout: float = 30) -> dict:
        """Test helper: wait for a job to finish."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.store.get_job(job_id)
            if job and job["state"] in ("done", "failed", "cancelled"):
                return job
            await asyncio.sleep(poll)
        raise TimeoutError(job_id)

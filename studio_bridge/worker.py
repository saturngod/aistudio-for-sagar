"""Runs the browser on one dedicated thread and serves prompts one at a time.

AI Studio is a single signed-in chat window, so prompts are processed in order.
HTTP handlers hand a prompt to `submit()` and wait on the returned Future.
"""

from __future__ import annotations

import logging
import queue
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Optional

from .config import Settings
from .studio import StudioSession

log = logging.getLogger("studio_bridge.worker")


@dataclass
class _Job:
    prompt: str
    future: Future


class StudioWorker:
    def __init__(self, settings: Settings) -> None:
        self._s = settings
        self._jobs: "queue.Queue[Optional[_Job]]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="studio-worker", daemon=True)
        self.status = "starting"  # starting | ready | error | stopped
        self.last_error: Optional[str] = None
        self._session: Optional[StudioSession] = None

    def start(self) -> None:
        self._thread.start()

    def submit(self, prompt: str) -> Future:
        future: Future = Future()
        self._jobs.put(_Job(prompt=prompt, future=future))
        return future

    def stop(self, timeout_s: float = 30.0) -> None:
        if self._session is not None:
            self._session.cancelled.set()  # do not keep waiting for sign-in
        self._jobs.put(None)
        self._thread.join(timeout_s)

    def _run(self) -> None:
        session = self._session = StudioSession(self._s)
        try:
            session.open()
            self.status = "ready"
        except Exception as exc:  # noqa: BLE001 - reported via /health and retried per job
            self.status = "error"
            self.last_error = str(exc)
            if session.cancelled.is_set():
                log.info("Browser start cancelled.")
            else:
                log.exception("Browser failed to start; will retry on the next request.")
            session.close()

        while True:
            job = self._jobs.get()
            if job is None or session.cancelled.is_set():
                if job is not None:
                    job.future.cancel()
                break
            if not job.future.set_running_or_notify_cancel():
                continue
            try:
                if not session.is_alive():
                    session.close()
                    session.open()
                self.status = "ready"
                job.future.set_result(session.run_prompt(job.prompt))
            except Exception as exc:  # noqa: BLE001 - every failure goes back to the caller
                self.last_error = str(exc)
                if not session.is_alive():
                    self.status = "error"
                    session.close()
                job.future.set_exception(exc)

        session.close()
        self.status = "stopped"

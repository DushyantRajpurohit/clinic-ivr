"""Optional live call status for dashboards (the lab console uses it).

Off unless CLINIC_IVR_LIVE_DIR is set. Each call in progress has one small JSON
file, <dir>/<call id>.json, rewritten whenever the call moves to a new step and
deleted when the call ends. Writes run in a thread so a slow disk never stalls
the call's audio.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from pathlib import Path

logger = logging.getLogger("clinic-ivr.live")


class LiveStatus:
    def __init__(self, call_id: str, directory: str | None = None) -> None:
        directory = directory if directory is not None else os.environ.get("CLINIC_IVR_LIVE_DIR", "")
        self.path = Path(directory) / f"{call_id}.json" if directory else None
        self.state: dict = {"call_id": call_id, "started": time.time(), "step": "routing"}
        self._lock = threading.Lock()
        self._ended = False

    def update(self, **fields) -> None:
        if self.path is None or self._ended:
            return
        with self._lock:
            self.state.update(fields)
            self.state["updated"] = time.time()
        self._spawn(self._write)

    def end(self) -> None:
        if self.path is None or self._ended:
            return
        self._ended = True
        self._spawn(self._remove)

    @staticmethod
    def _spawn(fn) -> None:
        try:
            asyncio.get_running_loop().run_in_executor(None, fn)
        except RuntimeError:  # no loop (tests, shutdown): do it inline
            fn()

    def _write(self) -> None:
        with self._lock:
            if self._ended:
                return
            data = json.dumps(self.state, ensure_ascii=False)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(data, encoding="utf-8")
                tmp.replace(self.path)
            except OSError as exc:
                logger.debug("live status write failed: %s", exc)

    def _remove(self) -> None:
        with self._lock:
            for p in (self.path, self.path.with_suffix(".tmp")):
                try:
                    p.unlink()
                except OSError:
                    pass

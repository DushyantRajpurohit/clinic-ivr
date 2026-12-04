"""A small inbox for SIP DTMF events arriving while a prompt is playing."""
from __future__ import annotations

import asyncio


class DtmfInbox:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._has_digit = asyncio.Event()

    @property
    def has_digit(self) -> asyncio.Event:
        """Set while at least one unread digit is waiting in the inbox."""
        return self._has_digit

    def push(self, digit: str) -> None:
        if digit:
            self._queue.put_nowait(digit)
            self._has_digit.set()

    async def get(self, timeout: float) -> str | None:
        try:
            digit = await asyncio.wait_for(self._queue.get(), timeout)
        except (asyncio.TimeoutError, TimeoutError):
            return None
        if self._queue.empty():
            self._has_digit.clear()
        return digit

    def clear(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._has_digit.clear()

    async def get_one_then_clear(self, timeout: float) -> str | None:
        digit = await self.get(timeout)
        self.clear()
        return digit

"""Client for the clinic's booking system (the "book" menu action).

The agent needs two calls: the next free slots for a clinic, and "book this
slot for this caller". booking/server.py is the demo book that speaks this API;
a clinic with its own booking software gets an adapter that speaks the same.

Off unless CLINIC_IVR_BOOKING_URL is set. Requests run in a thread (stdlib
urllib) with a short timeout, so a slow booking system never stalls the call's
audio; any failure raises BookingError and the caller is put through to staff.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


class BookingError(Exception):
    """The booking system could not be reached or gave an unexpected answer."""


@dataclass(frozen=True)
class Booking:
    booking_id: str
    start: str


class BookingClient:
    def __init__(self, url: str, token: str = "", timeout: float = 4.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> "BookingClient | None":
        url = os.environ.get("CLINIC_IVR_BOOKING_URL", "").strip()
        if not url:
            return None
        return cls(url, os.environ.get("CLINIC_IVR_BOOKING_TOKEN", ""),
                   float(os.environ.get("CLINIC_IVR_BOOKING_TIMEOUT", "4")))

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return res.status, json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read() or b"{}")
            except ValueError:
                payload = {}
            return exc.code, payload
        except (OSError, ValueError) as exc:
            raise BookingError(f"{method} {path}: {exc}") from exc

    async def free_slots(self, clinic: str, limit: int, *, call_id: str = "", phone: str = "") -> list[str]:
        query = urllib.parse.urlencode({"clinic": clinic, "limit": limit, "call_id": call_id, "phone": phone})
        status, payload = await asyncio.to_thread(self._request, "GET", f"/api/free?{query}")
        if status != 200 or not isinstance(payload.get("slots"), list):
            raise BookingError(f"free slots: HTTP {status}")
        slots = []
        for start in payload["slots"][:limit]:
            try:
                dt.datetime.strptime(str(start), "%Y-%m-%dT%H:%M")
            except ValueError as exc:
                raise BookingError(f"free slots: bad start {start!r}") from exc
            slots.append(str(start))
        return slots

    async def book(self, clinic: str, start: str, *, phone: str, call_id: str) -> Booking | None:
        """The booking, or None if someone else took the slot first."""
        body = {"clinic": clinic, "start": start, "phone": phone, "call_id": call_id, "source": "ivr"}
        status, payload = await asyncio.to_thread(self._request, "POST", "/api/bookings", body)
        if status == 409:
            return None
        if status not in (200, 201) or not payload.get("booking_id"):
            raise BookingError(f"book: HTTP {status} {payload}")
        return Booking(booking_id=str(payload["booking_id"]), start=str(payload.get("start") or start))


DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def day_prompt(start: str, today: dt.date, lang: str) -> str:
    """custom/common/<lang>/day/today|tomorrow|mon..sun for a slot start."""
    day = dt.date.fromisoformat(start[:10])
    if day == today:
        name = "today"
    elif day == today + dt.timedelta(days=1):
        name = "tomorrow"
    else:
        name = DAY_KEYS[day.weekday()]
    return f"custom/common/{lang}/day/{name}"


def time_prompt(start: str, lang: str) -> str:
    """custom/common/<lang>/time/HHMM for a slot start."""
    return f"custom/common/{lang}/time/{start[11:13]}{start[14:16]}"

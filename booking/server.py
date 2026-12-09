#!/usr/bin/env python3
"""Demo appointment book for the clinic IVR: http://localhost:8095

Stands in for the clinic's booking system so the IVR can book a real free slot
during a call (Phase 3 option C). A clinic that already uses booking software
replaces this with an adapter to that software's API; the agent only needs the
three calls below.

    GET  /api/free?clinic=<id>&limit=3[&call_id=&phone=]   next free slots (the IVR offers these)
    POST /api/bookings {clinic, start, phone, call_id, source}
                                                         201 booked / 409 taken / 404 no such slot
    GET  /api/clinics                                    clinics and their doctor
    GET  /api/slots?clinic=<id>&date=YYYY-MM-DD          one day's slots with status
    GET  /api/events?since=<id>                          offers and bookings, for the page
    POST /api/reset                                      rebuild the demo book (lab only)

Booking is one UPDATE ... WHERE status = 'free': two callers pressing for the
same slot at once cannot both get it; the second gets 409 and hears other times.

Stdlib only. Environment:
    BOOKING_CONFIG   clinics.json from generator/render.py (clinic ids and names)
    BOOKING_DB       SQLite file (default lab/data/booking.db)
    BOOKING_PORT     default 8095
    BOOKING_TOKEN    if set, POSTs need "Authorization: Bearer <token>"
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
UI = HERE / "ui"
FONTS = REPO / "lab" / "console" / "ui" / "fonts"

SLOT_MINUTES = 15
DAYS_AHEAD = 7
LEAD_MINUTES = 30           # never offer a slot that starts sooner than this
# Demo doctor hours: (weekday set, [(start, end), ...]) in minutes. Mon=0.
SESSIONS = [
    (set(range(0, 6)), [(9 * 60, 13 * 60), (17 * 60, 20 * 60)]),
    ({6}, [(10 * 60, 13 * 60)]),
]
DOCTORS = ["Dr. Meera Joshi", "Dr. Arjun Rathore", "Dr. Kavita Bhandari", "Dr. Rohit Sethi", "Dr. Nisha Purohit"]
PREBOOKED = 0.55            # share of each day's slots already taken by the front desk


def now_local(tz: ZoneInfo) -> dt.datetime:
    return dt.datetime.now(tz).replace(tzinfo=None)


class Book:
    def __init__(self, db_path: Path, clinics: dict[str, str], tz: ZoneInfo) -> None:
        self.tz = tz
        self.clinics = clinics
        self.lock = threading.Lock()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS slots (
                clinic TEXT NOT NULL, start TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'free',
                source TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
                call_id TEXT NOT NULL DEFAULT '', booking_id TEXT NOT NULL DEFAULT '',
                booked_at TEXT NOT NULL DEFAULT '', PRIMARY KEY (clinic, start));
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, kind TEXT NOT NULL,
                clinic TEXT NOT NULL, call_id TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
                data TEXT NOT NULL DEFAULT '{}');
        """)
        self.seed()

    # --- schedule ----------------------------------------------------------------

    def day_slots(self, day: dt.date) -> list[str]:
        out = []
        for days, spans in SESSIONS:
            if day.weekday() in days:
                for start, end in spans:
                    for m in range(start, end, SLOT_MINUTES):
                        out.append(f"{day.isoformat()}T{m // 60:02d}:{m % 60:02d}")
        return out

    def seed(self) -> None:
        """Make sure the next DAYS_AHEAD days exist; new days get some front-desk bookings."""
        today = now_local(self.tz).date()
        with self.lock:
            for cid in self.clinics:
                for offset in range(DAYS_AHEAD):
                    day = today + dt.timedelta(days=offset)
                    exists = self.db.execute("SELECT 1 FROM slots WHERE clinic=? AND start LIKE ? LIMIT 1",
                                             (cid, f"{day.isoformat()}%")).fetchone()
                    if exists:
                        continue
                    rng = random.Random(f"{cid}|{day.isoformat()}")
                    # mornings fill up first, so prebook more of the first hours
                    rows = []
                    for start in self.day_slots(day):
                        hour = int(start[11:13])
                        taken = rng.random() < (PREBOOKED + (0.25 if hour < 11 else 0) - (0.2 if offset > 2 else 0))
                        rows.append((cid, start, "booked" if taken else "free", "front desk" if taken else ""))
                    self.db.executemany("INSERT OR IGNORE INTO slots (clinic, start, status, source) VALUES (?,?,?,?)",
                                        rows)

    def reset(self) -> None:
        with self.lock:
            self.db.execute("DELETE FROM slots")
            self.db.execute("DELETE FROM events")
        self.seed()

    # --- queries -----------------------------------------------------------------

    def event(self, kind: str, clinic: str, call_id: str = "", phone: str = "", **data) -> None:
        self.db.execute("INSERT INTO events (at, kind, clinic, call_id, phone, data) VALUES (?,?,?,?,?,?)",
                        (now_local(self.tz).isoformat(timespec="seconds"), kind, clinic, call_id, phone,
                         json.dumps(data)))

    def free(self, clinic: str, limit: int, call_id: str = "", phone: str = "") -> list[str]:
        self.seed()
        earliest = (now_local(self.tz) + dt.timedelta(minutes=LEAD_MINUTES)).isoformat(timespec="minutes")
        with self.lock:
            rows = self.db.execute(
                "SELECT start FROM slots WHERE clinic=? AND status='free' AND start>=? ORDER BY start LIMIT ?",
                (clinic, earliest, limit)).fetchall()
            starts = [r["start"] for r in rows]
            if call_id:
                self.event("offer", clinic, call_id, phone, slots=starts)
        return starts

    def book(self, clinic: str, start: str, phone: str, call_id: str, source: str) -> tuple[int, dict]:
        booked_at = now_local(self.tz).isoformat(timespec="seconds")
        booking_id = "B" + uuid.uuid4().hex[:6].upper()
        with self.lock:
            cur = self.db.execute(
                "UPDATE slots SET status='booked', source=?, phone=?, call_id=?, booking_id=?, booked_at=? "
                "WHERE clinic=? AND start=? AND status='free'",
                (source, phone, call_id, booking_id, booked_at, clinic, start))
            if cur.rowcount == 1:
                self.event("booked", clinic, call_id, phone, start=start, booking_id=booking_id, source=source)
                return 201, {"booking_id": booking_id, "clinic": clinic, "start": start, "booked_at": booked_at}
            exists = self.db.execute("SELECT 1 FROM slots WHERE clinic=? AND start=?", (clinic, start)).fetchone()
            if not exists:
                return 404, {"error": "no such slot"}
            self.event("taken", clinic, call_id, phone, start=start)
            return 409, {"error": "taken"}

    def slots(self, clinic: str, day: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM slots WHERE clinic=? AND start LIKE ? ORDER BY start",
                                   (clinic, f"{day}%")).fetchall()
        return [dict(r) for r in rows]

    def events(self, since: int) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT * FROM events WHERE id>? ORDER BY id DESC LIMIT 50", (since,)).fetchall()
        return [{**dict(r), "data": json.loads(r["data"])} for r in rows]


def load_clinics(path: Path) -> tuple[dict[str, str], ZoneInfo]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    clinics = {cid: c.get("name") or cid for cid, c in (raw.get("clinics") or {}).items()}
    return clinics, ZoneInfo(raw.get("timezone") or "Asia/Kolkata")


def make_handler(book: Book, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "clinic-booking"

        def log_message(self, fmt, *args):  # quiet: the page polls every second
            pass

        def send(self, code: int, body, ctype: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/clinics":
                return self.send(200, {"now": now_local(book.tz).isoformat(timespec="seconds"),
                                       "clinics": [{"id": cid, "name": name, "doctor": DOCTORS[i % len(DOCTORS)]}
                                                   for i, (cid, name) in enumerate(book.clinics.items())]})
            if url.path == "/api/free":
                clinic = q.get("clinic", "")
                if clinic not in book.clinics:
                    return self.send(404, {"error": "unknown clinic"})
                limit = max(1, min(int(q.get("limit") or 3), 9))
                return self.send(200, {"clinic": clinic,
                                       "slots": book.free(clinic, limit, q.get("call_id", ""), q.get("phone", ""))})
            if url.path == "/api/slots":
                return self.send(200, {"slots": book.slots(q.get("clinic", ""), q.get("date", ""))})
            if url.path == "/api/events":
                return self.send(200, {"events": book.events(int(q.get("since") or 0))})
            static = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"),
                      "/styles.css": ("styles.css", "text/css")}
            if url.path in static:
                name, ctype = static[url.path]
                return self.send(200, (UI / name).read_bytes(), ctype)
            if url.path.startswith("/fonts/") and (FONTS / url.path[7:]).is_file():
                return self.send(200, (FONTS / url.path[7:]).read_bytes(), "font/woff2")
            self.send(404, {"error": "not found"})

        def do_POST(self):
            if token and self.headers.get("Authorization", "") != f"Bearer {token}":
                return self.send(401, {"error": "unauthorized"})
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self.send(400, {"error": "bad json"})
            if self.path == "/api/bookings":
                clinic, start = str(body.get("clinic", "")), str(body.get("start", ""))
                if clinic not in book.clinics or not start:
                    return self.send(400, {"error": "clinic and start are required"})
                code, out = book.book(clinic, start, str(body.get("phone", "")), str(body.get("call_id", "")),
                                      str(body.get("source") or "api"))
                return self.send(code, out)
            if self.path == "/api/reset":
                book.reset()
                return self.send(200, {"ok": True})
            self.send(404, {"error": "not found"})

    return Handler


def main() -> None:
    config = Path(os.environ.get("BOOKING_CONFIG", REPO / "lab" / "build" / "clinic-ivr" / "clinics.json"))
    clinics, tz = load_clinics(config)
    book = Book(Path(os.environ.get("BOOKING_DB", REPO / "lab" / "data" / "booking.db")), clinics, tz)
    port = int(os.environ.get("BOOKING_PORT", "8095"))
    print(f"appointment book for {len(clinics)} clinics on http://localhost:{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(book, os.environ.get("BOOKING_TOKEN", ""))).serve_forever()


if __name__ == "__main__":
    main()

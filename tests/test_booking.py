"""Tests for appointment booking: the demo booking service, the agent's client, and the call flow."""
import asyncio
import datetime as dt
import importlib.util
import json
import sys
import threading
import types
from http.server import ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]

import test_agent as ta  # noqa: E402  (installs the livekit stubs and the session helpers)
from clinic_ivr import agent as agent_mod  # noqa: E402
from clinic_ivr.booking import Booking, BookingClient, BookingError, day_prompt, time_prompt  # noqa: E402

spec = importlib.util.spec_from_file_location("booking_server", ROOT / "booking" / "server.py")
booking_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(booking_server)

TZ = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def service(tmp_path):
    book = booking_server.Book(tmp_path / "book.db", {"clinic1": "Sunrise Clinic", "clinic2": "Lotus Clinic"}, TZ)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), booking_server.make_handler(book, "tok"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield book, f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_free_slots_are_future_free_and_ordered(service):
    book, url = service
    slots = asyncio.run(BookingClient(url, "tok").free_slots("clinic1", 3, call_id="c1", phone="9999900000"))
    assert len(slots) == 3 and slots == sorted(slots)
    earliest = (dt.datetime.now(TZ).replace(tzinfo=None) + dt.timedelta(minutes=29)).isoformat(timespec="minutes")
    for start in slots:
        assert start >= earliest
        row = [s for s in book.slots("clinic1", start[:10]) if s["start"] == start][0]
        assert row["status"] == "free"
    offer = book.events(0)[0]
    assert offer["kind"] == "offer" and offer["data"]["slots"] == slots and offer["call_id"] == "c1"


def test_book_once_then_taken(service):
    book, url = service
    client = BookingClient(url, "tok")
    start = asyncio.run(client.free_slots("clinic1", 1))[0]
    first = asyncio.run(client.book("clinic1", start, phone="9999900000", call_id="c1"))
    assert isinstance(first, Booking) and first.start == start and first.booking_id.startswith("B")
    assert asyncio.run(client.book("clinic1", start, phone="8888800000", call_id="c2")) is None
    row = [s for s in book.slots("clinic1", start[:10]) if s["start"] == start][0]
    assert (row["status"], row["source"], row["phone"], row["call_id"]) == ("booked", "ivr", "9999900000", "c1")
    assert start not in asyncio.run(client.free_slots("clinic1", 9))


def test_concurrent_bookings_get_one_winner(service):
    _, url = service
    client = BookingClient(url, "tok")
    start = asyncio.run(client.free_slots("clinic2", 1))[0]

    async def race():
        return await asyncio.gather(*(client.book("clinic2", start, phone=f"90000000{i:02d}", call_id=f"c{i}")
                                      for i in range(8)))

    results = asyncio.run(race())
    assert sum(r is not None for r in results) == 1


def test_post_needs_token_and_errors_raise(service):
    _, url = service
    with pytest.raises(BookingError):
        asyncio.run(BookingClient(url, "wrong").book("clinic1", "2030-01-01T09:00", phone="1", call_id="x"))
    with pytest.raises(BookingError):
        asyncio.run(BookingClient("http://127.0.0.1:9", timeout=0.5).free_slots("clinic1", 3))
    with pytest.raises(BookingError):
        asyncio.run(BookingClient(url).free_slots("nope", 3))


def test_day_and_time_prompts():
    today = dt.date(2026, 12, 9)  # a Wednesday
    assert day_prompt("2026-12-09T10:30", today, "en") == "custom/common/en/day/today"
    assert day_prompt("2026-12-10T10:30", today, "hi") == "custom/common/hi/day/tomorrow"
    assert day_prompt("2026-12-12T10:30", today, "en") == "custom/common/en/day/sat"
    assert time_prompt("2026-12-12T17:45", "hi") == "custom/common/hi/time/1745"


def _book_menu(data):
    data["defaults"]["menu"]["1"] = "book"


def test_render_adds_booking_prompts_for_book_menus(tmp_path):
    session, config, *_ = ta._make_session(tmp_path, _book_menu)
    prompts = json.loads((tmp_path / "build" / "prompts.json").read_text(encoding="utf-8"))
    for lang in ("en", "hi"):
        for name in ("book/intro", "book/press-1", "book/press-3", "book/staff-0", "book/confirmed",
                     "book/confirmed-end", "book/taken", "book/none", "book/unavailable",
                     "day/today", "day/tomorrow", "day/sun", "time/0900", "time/1745", "time/2245"):
            assert f"custom/common/{lang}/{name}" in prompts, (lang, name)
    assert "custom/common/en/book/for" in prompts and "custom/common/hi/book/for" not in prompts
    assert "to book an appointment, press 1" in prompts["custom/sector14/en/menu"].lower()
    assert config.clinics["sector14"].menu["1"] == "book"


class FakeBooking:
    def __init__(self, offers, taken=()):
        self.offers = list(offers)
        self.taken = set(taken)
        self.booked = []

    async def free_slots(self, clinic, limit, *, call_id="", phone=""):
        if not self.offers:
            raise BookingError("down")
        return self.offers.pop(0)

    async def book(self, clinic, start, *, phone, call_id):
        if start in self.taken:
            return None
        self.booked.append((clinic, start, phone, call_id))
        return Booking(booking_id="B123456", start=start)


def _session(tmp_path, booking):
    s = ta._make_session(tmp_path, _book_menu)
    s[0].booking = booking
    return s


def _today(hhmm):
    return dt.datetime.now(TZ).date().isoformat() + "T" + hhmm


def test_session_books_chosen_slot_and_logs_it(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    slots = [_today("10:30"), _today("10:45"), _today("11:00")]
    booking = FakeBooking([slots])
    session, config, player, dtmf, _, sip_api, room_api = _session(tmp_path, booking)

    def keys(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == ["custom/sector14/en/menu"]:
            dtmf.push("1")
        elif names and names[0] == "custom/common/en/book/intro":
            dtmf.push("2")

    player.on_play = keys
    asyncio.run(session.clinic_flow(config.clinics["sector14"]))

    assert booking.booked == [("sector14", slots[1], "9999900000", "SCL_test1")]
    assert session.call.outcome == "booked"
    assert (session.call.booking_id, session.call.booking_slot) == ("B123456", slots[1])
    assert session.call.keys == ["1", "2"]
    offer = next(n for n, _ in player.played if n[0] == "custom/common/en/book/intro")
    assert offer[1:5] == ["custom/common/en/book/for", "custom/common/en/day/today",
                          "custom/common/en/time/1030", "custom/common/en/book/press-1"]
    assert offer[-1] == "custom/common/en/book/staff-0"
    assert (["custom/common/en/book/confirmed", "custom/common/en/day/today", "custom/common/en/time/1045",
             "custom/common/en/book/confirmed-end"], False) in player.played
    assert sip_api.targets == [] and room_api.deleted == ["clinic-call-test"]
    log = json.loads(next((tmp_path / "logs").glob("calls-*.jsonl")).read_text(encoding="utf-8").splitlines()[-1])
    assert (log["outcome"], log["booking_id"], log["booking_slot"]) == ("booked", "B123456", slots[1])


def test_session_taken_slot_offers_fresh_times_in_hindi(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    first, second = [_today("10:30"), _today("10:45")], [_today("10:45"), _today("11:15")]
    booking = FakeBooking([first, second], taken={_today("10:30")})
    session, config, player, dtmf, *_ = _session(tmp_path, booking)

    def keys(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("1")
        elif names == ["custom/sector14/hi/menu"]:
            dtmf.push("1")
        elif names and names[0] == "custom/common/hi/book/intro":
            dtmf.push("1")

    player.on_play = keys
    asyncio.run(session.clinic_flow(config.clinics["sector14"]))
    assert (["custom/common/hi/book/taken"], False) in player.played
    assert booking.booked[0][1] == _today("10:45")
    offer = next(n for n, _ in player.played if n[0] == "custom/common/hi/book/intro")
    assert "custom/common/hi/book/for" not in offer
    assert session.call.outcome == "booked"


@pytest.mark.parametrize("offers,prompt", [([], "unavailable"), ([[]], "none")])
def test_session_booking_falls_back_to_staff(tmp_path, monkeypatch, offers, prompt):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    session, config, player, dtmf, _, sip_api, _ = _session(tmp_path, FakeBooking(offers))

    def keys(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == ["custom/sector14/en/menu"]:
            dtmf.push("1")

    player.on_play = keys
    asyncio.run(session.clinic_flow(config.clinics["sector14"]))
    assert ([f"custom/common/en/book/{prompt}"], False) in player.played
    assert session.call.outcome == "transferred" and sip_api.targets


def test_session_booking_zero_goes_to_staff(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    session, config, player, dtmf, _, sip_api, _ = _session(tmp_path, FakeBooking([[_today("10:30")]]))

    def keys(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == ["custom/sector14/en/menu"]:
            dtmf.push("1")
        elif names and names[0] == "custom/common/en/book/intro":
            dtmf.push("0")

    player.on_play = keys
    asyncio.run(session.clinic_flow(config.clinics["sector14"]))
    assert session.call.outcome == "transferred" and sip_api.targets and session.call.keys == ["1", "0"]

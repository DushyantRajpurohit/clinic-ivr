#!/usr/bin/env python3
"""Lab console for the LiveKit clinic IVR: http://localhost:8090

    python3 lab/console/server.py            (run in WSL as root, lab stack up)

Two browser phones (patient and receptionist, WebRTC via the lab Asterisk), the
call's live progress through the IVR, finished calls with voicemails, alerts and
the clinic setup. Standard library + PyYAML only.

  GET  /api/state     phones online, calls in progress (which IVR step each is on)
  GET  /api/calls     finished calls from the agent's call log, newest first
  GET  /api/alerts    missed-call / voicemail alerts the agent sent to the webhook
  GET  /api/clinics   clinic setup from the lab config
  GET  /api/config    ICE servers for the browser phones
  GET  /media?path=   a voicemail recording (only from the recordings folder)
  GET  /ws            the browser phones' SIP WebSocket, proxied to the lab Asterisk
  POST /api/selftest  place a scripted patient call from the lab (no browser audio)
  POST /api/hangup    caller=<digits>: end that caller's call in the lab Asterisk
  POST /login         password login when DEMO_PASSWORD is set
Internal, 127.0.0.1:8091 only:
  POST /hook          the agent's alert webhook (site.alerts.webhook_url in the lab config)

Where the data comes from:
  live steps   lab/data/live/<call>.json, written by the agent (CLINIC_IVR_LIVE_DIR)
  after REFER  the call has left LiveKit; the lab Asterisk's channels show it ringing staff
  call log     lab/data/logs/calls-YYYY-MM.jsonl
"""
from __future__ import annotations

import hmac
import html
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import yaml

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
UI = HERE / "ui"
DATA = LAB / "data"
LIVE = DATA / "live"
RECORDINGS = DATA / "recordings"
CFG = json.loads((LAB / "build/clinic-ivr/clinics.json").read_text(encoding="utf-8"))
RAW = yaml.safe_load((LAB / "clinics.lab.yaml").read_text(encoding="utf-8"))
ASTERISK = "lab-asterisk-1"
AGENT = "lab-agent-1"
PORT = int(os.environ.get("CONSOLE_PORT", "8090"))
HOOK_PORT = 8091
WS_UPSTREAM = ("127.0.0.1", 8088)

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".wav": "audio/wav",
         ".woff2": "font/woff2"}
PUBLIC_FILES = {"/login.css", "/login.js", "/fonts/inter-100_900-normal.woff2"}
PASSWORD = os.environ.get("DEMO_PASSWORD", "")
SESSIONS: set = set()
FAILS: dict = {}
ALERTS: list = []
ALERTS_LOCK = threading.Lock()
LAST_LANG: dict = {}  # caller -> language they chose (kept after the call leaves LiveKit)

ICE = [{"urls": "stun:stun.l.google.com:19302"}]
if os.environ.get("TURN_URLS"):
    ICE.append({"urls": [u.strip() for u in os.environ["TURN_URLS"].split(",") if u.strip()],
                "username": os.environ.get("TURN_USERNAME", ""),
                "credential": os.environ.get("TURN_CREDENTIAL", "")})

CLINIC_NAMES = {cid: c["name"] for cid, c in CFG["clinics"].items()}
STAFF_CLINIC = {}  # staff number (last 10) -> clinic id
for cid, c in CFG["clinics"].items():
    for s in c["staff"]:
        STAFF_CLINIC[str(s["e164"])[-10:]] = cid

STEP_LABEL = {
    "routing": "Connecting", "language": "Choosing language", "welcome": "Welcome + recording notice",
    "menu": "Main menu", "info": "Listening to information", "closed": "Clinic closed message",
    "ringing": "Transferring to staff", "connected": "Put through to staff",
    "voicemail": "Leaving a voicemail", "unknown": "Unknown number",
    "booking": "Choosing an appointment", "booked": "Appointment booked",
}


def container_to_host(path: str) -> Path | None:
    """/data/recordings/... inside the agent container -> lab/data/recordings/... here."""
    if path.startswith("/data/recordings/"):
        return RECORDINGS / path[len("/data/recordings/"):]
    return None


# ---------------------------------------------------------------- Asterisk / Docker

def ast(cmd: str) -> str:
    try:
        return subprocess.run(["docker", "exec", ASTERISK, "asterisk", "-rx", cmd],
                              capture_output=True, text=True, timeout=5).stdout
    except (subprocess.SubprocessError, OSError):
        return ""


def concise():
    keys = ["channel", "context", "exten", "prio", "state", "app", "data", "callerid", "account",
            "peeraccount", "ama", "duration", "bridge", "uniqueid"]
    out = []
    for line in ast("core show channels concise").splitlines():
        parts = line.split("!")
        if len(parts) >= len(keys):
            out.append(dict(zip(keys, parts)))
    return out


_agent_cache = {"t": 0.0, "up": False}


def agent_up() -> bool:
    if time.time() - _agent_cache["t"] > 5:
        try:
            r = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", AGENT],
                               capture_output=True, text=True, timeout=5)
            _agent_cache["up"] = r.stdout.strip() == "true"
        except (subprocess.SubprocessError, OSError):
            _agent_cache["up"] = False
        _agent_cache["t"] = time.time()
    return _agent_cache["up"]


# ---------------------------------------------------------------- API data

# Asterisk is asked through docker exec, which can take seconds on a busy machine. Doing that
# inside each /api/state request (under a lock) made requests queue up, and the live view fell
# further and further behind the call (27 s in the lab). A background thread now refreshes the
# Asterisk part; each request reads the agent's step files fresh, which is quick.
_asterisk = {"channels": [], "contacts": "", "t": 0.0}
_asterisk_started = threading.Event()


def _refresh_asterisk() -> None:
    while True:
        channels, contacts = concise(), ast("pjsip show contacts")
        _asterisk.update(channels=channels, contacts=contacts, t=time.time())
        time.sleep(0.5)


def state():
    if not _asterisk_started.is_set():
        _asterisk_started.set()
        threading.Thread(target=_refresh_asterisk, daemon=True).start()
    return build_state()


def build_state():
    now = time.time()
    calls = []
    for path in LIVE.glob("*.json"):
        try:
            if now - path.stat().st_mtime > 600:  # left behind by a crashed call
                continue
            s = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        step = s.get("step", "routing")
        label = STEP_LABEL.get(step, step)
        if s.get("language") and s.get("caller"):
            LAST_LANG[str(s["caller"])] = s["language"]
        if step in ("ringing", "connected") and s.get("staff"):
            label = f"{label}: {s['staff']}"
        calls.append({
            "id": s.get("call_id"), "clinic": s.get("clinic_name") or "Connecting",
            "caller": s.get("caller", ""),
            "language": {"hi": "Hindi", "en": "English"}.get(s.get("language", ""), ""),
            "keys": s.get("keys", []), "step": step, "label": label,
            "seconds": int(now - s.get("started", now)), "source": "agent",
            "slot": s.get("slot", ""),
        })
    channels = _asterisk["channels"]
    staff_legs = []
    for ch in channels:
        # A patient after the REFER: the lab Asterisk is ringing staff, or its desk answered.
        if ch["context"] == "from-livekit" and ch["exten"][-10:] in STAFF_CLINIC:
            cid = STAFF_CLINIC[ch["exten"][-10:]]
            ringing = ch["app"] == "Dial" and not ch["bridge"]
            calls.append({
                "id": ch["uniqueid"], "clinic": CLINIC_NAMES.get(cid, cid),
                "caller": ch["callerid"], "keys": [],
                "language": {"hi": "Hindi", "en": "English"}.get(LAST_LANG.get(ch["callerid"], ""), ""),
                "step": "ringing" if ringing else "connected",
                "label": ("Staff phones ringing" if ringing else
                          "Talking to staff" if ch["bridge"] else "Lab desk answered"),
                "seconds": int(ch["duration"] or 0), "source": "asterisk",
            })
        # Outgoing legs to the staff phones (softphone "staff", browser "webstaff").
        m = re.match(r"PJSIP/(web)?staff-", ch["channel"])
        if m and ch["context"] != "from-caller":
            staff_legs.append({"staff": "Receptionist (browser)" if m.group(1) else "Receptionist softphone",
                               "state": ch["state"]})
    calls.sort(key=lambda c: -c["seconds"])
    regs = _asterisk["contacts"]
    phones = {name: re.search(rf"(?<![\w-]){name}/", regs) is not None
              for name in ("webpatient", "webstaff", "1001", "staff")}
    return {"calls": calls, "staff_legs": staff_legs, "phones": phones, "ivr": agent_up(), "time": now}


def finished_calls(limit=300):
    rows = []
    for path in sorted((DATA / "logs").glob("calls-*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    rows = rows[::-1][:limit]
    for r in rows:
        host = container_to_host(r.get("recording_file") or "")
        r["recording_url"] = f"/media?path={quote(str(host))}" if host and host.is_file() else ""
    return rows


def clinics():
    d = RAW.get("defaults", {})
    out = []
    for c in RAW["clinics"]:
        cid = c["id"]
        out.append({
            "id": cid, "name": c["name"], "number": CFG["clinics"][cid]["did"],
            "languages": c.get("languages", d.get("languages", [])),
            "hours": c.get("hours", d.get("hours", [])), "holidays": c.get("holidays", []),
            "menu": c.get("menu", d.get("menu", {})),
            "ring_seconds": c.get("ring_seconds", d.get("ring_seconds")),
            "staff": [{"name": s["name"], "mobile": str(s["mobile"])} for s in c["staff"]],
        })
    return {"clinics": out, "common": None}


def hangup_caller(caller: str) -> int:
    """Hang up every lab Asterisk channel carrying this caller ID: the leg to
    LiveKit, the test phone's Local channel, or the leg ringing staff."""
    caller = re.sub(r"\D", "", caller)
    if not 6 <= len(caller) <= 15:
        return 0
    chans = [ch["channel"] for ch in concise() if re.sub(r"\D", "", ch["callerid"]) == caller]
    for chan in chans:
        ast(f"channel request hangup {chan}")
    _asterisk["channels"] = concise()  # show it gone on the next poll
    return len(chans)


def selftest(clinic: str = "clinic1"):
    """A scripted caller from the lab Asterisk (the acceptance test's phone): picks
    English, then asks for staff."""
    sys.path.insert(0, str(LAB))
    from phase1_test import Lab  # noqa: PLC0415 - lab-only helper
    (DATA / "lab-results").mkdir(parents=True, exist_ok=True)
    for name in ("phone.log", "transfers.log"):
        (DATA / "lab-results" / name).touch()
    lab = Lab()
    call = lab.call("staff", clinic)
    call.caller = "9876500002"
    lab.place(call)
    return call.id


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False, default=str).encode())

    def client_ip(self):
        return self.headers.get("CF-Connecting-IP") or self.client_address[0]

    def authed(self):
        if not PASSWORD:
            return True
        m = re.search(r"(?:^|;\s*)ivrlab=([\w-]+)", self.headers.get("Cookie", ""))
        return bool(m and m.group(1) in SESSIONS)

    def login_page(self, error="", code=None):
        page = (UI / "login.html").read_text(encoding="utf-8")
        page = page.replace("<!--ERR-->", html.escape(error)).replace(
            'data-error=""', f'data-error="{"1" if error else ""}"')
        self.send(code or (401 if error else 200), page.encode(), "text/html; charset=utf-8")

    def login(self, body):
        wants_json = "application/json" in self.headers.get("Accept", "")
        ip, now = self.client_ip(), time.time()
        recent = [t for t in FAILS.get(ip, []) if now - t < 600]

        def fail(message, code):
            return self.json({"error": message}, code) if wants_json else self.login_page(message, code)

        if len(recent) >= 8:
            return fail("Too many tries from this connection. Try again in ten minutes.", 429)
        given = parse_qs(body.decode("utf-8", "replace")).get("password", [""])[0]
        if not hmac.compare_digest(given.encode(), PASSWORD.encode()):
            FAILS[ip] = recent + [now]
            return fail("That password isn't right. Check the message you were sent.", 401)
        FAILS.pop(ip, None)
        token = secrets.token_urlsafe(24)
        SESSIONS.add(token)
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        cookie = f"ivrlab={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400{secure}"
        if wants_json:
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def proxy_ws(self):
        """A byte pipe between the browser and the lab Asterisk's WebSocket."""
        try:
            up = socket.create_connection(WS_UPSTREAM, timeout=10)
        except OSError:
            return self.send(502, b"lab Asterisk not running", "text/plain")
        up.settimeout(None)
        head = ["GET /ws HTTP/1.1", f"Host: {WS_UPSTREAM[0]}:{WS_UPSTREAM[1]}"]
        head += [f"{k}: {v}" for k, v in self.headers.items() if k.lower() not in ("host", "cookie")]
        up.sendall(("\r\n".join(head) + "\r\n\r\n").encode())
        client = self.connection

        def pump(src, dst):
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                for s in (src, dst):
                    try:
                        s.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

        back = threading.Thread(target=pump, args=(up, client), daemon=True)
        back.start()
        pump(client, up)
        back.join()
        up.close()
        self.close_connection = True

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in PUBLIC_FILES:
            target = (UI / url.path.lstrip("/")).resolve()
            return self.send(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))
        if not self.authed():
            if url.path == "/" or url.path.endswith(".html"):
                return self.login_page()
            return self.send(401, b'{"error": "login required"}')
        if url.path == "/ws" and self.headers.get("Upgrade", "").lower() == "websocket":
            return self.proxy_ws()
        if url.path == "/api/config":
            return self.json({"iceServers": ICE, "relayOnly": os.environ.get("FORCE_RELAY") == "1"})
        if url.path == "/api/state":
            return self.json(state())
        if url.path == "/api/calls":
            return self.json(finished_calls())
        if url.path == "/api/alerts":
            with ALERTS_LOCK:
                return self.json(ALERTS[::-1][:40])
        if url.path == "/api/clinics":
            return self.json(clinics())
        if url.path == "/media":
            path = Path(parse_qs(url.query).get("path", [""])[0]).resolve()
            if path.suffix == ".wav" and path.is_file() and RECORDINGS.resolve() in path.parents:
                return self.send(200, path.read_bytes(), "audio/wav")
            return self.send(404, b"not found", "text/plain")
        rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
        target = (UI / rel).resolve()
        if UI.resolve() in target.parents and target.is_file():
            return self.send(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"))
        return self.send(404, b"not found", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(min(length, 65536))
        if self.path == "/login":
            return self.login(body) if PASSWORD else self.send(303, b"")
        if not self.authed():
            return self.send(401, b'{"error": "login required"}')
        if self.path == "/api/hangup":
            caller = parse_qs(body.decode("utf-8", "replace")).get("caller", [""])[0]
            return self.json({"ended": hangup_caller(caller)})
        if self.path == "/api/selftest":
            try:
                return self.json({"ok": True, "id": selftest()})
            except Exception as exc:  # noqa: BLE001 - report it in the page
                return self.json({"ok": False, "error": str(exc)}, 500)
        return self.send(404, b"not found", "text/plain")


class HookHandler(BaseHTTPRequestHandler):
    """The agent's alert webhook. Bound to 127.0.0.1 only."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(min(int(self.headers.get("Content-Length", 0) or 0), 1 << 20))
        if self.path != "/hook":
            self.send_response(404)
            self.end_headers()
            return
        try:
            event = json.loads(body)
        except ValueError:
            self.send_response(400)
            self.end_headers()
            return
        event["received"] = time.time()
        call = event.get("call") or {}
        host = container_to_host(call.get("recording_file") or "")
        call["recording_url"] = f"/media?path={quote(str(host))}" if host else ""
        with ALERTS_LOCK:
            ALERTS.append(event)
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", HOOK_PORT), HookHandler).serve_forever,
                     daemon=True).start()
    print(f"Lab console on http://localhost:{PORT}"
          + (" (password required)" if PASSWORD else ""), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

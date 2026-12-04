#!/usr/bin/env python3
"""Demo console for the clinic IVR lab: http://localhost:8080

    python3 demo_server.py <lab dir>          (started by run-lab.sh)

Serves tests/lab/ui and a small JSON API. Standard library + PyYAML only.
  GET  /api/state     phones registered, live calls (which step each caller is on)
  GET  /api/calls     finished calls from the IVR's call log, newest first
  GET  /api/alerts    missed-call / voicemail alerts received on the internal hook
  GET  /api/clinics   clinic setup from the lab config
  GET  /api/config    ICE (STUN/TURN) servers for the browser phones
  GET  /media?path=   a recording or voicemail (only from those folders)
  GET  /ws            the browser phones' SIP WebSocket, proxied to the lab Jio (one origin,
                      so a single Cloudflare tunnel carries the page and the phones)
  POST /api/selftest  place a scripted patient call from the lab (no browser audio)
  POST /login         password login when DEMO_PASSWORD is set
Internal, 127.0.0.1:8081 only (never tunnelled):
  POST /hook          the IVR's alert webhook

Environment (run-lab.sh reads tests/lab/lab.env):
  DEMO_PASSWORD       require this password (set it before sharing a tunnel link)
  TURN_URLS, TURN_USERNAME, TURN_CREDENTIAL   a TURN relay for testers on other networks
  FORCE_RELAY=1       browser phones use only the TURN relay (to test it)
"""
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
from urllib.parse import parse_qs, urlparse

import yaml

LAB = Path(sys.argv[1] if len(sys.argv) > 1 else "/var/tmp/ivr-lab")
UI = Path(__file__).resolve().parent / "ui"
IVR_CONF = str(LAB / "ivr/etc/asterisk.conf")
JIO_CONF = str(LAB / "jio/etc/asterisk.conf")
CFG = json.loads((LAB / "build/clinic-ivr/clinics.json").read_text(encoding="utf-8"))
RAW = yaml.safe_load((LAB / "clinics.yaml").read_text(encoding="utf-8"))
ALLOWED_MEDIA = [Path(CFG["recordings_dir"]).resolve(), Path(CFG["voicemail_dir"]).resolve()]
ALERTS: list = []
ALERTS_LOCK = threading.Lock()
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".wav": "audio/wav",
         ".woff2": "font/woff2"}

PASSWORD = os.environ.get("DEMO_PASSWORD", "")
SESSIONS: set = set()
FAILS: dict = {}          # client ip -> [timestamps of failed logins]
WS_UPSTREAM = ("127.0.0.1", 8088)

ICE = [{"urls": "stun:stun.l.google.com:19302"}]
if os.environ.get("TURN_URLS"):
    ICE.append({"urls": [u.strip() for u in os.environ["TURN_URLS"].split(",") if u.strip()],
                "username": os.environ.get("TURN_USERNAME", ""),
                "credential": os.environ.get("TURN_CREDENTIAL", "")})
FORCE_RELAY = os.environ.get("FORCE_RELAY") == "1"

# The login page and the few files it needs are the only things served without a session.
PUBLIC_FILES = {"/login.css", "/login.js", "/fonts/inter-100_900-normal.woff2"}

STAFF_NAMES = {}
for c in RAW["clinics"]:
    for s in c["staff"]:
        STAFF_NAMES[str(s["mobile"]).replace(" ", "")[-10:]] = s["name"]
CLINIC_NAMES = {cid: c["name"] for cid, c in CFG["clinics"].items()}


def ast(conf: str, cmd: str) -> str:
    try:
        return subprocess.run(["asterisk", "-C", conf, "-rx", cmd], capture_output=True, text=True,
                              timeout=5).stdout
    except (subprocess.SubprocessError, OSError):
        return ""


def concise(conf: str):
    """core show channels concise -> list of dicts."""
    keys = ["channel", "context", "exten", "prio", "state", "app", "data", "callerid", "account",
            "peeraccount", "ama", "duration", "bridge", "uniqueid"]
    out = []
    for line in ast(conf, "core show channels concise").splitlines():
        parts = line.split("!")
        if len(parts) >= len(keys):
            out.append(dict(zip(keys, parts)))
    return out


def channel_vars(conf: str, chan: str) -> dict:
    vars_, on = {}, False
    for line in ast(conf, f"core show channel {chan}").splitlines():
        if "Variables:" in line:
            on = True
            continue
        if on and "=" in line:
            k, v = line.strip().split("=", 1)
            vars_[k] = v
    return vars_


def step_of(ch: dict, v: dict) -> tuple[str, str]:
    """(step id, human label) for where this caller is right now."""
    app, data, stage = ch["app"], ch["data"], v.get("IVR_STAGE", "")
    if ch["bridge"]:
        return "connected", "Talking to staff (recording)"
    if app == "Read" and "lang-select" in data:
        return "language", "Choosing language"
    if app == "Playback" and "welcome" in data:
        return "welcome", "Welcome + recording notice"
    if app == "Read" and "/menu" in data:
        return "menu", "Main menu"
    if stage == "info":
        return "menu", "Listening to information"
    if app == "Queue" or stage == "queue":
        return "ringing", "Ringing staff"
    if stage in ("all_busy",):
        return "voicemail", "All staff busy"
    if app == "VoiceMail":
        return "voicemail", "Recording voicemail"
    if stage == "closed":
        return "voicemail", "Clinic closed message"
    if app == "Read" and "lang-select" not in data:
        return "menu", "Main menu"
    return "routing", "Connecting"


def state():
    ivr = concise(IVR_CONF)
    jio = concise(JIO_CONF)
    calls = []
    patient_contexts = ("inbound", "from-jio", "did-map", "common-line", "sub-call-end", "sub-did-parse")
    for ch in ivr:
        # Only the patient's own leg: not the outbound legs to staff mobiles (AppDial,
        # or running the "press 1" check), not Local channels.
        if not ch["channel"].startswith("PJSIP/jio-") or ch["app"] == "AppDial":
            continue
        if not (ch["context"].startswith("clinic-") or ch["context"].startswith(patient_contexts)):
            continue
        v = channel_vars(IVR_CONF, ch["channel"])
        step, label = step_of(ch, v)
        calls.append({
            "clinic": CLINIC_NAMES.get(v.get("CLINIC_ID", ch["account"]), "Common line"
                                       if ch["account"] == "common" else ch["account"]),
            "caller": v.get("CALLER_NUM", ""),
            "language": {"hi": "Hindi", "en": "English"}.get(v.get("LANG", ""), ""),
            "step": step, "label": label, "seconds": int(ch["duration"] or 0),
        })
    ringing = []
    for ch in jio:
        if ch["context"] == "from-ivr" and ch["exten"].startswith("+91"):
            num = ch["exten"][-10:]
            ringing.append({"staff": STAFF_NAMES.get(num, num), "state": ch["state"]})
    regs = ast(JIO_CONF, "pjsip show contacts")
    # whole names only: "webpatient/" must not count as "patient/"
    phones = {name: re.search(rf"(?<![\w-]){name}/", regs) is not None
              for name in ("webpatient", "webstaff", "patient", "staff")}
    return {"calls": calls, "staff_legs": ringing, "phones": phones, "time": time.time()}


def finished_calls(limit=300):
    rows = []
    for path in sorted(Path(CFG["log_dir"]).glob("calls-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows[::-1][:limit]


def clinics():
    out = []
    for c in RAW["clinics"]:
        cid = c["id"]
        d = RAW.get("defaults", {})
        out.append({
            "id": cid, "name": c["name"], "number": CFG["clinics"][cid]["did"],
            "languages": c.get("languages", d.get("languages", [])),
            "ring": c.get("ring_strategy", d.get("ring_strategy", "ringall")),
            "hours": c.get("hours", d.get("hours", [])), "holidays": c.get("holidays", []),
            "menu": c.get("menu", d.get("menu", {})),
            "staff": [{"name": s["name"], "mobile": str(s["mobile"])} for s in c["staff"]],
        })
    common = RAW.get("common_line")
    return {"clinics": out, "common": {"number": CFG.get("common_line_did", ""),
                                       "menu": (common or {}).get("menu", {})} if common else None}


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
        # default=str: YAML turns holidays into date objects
        self.send(code, json.dumps(obj, ensure_ascii=False, default=str).encode())

    # ---- access control (only when DEMO_PASSWORD is set)
    def client_ip(self):
        return self.headers.get("CF-Connecting-IP") or self.client_address[0]

    def authed(self):
        if not PASSWORD:
            return True
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"(?:^|;\s*)ivrlab=([\w-]+)", cookie)
        return bool(m and m.group(1) in SESSIONS)

    def login_page(self, error="", code=None):
        page = (UI / "login.html").read_text(encoding="utf-8")
        page = page.replace("<!--ERR-->", html.escape(error)).replace('data-error=""', f'data-error="{"1" if error else ""}"')
        self.send(code or (401 if error else 200), page.encode(), "text/html; charset=utf-8")

    def login(self, body):
        # The page posts with fetch and asks for JSON (so it can animate the answer); without
        # JavaScript it's a normal form post and gets HTML back.
        wants_json = "application/json" in self.headers.get("Accept", "")
        ip = self.client_ip()
        now = time.time()
        recent = [t for t in FAILS.get(ip, []) if now - t < 600]

        def fail(message, code):
            if wants_json:
                return self.json({"error": message}, code)
            return self.login_page(message, code)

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

    # ---- the phones' WebSocket: a byte pipe to the lab Jio's Asterisk on :8088
    def proxy_ws(self):
        try:
            up = socket.create_connection(WS_UPSTREAM, timeout=10)
        except OSError:
            return self.send(502, b"lab line not running", "text/plain")
        up.settimeout(None)
        head = [f"GET /ws HTTP/1.1", f"Host: {WS_UPSTREAM[0]}:{WS_UPSTREAM[1]}"]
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
            return self.json({"iceServers": ICE, "relayOnly": FORCE_RELAY})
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
            if path.suffix == ".wav" and path.is_file() and any(a in path.parents for a in ALLOWED_MEDIA):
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
        if self.path == "/api/selftest":
            ast(JIO_CONF, "channel originate Local/1@from-patient extension s@lab-selftest")
            return self.json({"ok": True})
        return self.send(404, b"not found", "text/plain")


class HookHandler(BaseHTTPRequestHandler):
    """The IVR's alert webhook. Bound to 127.0.0.1:8081 only, so it is never reachable through
    a tunnel (tunnelled requests arrive from 127.0.0.1 too, but only to port 8080)."""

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
        with ALERTS_LOCK:
            ALERTS.append(event)
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", 8081), HookHandler).serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()

"""One JSON line per call, plus the alert log."""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows dev machines: the thread lock below is all there is
    fcntl = None  # type: ignore[assignment]

_lock = threading.Lock()


def _append_line(path: Path, line: str) -> None:
    """Append one whole line, safe against other processes writing the same file.

    Every call runs in its own agent process, so a thread lock alone doesn't serialise
    writers, and O_APPEND isn't atomic on every filesystem (a Windows folder mounted into
    WSL lost most lines under concurrent writers). Hold an exclusive flock for the write.
    """
    data = memoryview((line + "\n").encode("utf-8"))
    with _lock:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o666)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            while data:
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)  # also releases the flock


def log_alert(log_dir: Path, message: str) -> None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _append_line(log_dir / "alerts.log", f"{dt.datetime.now().isoformat(timespec='seconds')} {message}")
    except OSError:
        pass


def write_call(log_dir: Path, record: dict) -> None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        month = str(record.get("start", ""))[:7] or dt.datetime.now().strftime("%Y-%m")
        line = json.dumps(record, ensure_ascii=False, default=str)
        _append_line(log_dir / f"calls-{month}.jsonl", line)
    except OSError:
        pass


REASONS = {
    "abandoned": "hung up before the call reached a menu",
    "language": "hung up at the language menu",
    "welcome": "hung up during the welcome message",
    "menu": "hung up at the menu without choosing",
    "info": "hung up while listening to information",
    "transfer": "hung up while waiting for staff",
    "transfer_error": "the transfer to staff failed",
    "all_busy": "nobody answered, and no message was left",
    "missed": "the voicemail message was too short or empty",
    "voicemail_disabled": "voicemail is disabled for this clinic",
    "voicemail_no_audio": "the caller's audio was not available for recording",
    "voicemail_error": "the voicemail recording failed",
    "closed": "called outside opening hours, no message left",
    "unknown": "the dialled number is not configured",
}


def describe(record: dict, attached: bool = True) -> tuple[str, str]:
    caller = " ".join(str(record.get("caller") or "withheld number").split())
    name = " ".join(str(record.get("clinic_name") or "the clinic").split())
    when = record.get("start") or "unknown time"
    if record.get("outcome") == "voicemail":
        subject = f"Voicemail from {caller} - {name}"
        body = f"{caller} left a voicemail for {name} at {when}.\n"
        body += ("The message is attached." if attached
                 else "The recording was not attached; collect it from the server.")
    else:
        subject = f"Missed call from {caller} - {name}"
        body = (f"{caller} called {name} at {when} and was not connected to anyone.\n"
                f"What happened: {REASONS.get(record.get('outcome', ''), record.get('outcome', ''))}.\n"
                f"Time on the line: {record.get('duration_s')} seconds.")
    if record.get("caller"):
        body += f"\n\nPlease call back on {caller}."
    else:
        body += "\n\nThe caller withheld their number."
    body += f"\n\nCall ID: {record.get('call_id', '')}"
    return subject, body

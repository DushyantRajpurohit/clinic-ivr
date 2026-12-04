"""Email and webhook alerts for missed calls and voicemail."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import smtplib
import urllib.request
from email.message import EmailMessage
from pathlib import Path

from .calllog import describe, log_alert
from .config import Config, Location

logger = logging.getLogger("clinic-ivr.alerts")
MAX_ATTACH = 15 * 1024 * 1024


def _attachment_ok(attach: str) -> bool:
    try:
        return bool(attach) and Path(attach).is_file() and Path(attach).stat().st_size <= MAX_ATTACH
    except OSError:
        return False


def _send_email(config: Config, to: list[str], subject: str, body: str, attach: str) -> None:
    alerts = config.alerts
    if not alerts.get("smtp_host") or not to:
        return
    msg = EmailMessage()
    msg["From"] = alerts.get("smtp_from") or alerts.get("smtp_user") or "clinic-ivr@localhost"
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(body)
    if _attachment_ok(attach):
        with open(attach, "rb") as fh:
            msg.add_attachment(fh.read(), maintype="audio", subtype="wav", filename=Path(attach).name)
    port = int(alerts.get("smtp_port") or 587)
    password = os.environ.get("SMTP_PASSWORD", "")
    if port == 465:
        smtp = smtplib.SMTP_SSL(alerts["smtp_host"], port, timeout=20)
    else:
        smtp = smtplib.SMTP(alerts["smtp_host"], port, timeout=20)
    try:
        smtp.ehlo()
        if port != 465 and smtp.has_extn("starttls"):
            smtp.starttls()
            smtp.ehlo()
        if alerts.get("smtp_user") and password:
            smtp.login(alerts["smtp_user"], password)
        smtp.send_message(msg)
    finally:
        try:
            smtp.quit()
        except OSError:
            smtp.close()


def _post_webhook(url: str, secret: str, record: dict) -> None:
    payload = json.dumps({"event": record.get("outcome"), "call": record},
                         ensure_ascii=False, default=str).encode()
    req = urllib.request.Request(url, data=payload, method="POST",
                                 headers={"Content-Type": "application/json"})
    if secret:
        req.add_header("X-IVR-Signature",
                       "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest())
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


async def send_alerts(config: Config, location: Location | None, record: dict) -> None:
    outcome = record.get("outcome", "")
    if outcome == "transferred":
        return
    event = "voicemail" if outcome == "voicemail" else "missed"
    on = location.alert_on if location is not None else {"missed"}
    if event not in on:
        return
    emails = (location.alert_emails if location is not None else []) or \
        list(config.alerts.get("default_emails") or [])
    attach = record.get("recording_file") or ""
    subject, body = describe(record, attached=_attachment_ok(attach))
    if emails and config.alerts.get("smtp_host"):
        try:
            await asyncio.to_thread(_send_email, config, emails, subject, body, attach)
            log_alert(config.log_dir, f"email sent {record.get('call_id')} {outcome} -> {','.join(emails)}")
        except Exception as exc:  # noqa: BLE001 - never let delivery break a call
            logger.warning("email failed: %s", exc)
            log_alert(config.log_dir, f"email FAILED {record.get('call_id')}: {exc!r}")
    else:
        log_alert(config.log_dir,
                  f"email skipped {record.get('call_id')} {outcome} (no recipients or no SMTP host)")
    url = config.alerts.get("webhook_url") or ""
    if url:
        try:
            await asyncio.to_thread(_post_webhook, url, os.environ.get("WEBHOOK_SECRET", ""), record)
            log_alert(config.log_dir, f"webhook sent {record.get('call_id')} {outcome}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("webhook failed: %s", exc)
            log_alert(config.log_dir, f"webhook FAILED {record.get('call_id')}: {exc!r}")

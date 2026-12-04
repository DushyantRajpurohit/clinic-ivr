"""Load the generated clinics.json into typed objects for the IVR agent."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path


def last10(value: str) -> str:
    """The last 10 digits of a phone number, or '' if it has none."""
    digits = re.sub(r"\D", "", value or "")
    return digits[-10:] if len(digits) >= 10 else ""


def split_action(action: str) -> tuple[str, str]:
    kind, _, arg = action.partition(":")
    return kind or "staff", arg


@dataclass(frozen=True)
class Staff:
    name: str
    mobile: str
    e164: str


@dataclass(frozen=True)
class HoursRule:
    days: tuple[int, ...]
    start: int
    end: int


@dataclass
class Location:
    id: str
    name: str
    did: str
    e164: str
    languages: list[str]
    menu: dict[str, str]
    default_action: str
    hours: list[HoursRule] = field(default_factory=list)
    holidays: frozenset[str] = frozenset()
    after_hours: str = "voicemail"
    ring_seconds: int = 20
    queue_timeout: int = 60
    voicemail_max_seconds: int = 120
    menu_tries: int = 2
    staff: list[Staff] = field(default_factory=list)
    alert_emails: list[str] = field(default_factory=list)
    alert_on: set[str] = field(default_factory=set)
    is_clinic: bool = True

    @property
    def staff_e164(self) -> list[str]:
        return [s.e164 for s in self.staff]


@dataclass
class Config:
    timezone: str
    prompts_dir: Path
    recordings_dir: Path
    log_dir: Path
    retention: dict
    recording: dict
    alerts: dict
    number_format: str
    outbound_cli: str
    clinics: dict[str, Location]
    common: Location | None
    dids: dict[str, str]
    default_languages: list[str]
    transfer_uri_template: str = "tel:{number}"

    def location_for_did(self, did: str) -> Location | None:
        key = self.dids.get(did)
        if not key:
            return None
        if key == "common":
            return self.common
        return self.clinics.get(key)


def _location(raw: dict, *, is_clinic: bool, site_alerts: dict) -> Location:
    menu = {str(item.get("key")): str(item.get("action", "staff")) for item in raw.get("menu", [])}
    hours = [
        HoursRule(days=tuple(int(d) for d in rule.get("days", [])),
                  start=int(rule.get("start", 0)), end=int(rule.get("end", 0)))
        for rule in raw.get("hours", [])
    ]
    staff = [
        Staff(name=str(s.get("name") or "Staff"), mobile=str(s.get("mobile") or ""),
              e164=str(s.get("e164") or ""))
        for s in raw.get("staff", [])
    ]
    alert_on_raw = raw.get("alert_on")
    alert_on = (set(alert_on_raw) if alert_on_raw is not None
                else {"missed", "voicemail"} if is_clinic else {"missed"})
    return Location(
        id=str(raw.get("id") or ("common" if not is_clinic else "")),
        name=str(raw.get("name") or ("Common line" if not is_clinic else "")),
        did=str(raw.get("did") or ""),
        e164=str(raw.get("e164") or ""),
        languages=[str(l) for l in raw.get("languages", [])] or ["en"],
        menu=menu,
        default_action=str(raw.get("default_action") or "staff"),
        hours=hours,
        holidays=frozenset(str(d) for d in raw.get("holidays", [])),
        after_hours=str(raw.get("after_hours") or "voicemail"),
        ring_seconds=int(raw.get("ring_seconds") or 20),
        queue_timeout=int(raw.get("queue_timeout") or 60),
        voicemail_max_seconds=int(raw.get("voicemail_max_seconds") or 120),
        menu_tries=int(raw.get("menu_tries") or 2),
        staff=staff,
        alert_emails=[str(e) for e in raw.get("alert_emails") or site_alerts.get("default_emails", [])],
        alert_on=alert_on,
        is_clinic=is_clinic,
    )


def load_config(path: str | os.PathLike | None = None) -> Config:
    config_path = Path(path or os.environ.get("CLINIC_IVR_CONFIG", "/app/config/clinics.json"))
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    alerts = raw.get("alerts") or {}
    clinics = {
        str(cid): _location({**craw, "id": cid}, is_clinic=True, site_alerts=alerts)
        for cid, craw in (raw.get("clinics") or {}).items()
    }
    common_raw = raw.get("common_line")
    common = _location({**common_raw, "id": "common", "name": "Common line"},
                       is_clinic=False, site_alerts=alerts) if common_raw else None
    dids = {str(k): str(v) for k, v in (raw.get("dids") or {}).items()}
    trunk = raw.get("trunk") or {}
    return Config(
        timezone=str(raw.get("timezone") or "Asia/Kolkata"),
        prompts_dir=Path(str(raw.get("prompts_dir") or "/app/prompts")),
        recordings_dir=Path(str(raw.get("recordings_dir") or "/data/recordings")),
        log_dir=Path(str(raw.get("log_dir") or "/data/logs")),
        retention=raw.get("retention") or {"recordings_days": 90, "call_log_days": 365},
        recording=raw.get("recording") or {"notice": True, "voicemail": True},
        alerts=alerts,
        number_format=str(trunk.get("number_format") or "+91{n}"),
        outbound_cli=str(trunk.get("outbound_cli") or ""),
        clinics=clinics,
        common=common,
        dids=dids,
        default_languages=[str(l) for l in raw.get("default_languages") or ["hi", "en"]],
        transfer_uri_template=str(
            raw.get("transfer_uri_template")
            or os.environ.get("SIP_TRANSFER_URI_TEMPLATE")
            or "tel:{number}"
        ),
    )


def action_target(action: str) -> str:
    """clinic:sector14 -> sector14; staff -> ''."""
    return split_action(action)[1]


def is_staff_action(action: str) -> bool:
    return split_action(action)[0] in ("staff", "queue")

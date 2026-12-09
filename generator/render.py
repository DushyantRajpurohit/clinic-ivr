#!/usr/bin/env python3
"""Render the LiveKit server, SIP and clinic-ivr configuration from clinics.yaml.

    python3 generator/render.py config/clinics.yaml [--out build] [--secrets .env]

Output (in --out):
    livekit/livekit.yaml     LiveKit SFU config       -> /etc/livekit/livekit.yaml
    livekit/sip.yaml         LiveKit SIP config       -> /sip/config.yaml
    livekit/trunks.json      trunks + dispatch rule   -> bootstrap creates them via the API
    clinic-ivr/clinics.json  everything the IVR agent needs
    nftables/clinic-ivr.nft  host firewall
    prompts.txt              every sound the agent plays (deploy checks these exist)
    PROMPTS.md               what to record for each prompt, in Hindi and English
    prompts.json             the same, as {path: text} (the lab speaks these with TTS)

Secrets are read from the environment file for validation only and are never
written into build/. docker-compose.yml passes them to the containers.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import ipaddress
import json
import re
import sys
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ACTION_RE = re.compile(r"^(staff|queue|voicemail|book|info:[a-z][a-z0-9_]*|clinic:[a-z][a-z0-9_]*)$")
MENU_KEY_RE = re.compile(r"^[0-9*]$")

SITE_DEFAULTS = {
    "timezone": "Asia/Kolkata",
    "server_ip": "",
    "admin_cidrs": [],
    "client_cidrs": [],
    "api_port": 7880,
    "rtc_tcp_port": 7881,
    "rtc_port_start": 50000,
    "rtc_port_end": 60000,
    "sip_port": 5060,
    "sip_rtp_port_start": 10000,
    "sip_rtp_port_end": 20000,
    "prompts_dir": "/app/prompts",
    "recordings_dir": "/data/recordings",
    "log_dir": "/data/logs",
    "retention": {"recordings_days": 90, "call_log_days": 365},
    "recording": {"notice": True, "voicemail": True},
    "alerts": {
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_user": "",
        "smtp_from": "",
        "webhook_url": "",
        "default_emails": [],
    },
}

TRUNK_DEFAULTS = {
    "auth": "ip",
    "sbc_hosts": [],
    "sbc_port": 5060,
    "media_cidrs": [],
    "number_format": "+91{n}",
    "outbound_cli": "",
    "register": {"username": ""},
    "max_channels": 30,
}

CLINIC_DEFAULTS = {
    "languages": ["hi", "en"],
    "ring_seconds": 20,
    "queue_timeout": 60,
    "after_hours": "voicemail",
    "voicemail_max_seconds": 120,
    "hours": ["mon-sat 09:00-20:00"],
    "holidays": [],
    "menu": {"1": "staff", "2": "info:timings", "3": "info:directions", "9": "voicemail", "0": "staff"},
    "default_action": "staff",
    "menu_tries": 2,
    "alerts": {"email": [], "on": ["missed", "voicemail"]},
}


class ConfigError(Exception):
    pass


# --------------------------------------------------------------------------- helpers

def merge(base: dict, override: dict | None) -> dict:
    """Deep merge: dicts merge key by key, everything else (lists too) replaces."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def nsn(value, what: str) -> str:
    """Normalise an Indian phone number to its 10-digit national number."""
    digits = re.sub(r"\D", "", str(value))
    for prefix, length in (("0091", 14), ("91", 12), ("0", 11)):
        if len(digits) == length and digits.startswith(prefix):
            digits = digits[len(prefix):]
            break
    if len(digits) != 10 or digits[0] == "0":
        raise ConfigError(f"{what}: {value!r} is not a 10-digit Indian number")
    return digits


def fmt_number(fmt: str, n: str) -> str:
    return fmt.replace("{n}", n)


def clean_label(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._()-]", "", str(text)).strip()


def parse_days(spec: str, where: str) -> list[int]:
    spec = spec.lower()
    if spec in ("*", "daily", "all"):
        return list(range(7))
    days: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            if a not in DAY_NAMES or b not in DAY_NAMES:
                raise ConfigError(f"{where}: bad day range {part!r}")
            ia, ib = DAY_NAMES.index(a), DAY_NAMES.index(b)
            if ib < ia:
                raise ConfigError(f"{where}: day range {part!r} goes backwards")
            days.extend(range(ia, ib + 1))
        else:
            if part not in DAY_NAMES:
                raise ConfigError(f"{where}: unknown day {part!r} (use mon..sun)")
            days.append(DAY_NAMES.index(part))
    return sorted(set(days))


def parse_hours(rules: list, where: str) -> list[dict]:
    out = []
    for rule in rules:
        parts = str(rule).split()
        if len(parts) != 2:
            raise ConfigError(f"{where}: hours entry {rule!r} must look like 'mon-sat 09:00-20:00'")
        days = parse_days(parts[0], where)
        if "-" not in parts[1]:
            raise ConfigError(f"{where}: bad time range {parts[1]!r}")
        start, end = parts[1].split("-", 1)
        ms, me = TIME_RE.match(start), TIME_RE.match(end)
        if not ms or not (me or end == "24:00"):
            raise ConfigError(f"{where}: bad time range {parts[1]!r} (use HH:MM-HH:MM, 24h; 24:00 = midnight)")
        s_min = int(ms[1]) * 60 + int(ms[2])
        e_min = 1440 if end == "24:00" else int(me[1]) * 60 + int(me[2])
        if e_min <= s_min:
            raise ConfigError(f"{where}: {parts[1]!r} ends before it starts (overnight ranges: split in two)")
        out.append({"days": days, "start": s_min, "end": e_min})
    return out


def parse_action(value, where):
    value = str(value)
    if not ACTION_RE.match(value):
        raise ConfigError(f"{where}: {value!r} is not an action (staff, voicemail, book, info:<name>, clinic:<id>)")
    kind, _, arg = value.partition(":")
    if kind == "queue":
        kind = "staff"
    return (kind, arg)


def parse_menu(menu: dict, where: str) -> list[tuple[str, str, str]]:
    items = []
    for key, action in (menu or {}).items():
        key = str(key)
        if not MENU_KEY_RE.match(key):
            raise ConfigError(f"{where}: menu key {key!r} must be a single digit or * (# ends input)")
        kind, arg = parse_action(action, f"{where} menu {key}")
        items.append((key, kind, arg))
    if not items:
        raise ConfigError(f"{where}: menu is empty")
    return sorted(items)


# --------------------------------------------------------------------------- model

def build_model(raw: dict, secrets: dict, source: str) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("config file is empty or not a mapping")
    for key in raw:
        if key not in ("site", "trunk", "defaults", "clinics", "common_line"):
            raise ConfigError(f"unknown top-level key {key!r}")

    site = merge(SITE_DEFAULTS, raw.get("site"))
    trunk = merge(TRUNK_DEFAULTS, raw.get("trunk"))
    defaults = merge(CLINIC_DEFAULTS, raw.get("defaults"))

    # --- site
    if not site.get("server_ip"):
        raise ConfigError("site.server_ip is required (this server's IP on the voice network)")
    try:
        ipaddress.IPv4Address(str(site["server_ip"]))
    except ValueError:
        raise ConfigError(f"site.server_ip: {site['server_ip']!r} is not an IPv4 address") from None
    net_keys = [k for k in ("admin_cidrs", "client_cidrs") if not isinstance(site[k], list)]
    if net_keys:
        raise ConfigError(f"site.{net_keys[0]} must be a list of CIDRs")
    for key in ("admin_cidrs", "client_cidrs"):
        for cidr in site[key]:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                raise ConfigError(f"site.{key}: {cidr!r} is not a network (e.g. 10.10.30.0/24)") from None
    try:
        ZoneInfo(site["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"site.timezone: {site['timezone']!r} is not a timezone") from None
    for prefix, lo_key, hi_key in (
        ("api_port", "api_port", None),
        ("rtc_tcp_port", "rtc_tcp_port", None),
        ("rtc_port", "rtc_port_start", "rtc_port_end"),
        ("sip_port", "sip_port", None),
        ("sip_rtp_port", "sip_rtp_port_start", "sip_rtp_port_end"),
    ):
        try:
            vals = [int(site[lo_key])] + ([int(site[hi_key])] if hi_key else [])
        except (TypeError, ValueError):
            raise ConfigError(f"site.{lo_key}: ports must be whole numbers") from None
        for v in vals:
            if not 1024 <= v <= 65535:
                raise ConfigError(f"site.{lo_key}: port {v} must be inside 1024-65535")
        if hi_key and vals[0] >= vals[1]:
            raise ConfigError(f"site.{lo_key}/{hi_key} must be a non-empty range")
    for key in ("prompts_dir", "recordings_dir", "log_dir"):
        if not PurePosixPath(str(site[key])).is_absolute():
            raise ConfigError(f"site.{key} must be an absolute container path")
    if not isinstance(site["retention"], dict):
        raise ConfigError("site.retention must be a mapping")
    for key, value in site["retention"].items():
        if key not in ("recordings_days", "call_log_days"):
            raise ConfigError(f"site.retention.{key}: unknown setting")
        if not isinstance(value, int) or not 1 <= value <= 3650:
            raise ConfigError(f"site.retention.{key} must be a whole number 1-3650")
    for key in ("notice", "voicemail"):
        if not isinstance(site["recording"].get(key), bool):
            raise ConfigError(f"site.recording.{key} must be true or false")
    if not isinstance(site["alerts"], dict):
        raise ConfigError("site.alerts must be a mapping")
    try:
        smtp_port = int(site["alerts"].get("smtp_port", 587))
    except (TypeError, ValueError):
        raise ConfigError("site.alerts.smtp_port must be a whole number") from None
    if not 1 <= smtp_port <= 65535:
        raise ConfigError("site.alerts.smtp_port must be inside 1-65535")
    site["alerts"]["smtp_port"] = smtp_port
    default_emails = site["alerts"].get("default_emails", [])
    if not isinstance(default_emails, list):
        raise ConfigError("site.alerts.default_emails must be a list")
    site["alerts"]["default_emails"] = [str(e) for e in default_emails]

    # --- trunk
    if trunk["auth"] not in ("ip", "register"):
        raise ConfigError("trunk.auth must be 'ip' or 'register'")
    fmt = str(trunk["number_format"])
    if fmt.count("{n}") != 1 or not re.fullmatch(r"\+?[0-9]*\{n\}", fmt):
        raise ConfigError("trunk.number_format must be digits around one {n}, e.g. '+91{n}' or '0{n}'")
    if trunk["outbound_cli"]:
        trunk["outbound_cli"] = nsn(trunk["outbound_cli"], "trunk.outbound_cli")
    try:
        trunk["sbc_port"] = int(trunk["sbc_port"])
    except (TypeError, ValueError):
        raise ConfigError("trunk.sbc_port must be a whole number") from None
    if not 1 <= trunk["sbc_port"] <= 65535:
        raise ConfigError("trunk.sbc_port must be inside 1-65535")
    hosts = trunk.get("sbc_hosts") or []
    if not hosts:
        raise ConfigError("trunk.sbc_hosts needs at least one Jio SBC address")
    for i, host in enumerate(hosts, 1):
        try:
            ipaddress.IPv4Address(str(host))
        except ValueError:
            raise ConfigError(f"trunk.sbc_hosts: {host!r} must be an IPv4 address (ask Jio for the SBC IPs)") from None
        hosts[i - 1] = str(host)
    trunk["endpoints"] = [{"name": f"jio-{i}", "host": host} for i, host in enumerate(hosts, 1)]
    for cidr in trunk["media_cidrs"]:
        try:
            ipaddress.IPv4Network(cidr, strict=False)
        except ValueError:
            raise ConfigError(f"trunk.media_cidrs: {cidr!r} is not an IPv4 network") from None
    if trunk["auth"] == "register":
        if not trunk["register"].get("username"):
            raise ConfigError("trunk.register.username is required when auth: register")
        if not secrets.get("JIO_SIP_PASSWORD"):
            print("warning: JIO_SIP_PASSWORD missing from .env (needed for trunk auth: register)", file=sys.stderr)
    trunk["password"] = secrets.get("JIO_SIP_PASSWORD", "")
    trunk["outbound_numbers"] = []

    # --- clinics
    clinics_raw = raw.get("clinics") or []
    if not clinics_raw:
        raise ConfigError("no clinics defined")
    ids: set[str] = set()
    dids: dict[str, str] = {}
    clinics = []
    for idx, craw in enumerate(clinics_raw):
        where = f"clinics[{idx}]"
        c = merge(defaults, craw)
        cid = c.get("id", "")
        if not ID_RE.match(str(cid)):
            raise ConfigError(f"{where}.id {cid!r}: use lowercase letters, digits, underscore (e.g. sector14)")
        where = f"clinic {cid}"
        if cid in ids or cid in ("common", "unknown"):
            raise ConfigError(f"{where}: duplicate or reserved id")
        ids.add(cid)
        if not c.get("name"):
            raise ConfigError(f"{where}: name is required")
        c["name"] = clean_label(c["name"]) or f"Clinic {cid}"
        c["did"] = nsn(c.get("did", ""), f"{where}.did")
        if c["did"] in dids:
            raise ConfigError(f"{where}: number {c['did']} already used by {dids[c['did']]}")
        dids[c["did"]] = cid
        c["e164"] = fmt_number(fmt, c["did"])
        staff = c.get("staff") or []
        if not staff:
            raise ConfigError(f"{where}: at least one staff mobile is required")
        seen_mobiles = set()
        for s in staff:
            s["name"] = clean_label(s.get("name") or "Staff") or "Staff"
            s["mobile"] = nsn(s.get("mobile", ""), f"{where} staff {s['name']}")
            if s["mobile"] in seen_mobiles:
                raise ConfigError(f"{where}: staff mobile {s['mobile']} listed twice")
            seen_mobiles.add(s["mobile"])
            s["e164"] = fmt_number(fmt, s["mobile"])
        c["staff"] = staff
        if c["after_hours"] not in ("voicemail", "message"):
            raise ConfigError(f"{where}: after_hours must be 'voicemail' or 'message'")
        for key, lo, hi in (("ring_seconds", 5, 120), ("queue_timeout", 10, 600),
                            ("voicemail_max_seconds", 10, 600), ("menu_tries", 1, 5)):
            if not isinstance(c[key], int) or not lo <= c[key] <= hi:
                raise ConfigError(f"{where}: {key} must be a whole number {lo}-{hi}")
        langs = c["languages"]
        if not isinstance(langs, list) or not langs or len(langs) > 9 or \
                any(not re.fullmatch(r"[a-z]{2,3}", str(l)) for l in langs):
            raise ConfigError(f"{where}: languages must be 1-9 codes like hi, en")
        if len(set(langs)) != len(langs):
            raise ConfigError(f"{where}: languages listed twice")
        c["languages"] = [str(l) for l in langs]
        c["lang_keys"] = [(str(i), l) for i, l in enumerate(c["languages"], 1)]
        c["hours_rules"] = parse_hours(c["hours"], where)
        hol = []
        for h in c["holidays"]:
            try:
                hol.append(dt.date.fromisoformat(str(h)).isoformat())
            except ValueError:
                raise ConfigError(f"{where}: holiday {h!r} must be YYYY-MM-DD") from None
        c["holidays"] = hol
        c["menu_items"] = parse_menu(c["menu"], where)
        c["default"] = parse_action(c["default_action"], f"{where}.default_action")
        if c["default"][0] == "info":
            raise ConfigError(f"{where}.default_action can't be info: (it would loop)")
        if not isinstance(c["alerts"], dict):
            raise ConfigError(f"{where}.alerts must be a mapping")
        email = c["alerts"].get("email", [])
        on = c["alerts"].get("on", [])
        if not isinstance(email, list):
            raise ConfigError(f"{where}.alerts.email must be a list")
        if not isinstance(on, list):
            raise ConfigError(f"{where}.alerts.on must be a list")
        for unknown in set(on) - {"missed", "voicemail"}:
            raise ConfigError(f"{where}: alerts.on has unknown event {unknown!r}")
        c["alerts"]["email"] = [str(e) for e in email]
        c["alerts"]["on"] = [str(e) for e in on]
        clinics.append(c)

    # cross-references
    for c in clinics:
        for key, kind, arg in c["menu_items"] + [("default",) + c["default"]]:
            if kind == "clinic" and arg not in ids:
                raise ConfigError(f"clinic {c['id']} menu {key}: unknown clinic {arg!r}")
            if kind == "clinic" and arg == c["id"]:
                raise ConfigError(f"clinic {c['id']} menu {key}: points at itself")
        if c["queue_timeout"] < c["ring_seconds"] * len(c["staff"]):
            c.setdefault("warnings", []).append(
                f"clinic {c['id']}: queue_timeout {c['queue_timeout']}s is shorter than one pass "
                f"through {len(c['staff'])} staff ({c['ring_seconds'] * len(c['staff'])}s)")

    common = raw.get("common_line")
    if common:
        common = merge({"languages": defaults["languages"], "default_action": None,
                        "menu_tries": defaults["menu_tries"]}, common)
        if not isinstance(common["menu_tries"], int) or not 1 <= common["menu_tries"] <= 5:
            raise ConfigError("common_line.menu_tries must be a whole number 1-5")
        common["did"] = nsn(common.get("did", ""), "common_line.did")
        common["e164"] = fmt_number(fmt, common["did"])
        if common["did"] in dids:
            raise ConfigError(f"common_line.did {common['did']} is also clinic {dids[common['did']]}")
        dids[common["did"]] = "common"
        langs = common["languages"]
        if not isinstance(langs, list) or not langs or len(langs) > 9 or \
                any(not re.fullmatch(r"[a-z]{2,3}", str(l)) for l in langs):
            raise ConfigError("common_line.languages must be 1-9 codes like hi, en")
        if len(set(langs)) != len(langs):
            raise ConfigError("common_line.languages listed twice")
        common["languages"] = [str(l) for l in langs]
        common["lang_keys"] = [(str(i), l) for i, l in enumerate(common["languages"], 1)]
        common["menu_items"] = parse_menu(common.get("menu") or {}, "common_line")
        for key, kind, arg in common["menu_items"]:
            if kind != "clinic" or arg not in ids:
                raise ConfigError(f"common_line menu {key}: must be clinic:<id> of a defined clinic")
        da = common["default_action"] or f"{common['menu_items'][0][1]}:{common['menu_items'][0][2]}"
        common["default"] = parse_action(da, "common_line.default_action")
        if common["default"][0] != "clinic" or common["default"][1] not in ids:
            raise ConfigError("common_line.default_action must be clinic:<id>")

    warnings = []
    for c in clinics:
        warnings.extend(c.pop("warnings", []))
    if not site["client_cidrs"]:
        warnings.append("site.client_cidrs is empty: only this host can reach the LiveKit API/WebRTC ports")
    if trunk["auth"] == "register" and not secrets.get("JIO_SIP_PASSWORD"):
        warnings.append("trunk.auth is register but JIO_SIP_PASSWORD is missing from .env")

    # outbound CLI choices
    all_numbers = [c["e164"] for c in clinics]
    if common:
        all_numbers.append(common["e164"])
    trunk["outbound_numbers"] = [fmt_number(fmt, trunk["outbound_cli"])] if trunk["outbound_cli"] else list(dict.fromkeys(all_numbers))

    model = {
        "source": source,
        "site": site,
        "trunk": trunk,
        "clinics": clinics,
        "common_line": common or None,
        "dids": dids,
        "default_languages": [str(l) for l in defaults["languages"]],
        "warnings": warnings,
    }
    return model


# --------------------------------------------------------------------------- prompts

DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAYS_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]


def _day_phrase(days, names, to_word, and_word):
    if len(days) == 7:
        return "हर दिन" if names is DAYS_HI else "every day"
    if days == list(range(days[0], days[-1] + 1)) and len(days) > 2:
        return f"{names[days[0]]} {to_word} {names[days[-1]]}"
    words = [names[d] for d in days]
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" {and_word} " + words[-1]


def _time_en(m):
    h, mm = divmod(m, 60)
    if h == 12 and mm == 0:
        return "12 noon"
    if m in (0, 1440):
        return "midnight"
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{h12}{':%02d' % mm if mm else ''} {suffix}"


def _time_hi(m):
    h, mm = divmod(m, 60)
    part = "सुबह" if 4 <= h < 12 else "दोपहर" if h < 16 else "शाम" if h < 19 else "रात"
    h12 = h % 12 or 12
    if mm == 0:
        return f"{part} {h12} बजे"
    if mm == 30:
        return f"{part} साढ़े {h12} बजे"
    return f"{part} {h12}:{mm:02d} बजे"


def hours_text(rules, lang):
    def span(r):
        if r["start"] == 0 and r["end"] == 1440:
            return "24 घंटे" if lang == "hi" else "24 hours"
        if lang == "hi":
            return f"{_time_hi(r['start'])} से {_time_hi(r['end'])} तक"
        return f"{_time_en(r['start'])} to {_time_en(r['end'])}"
    if lang == "hi":
        return "। ".join(f"{_day_phrase(r['days'], DAYS_HI, 'से', 'और')}, {span(r)}" for r in rules)
    return "; ".join(f"{_day_phrase(r['days'], DAYS_EN, 'to', 'and')}, {span(r)}" for r in rules)


def menu_text(items, lang, names):
    phrases = {
        "staff": ("to speak to our staff", "हमारे स्टाफ़ से बात करने के लिए"),
        "voicemail": ("to leave a message", "संदेश छोड़ने के लिए"),
        "book": ("to book an appointment", "अपॉइंटमेंट बुक करने के लिए"),
        "info:timings": ("for our timings", "समय जानने के लिए"),
        "info:directions": ("for directions", "पता जानने के लिए"),
    }
    seen, out = set(), []
    for key, kind, arg in items:
        action = f"{kind}:{arg}" if arg else kind
        if action in seen:
            continue
        seen.add(action)
        if action in phrases:
            en, hi = phrases[action]
        elif kind == "clinic":
            en, hi = f"for {names[arg]}", f"{names[arg]} के लिए"
        else:
            en, hi = f"for {arg.replace('_', ' ')}", f"{arg.replace('_', ' ')} के लिए"
        spoken_key = "star" if key == "*" else key
        out.append(f"{hi} {'स्टार' if key == '*' else key} दबाएँ।" if lang == "hi" else f"{en.capitalize()}, press {spoken_key}.")
    return " ".join(out)


def build_prompts(model):
    """Every sound the agent plays, with a suggested script per language."""
    prompts: dict[str, str] = {}

    def add(path, text):
        prompts.setdefault(path, text)

    def t(lang, en, hi):
        return hi if lang == "hi" else en if lang == "en" else f"[{lang}] {en}"

    names = {c["id"]: c["name"] for c in model["clinics"]}
    lang_sets = {tuple(c["languages"]) for c in model["clinics"] if len(c["languages"]) > 1}
    if model["common_line"] and len(model["common_line"]["languages"]) > 1:
        lang_sets.add(tuple(model["common_line"]["languages"]))
    for ls in sorted(lang_sets):
        parts = []
        for key, lang in enumerate(ls, 1):
            if lang == "hi":
                parts.append(f"हिंदी के लिए {key} दबाएँ।")
            else:
                parts.append(f"For {'English' if lang == 'en' else lang}, press {key}.")
        add(f"custom/common/lang-select-{'-'.join(ls)}", ("नमस्ते। " if "hi" in ls else "") + " ".join(parts))

    all_langs = sorted({l for c in model["clinics"] for l in c["languages"]}
                       | set(model.get("default_languages", []))
                       | (set(model["common_line"]["languages"]) if model["common_line"] else set()))
    for lang in all_langs:
        add(f"custom/common/{lang}/recording-notice", t(lang,
            "Calls are recorded for quality and record-keeping. Your details are used only to manage your "
            "appointments and care. For more, please ask at the clinic.",
            "गुणवत्ता और रिकॉर्ड के लिए कॉल रिकॉर्ड की जाती है। आपकी जानकारी केवल आपकी अपॉइंटमेंट और इलाज के लिए "
            "इस्तेमाल होती है। अधिक जानकारी के लिए क्लिनिक में पूछें।"))
        add(f"custom/common/{lang}/invalid", t(lang, "Sorry, that is not a valid option.",
                                               "माफ़ कीजिए, यह सही विकल्प नहीं है।"))
        add(f"custom/common/{lang}/all-busy", t(lang,
            "Sorry, all our staff are busy right now. Please leave your name and number after the beep, "
            "and we will call you back.",
            "माफ़ कीजिए, अभी हमारे सभी कर्मचारी व्यस्त हैं। बीप के बाद अपना नाम और नंबर बताइए, हम आपको वापस कॉल करेंगे।"))
        add(f"custom/common/{lang}/vm-intro", t(lang, "Please leave your name, number and message after the beep.",
                                                "बीप के बाद अपना नाम, नंबर और संदेश बताइए।"))
        add(f"custom/common/{lang}/vm-thanks", t(lang, "Thank you. Your message has been recorded. We will call you back.",
                                                 "धन्यवाद। आपका संदेश रिकॉर्ड हो गया है। हम आपको वापस कॉल करेंगे।"))
        add(f"custom/common/{lang}/unknown-number", t(lang, "Sorry, this number is not in service.",
                                                      "क्षमा करें, यह नंबर सेवा में नहीं है।"))

    for c in model["clinics"]:
        cid, name = c["id"], c["name"]
        for lang in c["languages"]:
            add(f"custom/{cid}/{lang}/welcome", t(lang, f"Welcome to {name}.", f"{name} में आपका स्वागत है।"))
            add(f"custom/{cid}/{lang}/menu", menu_text(c["menu_items"], lang, names))
            hrs = hours_text(c["hours_rules"], lang)
            vm_en = " Please leave your name and number after the beep, and we will call you back." \
                if c["after_hours"] == "voicemail" else ""
            vm_hi = " बीप के बाद अपना नाम और नंबर बताइए, हम आपको वापस कॉल करेंगे।" \
                if c["after_hours"] == "voicemail" else ""
            add(f"custom/{cid}/{lang}/closed", t(lang,
                f"We are closed right now. Our timings are: {hrs}. In a medical emergency, please call 112.{vm_en}",
                f"अभी क्लिनिक बंद है। हमारा समय है: {hrs}। मेडिकल इमरजेंसी में 112 पर कॉल करें।{vm_hi}"))
            for _, kind, arg in c["menu_items"]:
                if kind == "info" and arg == "timings":
                    add(f"custom/{cid}/{lang}/timings", t(lang, f"We are open {hrs}.", f"हम {hrs} खुले हैं।"))
                elif kind == "info" and arg == "directions":
                    add(f"custom/{cid}/{lang}/directions", t(lang,
                        f"[Address of {name}, with a well-known landmark nearby.]", f"[{name} का पता और पास का लैंडमार्क।]"))
                elif kind == "info":
                    add(f"custom/{cid}/{lang}/{arg}", f"[{arg}: write this message]")

    booking_langs = sorted({l for c in model["clinics"] if any(k == "book" for _, k, _ in c["menu_items"])
                            for l in c["languages"]})
    for lang in booking_langs:
        add_booking_prompts(add, t, lang)

    cl = model["common_line"]
    if cl:
        for lang in cl["languages"]:
            add(f"custom/common-line/{lang}/welcome", t(lang, "Welcome. Thank you for calling.",
                                                        "नमस्ते, कॉल करने के लिए धन्यवाद।"))
            add(f"custom/common-line/{lang}/menu", menu_text(cl["menu_items"], lang, names))
    return prompts


# Booking reads out slot times, so every quarter hour a clinic could offer gets a clip.
BOOKING_FIRST_MIN = 6 * 60
BOOKING_LAST_MIN = 22 * 60 + 45
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def add_booking_prompts(add, t, lang):
    """Pieces the agent strings together: "For | today | 10:30 AM | press 1." (hi: day time "के लिए 1 दबाएँ")."""
    b = f"custom/common/{lang}/book"
    add(f"{b}/intro", t(lang, "The next free appointments are:", "अगली खाली अपॉइंटमेंट हैं:"))
    if lang != "hi":
        add(f"{b}/for", t(lang, "For", ""))
    for key in (1, 2, 3):
        add(f"{b}/press-{key}", t(lang, f"press {key}.", f"के लिए {key} दबाएँ।"))
    add(f"{b}/staff-0", t(lang, "To speak to our staff, press 0.", "स्टाफ़ से बात करने के लिए 0 दबाएँ।"))
    add(f"{b}/confirmed", t(lang, "Your appointment is booked for", "आपकी अपॉइंटमेंट"))
    add(f"{b}/confirmed-end", t(lang,
        "We will send the details to this number. Thank you for calling.",
        "के लिए बुक हो गई है। इसकी जानकारी इसी नंबर पर भेजी जाएगी। कॉल करने के लिए धन्यवाद।"))
    add(f"{b}/taken", t(lang, "Sorry, that time was just booked by someone else.",
                        "माफ़ कीजिए, यह समय अभी किसी और ने बुक कर लिया।"))
    add(f"{b}/none", t(lang, "Sorry, there are no free appointments in the next few days. "
                             "Let me connect you to our staff.",
                       "माफ़ कीजिए, अगले कुछ दिनों में कोई अपॉइंटमेंट खाली नहीं है। आपको स्टाफ़ से जोड़ रहे हैं।"))
    add(f"{b}/unavailable", t(lang, "Sorry, booking is not available right now. Let me connect you to our staff.",
                              "माफ़ कीजिए, अभी बुकिंग नहीं हो पा रही। आपको स्टाफ़ से जोड़ रहे हैं।"))
    d = f"custom/common/{lang}/day"
    add(f"{d}/today", t(lang, "today", "आज"))
    add(f"{d}/tomorrow", t(lang, "tomorrow", "कल"))
    for i, key in enumerate(DAY_KEYS):
        add(f"{d}/{key}", t(lang, DAYS_EN[i], DAYS_HI[i]))
    for m in range(BOOKING_FIRST_MIN, BOOKING_LAST_MIN + 1, 15):
        add(f"custom/common/{lang}/time/{m // 60:02d}{m % 60:02d}", t(lang, _time_en(m), _time_hi(m)))


def prompts_markdown(prompts, model):
    lines = [
        "# Prompts to record",
        "",
        f"Generated from `{model['source']}`. Suggested wording only: have someone at the clinic read it",
        "naturally, and get the recording notice checked by whoever handles your DPDP compliance.",
        "",
        "Record in a quiet room, then convert each file with `scripts/convert-prompts.sh`",
        "(48 kHz, mono, 16-bit WAV, as LiveKit expects). Files go in `prompts/<path>.wav`",
        "and are mounted into the agent container at `/app/prompts`.",
        "",
        "| File | Say this |",
        "|---|---|",
    ]
    for path, text in sorted(prompts.items()):
        lines.append(f"| `{path}.wav` | {text} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- output

def clinics_json(model):
    site = model["site"]
    trunk = model["trunk"]
    data = {
        "generated_from": model["source"],
        "timezone": site["timezone"],
        "default_languages": model["default_languages"],
        "prompts_dir": site["prompts_dir"],
        "recordings_dir": site["recordings_dir"],
        "log_dir": site["log_dir"],
        "retention": site["retention"],
        "recording": site["recording"],
        "alerts": site["alerts"],
        "trunk": {"number_format": trunk["number_format"], "outbound_cli": trunk["outbound_cli"]},
        "clinics": {},
        "dids": model["dids"],
        "common_line": None,
    }
    for c in model["clinics"]:
        data["clinics"][c["id"]] = {
            "name": c["name"],
            "did": c["did"],
            "e164": c["e164"],
            "languages": c["languages"],
            "menu": [{"key": k, "action": f"{kind}:{arg}" if arg else kind}
                     for k, kind, arg in c["menu_items"]],
            "default_action": f"{c['default'][0]}:{c['default'][1]}" if c["default"][1] else c["default"][0],
            "hours": c["hours_rules"],
            "holidays": c["holidays"],
            "after_hours": c["after_hours"],
            "ring_seconds": c["ring_seconds"],
            "queue_timeout": c["queue_timeout"],
            "voicemail_max_seconds": c["voicemail_max_seconds"],
            "menu_tries": c["menu_tries"],
            "staff": c["staff"],
            "alert_emails": c["alerts"]["email"],
            "alert_on": c["alerts"]["on"],
        }
    if model["common_line"]:
        cl = model["common_line"]
        data["common_line"] = {
            "did": cl["did"],
            "e164": cl["e164"],
            "languages": cl["languages"],
            "menu": [{"key": k, "action": f"{kind}:{arg}" if arg else kind}
                     for k, kind, arg in cl["menu_items"]],
            "default_action": f"{cl['default'][0]}:{cl['default'][1]}" if cl["default"][1] else cl["default"][0],
            "menu_tries": cl["menu_tries"],
        }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def trunks_json(model):
    site = model["site"]
    trunk = model["trunk"]
    numbers = [c["e164"] for c in model["clinics"]]
    if model["common_line"]:
        numbers.append(model["common_line"]["e164"])
    numbers = list(dict.fromkeys(numbers))
    bootstrap = {
        "inbound": {
            "name": "clinic-ivr-in",
            "numbers": numbers,
            "allowed_addresses": trunk["sbc_hosts"],
            "auth_username": trunk["register"].get("username", ""),
        },
        "outbound": {
            "name": "clinic-ivr-out",
            "address": f"{trunk['sbc_hosts'][0]}:{trunk['sbc_port']}",
            "numbers": trunk["outbound_numbers"],
            "auth_username": trunk["register"].get("username", ""),
        },
        "dispatch": {
            "name": "clinic-ivr-dispatch",
            "room_prefix": "clinic-call-",
            "agent_name": "clinic-ivr",
            "attributes": {"sip.sendDtmf": "true"},
        },
    }
    return json.dumps(bootstrap, indent=2, ensure_ascii=False) + "\n"


def render(model, out: Path):
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    prompts = build_prompts(model)
    files = {}
    for tpl in sorted((TEMPLATES / "livekit").glob("*.j2")):
        files[f"livekit/{tpl.stem}"] = env.get_template(f"livekit/{tpl.name}").render(m=model)
    files["nftables/clinic-ivr.nft"] = env.get_template("clinic-ivr.nft.j2").render(m=model)
    files["livekit/trunks.json"] = trunks_json(model)
    files["clinic-ivr/clinics.json"] = clinics_json(model)
    files["prompts.txt"] = "\n".join(sorted(prompts)) + "\n"
    files["PROMPTS.md"] = prompts_markdown(prompts, model)
    files["prompts.json"] = json.dumps(prompts, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    for rel, text in files.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return files


def load_secrets(path: Path | None) -> dict:
    if not path or not path.exists():
        return {}
    secrets = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            secrets[k.strip()] = v.strip().strip("'\"")
    return secrets


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("--out", type=Path, default=Path("build"))
    ap.add_argument("--secrets", type=Path, default=Path(".env"))
    args = ap.parse_args(argv)
    try:
        raw = yaml.safe_load(args.config.read_text(encoding="utf-8"))
        model = build_model(raw, load_secrets(args.secrets), args.config.name)
    except (ConfigError, yaml.YAMLError, OSError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    files = render(model, args.out)
    for w in model["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    n_prompts = files["prompts.txt"].count("\n")
    print(f"rendered {len(files)} files for {len(model['clinics'])} clinics into {args.out} "
          f"({n_prompts} prompts listed in PROMPTS.md)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

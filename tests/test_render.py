"""Unit tests for the config generator: python -m pytest tests"""
import copy
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))
import render  # noqa: E402

EXAMPLE = yaml.safe_load((ROOT / "config" / "clinics.example.yaml").read_text(encoding="utf-8"))


def model(mutate=None, secrets=None):
    raw = copy.deepcopy(EXAMPLE)
    if mutate:
        mutate(raw)
    return render.build_model(raw, secrets or {}, "test.yaml")


def error_for(mutate):
    with pytest.raises(render.ConfigError) as exc:
        model(mutate)
    return str(exc.value)


@pytest.mark.parametrize("raw, want", [
    ("+91 120 456 7890", "1204567890"),
    ("01204567890", "1204567890"),
    ("911204567890", "1204567890"),
    ("0091-120-4567890", "1204567890"),
    ("98765 43210", "9876543210"),
    ("+919876543210", "9876543210"),
])
def test_number_normalisation(raw, want):
    assert render.nsn(raw, "x") == want


@pytest.mark.parametrize("bad", ["12345", "0123456789", "+1 415 555 0100", ""])
def test_bad_numbers_rejected(bad):
    with pytest.raises(render.ConfigError):
        render.nsn(bad, "x")


def test_hours_parse_to_minutes():
    rules = render.parse_hours(["mon-sat 09:00-20:00", "sun 10:00-14:30"], "t")
    assert rules[0] == {"days": [0, 1, 2, 3, 4, 5], "start": 540, "end": 1200}
    assert rules[1] == {"days": [6], "start": 600, "end": 870}


def test_hours_until_midnight_and_daily():
    (rule,) = render.parse_hours(["daily 00:00-24:00"], "t")
    assert rule["days"] == list(range(7)) and rule["end"] == 1440


@pytest.mark.parametrize("bad", ["mon-sat", "mon-sat 9-20", "sat-mon 09:00-10:00", "fun 09:00-10:00",
                                 "mon 20:00-09:00"])
def test_bad_hours_rejected(bad):
    with pytest.raises(render.ConfigError):
        render.parse_hours([bad], "t")


def test_example_renders(tmp_path):
    files = render.render(model(), tmp_path)
    assert len(files) == 8
    livekit = files["livekit/livekit.yaml"]
    assert "port: 7880" in livekit and "node_ip: 10.10.20.5" in livekit
    sip = files["livekit/sip.yaml"]
    assert "sip_port: 5060" in sip and "rtp_port: \"10000-20000\"" in sip
    clinics = json.loads(files["clinic-ivr/clinics.json"])
    assert clinics["clinics"]["sector14"]["staff"][0]["mobile"] == "9876543210"
    assert clinics["default_languages"] == ["hi", "en"]
    assert clinics["dids"]["1204567895"] == "common"
    trunks = json.loads(files["livekit/trunks.json"])
    assert "+911204567890" in trunks["inbound"]["numbers"]
    assert trunks["dispatch"]["agent_name"] == "clinic-ivr"
    assert trunks["dispatch"]["attributes"]["sip.sendDtmf"] == "true"
    assert "custom/sector14/hi/welcome" in files["prompts.txt"]
    assert "custom/common/lang-select-hi-en" in files["prompts.txt"]


def test_secrets_never_reach_build(tmp_path):
    secrets = {"JIO_SIP_PASSWORD": "trunk-secret", "LIVEKIT_API_SECRET": "api-secret"}
    files = render.render(model(secrets=secrets), tmp_path)
    for text in files.values():
        assert "trunk-secret" not in text
        assert "api-secret" not in text


def test_firewall_only_allows_known_networks(tmp_path):
    nft = render.render(model(), tmp_path)["nftables/clinic-ivr.nft"]
    assert "policy drop" in nft
    assert "49.44.0.10" in nft and "49.44.0.11" in nft
    assert "10.10.30.0/24" in nft
    assert "udp dport 5060 accept" in nft
    assert "udp dport 10000-20000 accept" in nft
    assert "tcp dport { 7880, 7881 } accept" in nft


def test_cross_clinic_menu_is_validated():
    def m(raw):
        raw["clinics"][0].setdefault("menu", {})["4"] = "clinic:nowhere"
    assert "unknown clinic" in error_for(m)


def test_register_mode_uses_username_and_env_password(tmp_path):
    def m(raw):
        raw["trunk"]["auth"] = "register"
        raw["trunk"]["register"] = {"username": "jio-user"}
    built = model(m, secrets={"JIO_SIP_PASSWORD": "pw"})
    assert built["trunk"]["password"] == "pw"
    assert "WARNING" not in built["trunk"]["password"]
    files = render.render(built, tmp_path)
    trunks = json.loads(files["livekit/trunks.json"])
    assert trunks["inbound"]["auth_username"] == "jio-user"
    assert "pw" not in files["livekit/trunks.json"]


def test_register_mode_without_password_warns():
    def m(raw):
        raw["trunk"]["auth"] = "register"
        raw["trunk"]["register"] = {"username": "jio-user"}
    assert any("JIO_SIP_PASSWORD" in w for w in model(m)["warnings"])


@pytest.mark.parametrize("mutate, fragment", [
    (lambda r: r["clinics"][1].update(did=r["clinics"][0]["did"]), "already used"),
    (lambda r: r["clinics"][1].update(id=r["clinics"][0]["id"]), "duplicate"),
    (lambda r: r["clinics"][0].update(id="Sector-14"), "lowercase"),
    (lambda r: r["clinics"][0].update(staff=[]), "at least one staff"),
    (lambda r: r["clinics"][0].update(menu={"#": "staff"}), "single digit"),
    (lambda r: r["clinics"][0].update(menu={"1": "dial:999"}), "not an action"),
    (lambda r: r["clinics"][0].update(menu={"1": "clinic:nowhere"}), "unknown clinic"),
    (lambda r: r["clinics"][0].update(default_action="info:timings"), "can't be info"),
    (lambda r: r["clinics"][0].update(holidays=["25-12-2026"]), "YYYY-MM-DD"),
    (lambda r: r["common_line"].update(did=r["clinics"][0]["did"]), "also clinic"),
    (lambda r: r["common_line"].update(menu={"1": "staff"}), "must be clinic"),
    (lambda r: r["trunk"].update(number_format="91"), "{n}"),
    (lambda r: r["trunk"].update(sbc_hosts=[]), "sbc_hosts"),
    (lambda r: r["site"].update(server_ip=""), "server_ip is required"),
    (lambda r: r["site"].update(sip_port=80), "1024-65535"),
    (lambda r: r.update(clinic=[]), "unknown top-level"),
])
def test_validation_errors(mutate, fragment):
    assert fragment in error_for(mutate)


def test_names_are_sanitised_for_config_files():
    def m(raw):
        raw["clinics"][0]["name"] = "Sector 14; [evil]\nexten => x"
    c = model(m)["clinics"][0]
    assert ";" not in c["name"] and "\n" not in c["name"] and "[" not in c["name"]


def test_timeout_warning_for_linear():
    def m(raw):
        raw["clinics"][1]["queue_timeout"] = 30
    assert any("indirapuram" in w for w in model(m)["warnings"])


def test_hours_text_round_the_clock():
    rules = render.parse_hours(["daily 00:00-24:00"], "t")
    assert render.hours_text(rules, "en") == "every day, 24 hours"
    assert render.hours_text(rules, "hi") == "हर दिन, 24 घंटे"


def test_prompts_text_for_hours():
    prompts = render.build_prompts(model())
    assert "Monday to Saturday, 9 AM to 8 PM" in prompts["custom/sector14/en/timings"]
    assert "सोमवार से शनिवार, सुबह 9 बजे से रात 8 बजे तक" in prompts["custom/sector14/hi/timings"]
    assert prompts["custom/common/lang-select-hi-en"].startswith("नमस्ते।")


def test_common_line_renders_and_is_validated():
    m = model()
    common = m["common_line"]
    assert common["did"] == "1204567895"
    assert [(kind, arg) for _, kind, arg in common["menu_items"]][:2] == [
        ("clinic", "sector14"), ("clinic", "indirapuram")]


def test_outbound_cli_overrides_trunk_numbers():
    def m(raw):
        raw["trunk"]["outbound_cli"] = "01204567899"
    built = model(m)
    trunks = json.loads(render.trunks_json(built))
    assert trunks["outbound"]["numbers"] == ["+911204567899"]

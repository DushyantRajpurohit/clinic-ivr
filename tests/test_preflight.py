"""Tests for scripts/preflight.py production readiness checks."""
import copy
import sys
import wave
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))
sys.path.insert(0, str(ROOT / "scripts"))

import preflight  # noqa: E402
import render  # noqa: E402

EXAMPLE = yaml.safe_load((ROOT / "config" / "clinics.example.yaml").read_text(encoding="utf-8"))


def _write_wav(path: Path, *, rate: int = 48000, channels: int = 1, frames: int = 480) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x01\x00" * frames * channels)


def _prod_yaml() -> dict:
    data = copy.deepcopy(EXAMPLE)
    data["site"]["server_ip"] = "10.20.30.40"
    data["site"]["admin_cidrs"] = ["10.20.40.0/24"]
    data["site"]["client_cidrs"] = ["10.20.40.0/24"]
    data["site"]["alerts"]["smtp_host"] = "smtp.clinic.in"
    data["site"]["alerts"]["smtp_user"] = "alerts@clinic.in"
    data["site"]["alerts"]["smtp_from"] = "alerts@clinic.in"
    data["site"]["alerts"]["default_emails"] = ["admin@clinic.in"]
    data["trunk"]["sbc_hosts"] = ["49.44.99.10"]
    data["clinics"] = [
        {
            "id": "main",
            "name": "Main Clinic",
            "did": "1205551100",
            "staff": [{"name": "Desk", "mobile": "9811112200"}],
            "alerts": {"email": ["main@clinic.in"]},
        }
    ]
    data.pop("common_line", None)
    return data


def test_preflight_flags_example_placeholders_and_missing_env(tmp_path):
    cfg = tmp_path / "clinics.yaml"
    cfg.write_text(yaml.safe_dump(EXAMPLE), encoding="utf-8")
    res = preflight.run_preflight(cfg, tmp_path / ".env", tmp_path / "prompts")
    joined = "\n".join(res["errors"])
    assert "missing" in joined
    assert "site.server_ip" in joined
    assert "trunk.sbc_hosts" in joined
    assert "missing prompt WAV(s)" in joined


def test_preflight_passes_with_real_config_secrets_and_prompts(tmp_path):
    data = _prod_yaml()
    cfg = tmp_path / "clinics.yaml"
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(
        "LIVEKIT_API_KEY=prodkey\n"
        "LIVEKIT_API_SECRET=0123456789abcdef0123456789abcdef\n"
        "SMTP_PASSWORD=secret\n",
        encoding="utf-8",
    )
    prompts_dir = tmp_path / "prompts"
    model = render.build_model(data, {}, cfg.name)
    for name in render.build_prompts(model):
        _write_wav(prompts_dir / f"{name}.wav")

    res = preflight.run_preflight(cfg, env, prompts_dir)
    assert res["errors"] == []
    assert res["warnings"] == []


def test_preflight_rejects_wrong_wav_format(tmp_path):
    data = _prod_yaml()
    cfg = tmp_path / "clinics.yaml"
    cfg.write_text(yaml.safe_dump(data), encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(
        "LIVEKIT_API_KEY=prodkey\n"
        "LIVEKIT_API_SECRET=0123456789abcdef0123456789abcdef\n"
        "SMTP_PASSWORD=secret\n",
        encoding="utf-8",
    )
    prompts_dir = tmp_path / "prompts"
    model = render.build_model(data, {}, cfg.name)
    for name in render.build_prompts(model):
        _write_wav(prompts_dir / f"{name}.wav")
    # Overwrite one prompt with 8 kHz stereo
    _write_wav(prompts_dir / "custom/main/hi/welcome.wav", rate=8000, channels=2)

    res = preflight.run_preflight(cfg, env, prompts_dir)
    assert any("bad prompt format: custom/main/hi/welcome.wav: 2ch" in e for e in res["errors"])

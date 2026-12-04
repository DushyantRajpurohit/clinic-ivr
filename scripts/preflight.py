#!/usr/bin/env python3
"""Production readiness check for clinic-ivr.

Validates clinics.yaml, .env secrets, placeholder values, and prompt WAV files
(presence and 48 kHz mono 16-bit PCM format) before running deploy.sh.

    python3 scripts/preflight.py [config/clinics.yaml] [--env .env] [--prompts prompts]
"""
from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))

import render  # noqa: E402

EXAMPLE_IPS = {"10.10.20.5"}
EXAMPLE_CIDRS = {"10.10.30.0/24"}
EXAMPLE_SBCS = {"49.44.0.10", "49.44.0.11"}
EXAMPLE_DIDS = {"1204567890", "1204567891", "1204567892", "1204567893", "1204567894", "1204567895"}
EXAMPLE_MOBILES = {"9876543210", "9876543211", "9876543212", "9876543213", "9876543214", "9876543215", "9876543216"}


def check_wav(path: Path) -> str | None:
    """Return an error string if path is not a 48 kHz mono 16-bit PCM WAV, else None."""
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getcomptype() != "NONE":
                return f"compressed ({wav.getcomptype()}), expected PCM"
            if wav.getsampwidth() != 2:
                return f"{wav.getsampwidth() * 8}-bit, expected 16-bit"
            if wav.getnchannels() != 1:
                return f"{wav.getnchannels()}ch, expected mono"
            if wav.getframerate() != 48000:
                return f"{wav.getframerate()} Hz, expected 48000 Hz"
            if wav.getnframes() == 0:
                return "empty audio (0 frames)"
    except (OSError, wave.Error, EOFError) as exc:
        return f"unreadable WAV ({exc})"
    return None


def run_preflight(config_path: Path, env_path: Path, prompts_dir: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    info: list[str] = []

    secrets = render.load_secrets(env_path)
    if not env_path.is_file():
        errors.append(f"missing {env_path} (copy .env.example to .env and fill in secrets)")
    else:
        api_key = secrets.get("LIVEKIT_API_KEY", "")
        api_secret = secrets.get("LIVEKIT_API_SECRET", "")
        if not api_key or api_key == "change-me":
            errors.append(".env: LIVEKIT_API_KEY is missing or still 'change-me'")
        if len(api_secret) < 32 or "change-me" in api_secret:
            errors.append(".env: LIVEKIT_API_SECRET must be at least 32 characters and not a placeholder")

    model = None
    if not config_path.is_file():
        errors.append(f"missing {config_path} (copy config/clinics.example.yaml and fill in clinic data)")
    else:
        try:
            raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            model = render.build_model(raw, secrets, config_path.name)
        except (render.ConfigError, yaml.YAMLError, OSError) as exc:
            errors.append(f"config error: {exc}")

    if model is not None:
        warnings.extend(model["warnings"])
        site = model["site"]
        trunk = model["trunk"]

        info.append(
            f"config: {len(model['clinics'])} clinic(s), "
            f"common line: {'yes' if model['common_line'] else 'no'}, "
            f"trunk auth: {trunk['auth']}, timezone: {site['timezone']}"
        )

        if site["server_ip"] in EXAMPLE_IPS:
            errors.append(f"site.server_ip is still the example address ({site['server_ip']})")
        if not site["admin_cidrs"]:
            warnings.append("site.admin_cidrs is empty (SSH will be open to all IPs)")
        elif set(site["admin_cidrs"]) & EXAMPLE_CIDRS:
            errors.append("site.admin_cidrs still contains example CIDR 10.10.30.0/24")
        if set(site["client_cidrs"]) & EXAMPLE_CIDRS:
            warnings.append("site.client_cidrs still contains example CIDR 10.10.30.0/24")
        if set(trunk["sbc_hosts"]) & EXAMPLE_SBCS:
            errors.append("trunk.sbc_hosts still contains example Jio SBC IPs (49.44.0.10/11)")

        for c in model["clinics"]:
            if c["did"] in EXAMPLE_DIDS:
                errors.append(f"clinic {c['id']}: DID {c['did']} is still an example number")
            for s in c["staff"]:
                if s["mobile"] in EXAMPLE_MOBILES:
                    errors.append(f"clinic {c['id']}: staff {s['name']} mobile {s['mobile']} is an example number")
            for em in c["alerts"]["email"]:
                if em.endswith("@example.com"):
                    warnings.append(f"clinic {c['id']}: alert email {em} uses example.com")
        if model["common_line"] and model["common_line"]["did"] in EXAMPLE_DIDS:
            errors.append(f"common_line: DID {model['common_line']['did']} is still an example number")

        alerts = site["alerts"]
        if alerts.get("smtp_host", "").endswith("example.com"):
            warnings.append(f"site.alerts.smtp_host is still {alerts['smtp_host']}")
        if alerts.get("smtp_host") and alerts.get("smtp_user") and not secrets.get("SMTP_PASSWORD"):
            warnings.append("SMTP_PASSWORD is empty in .env while smtp_user is configured")
        if alerts.get("webhook_url") and not secrets.get("WEBHOOK_SECRET"):
            warnings.append("WEBHOOK_SECRET is empty in .env while webhook_url is configured")
        if trunk["auth"] == "register" and not secrets.get("JIO_SIP_PASSWORD"):
            errors.append("trunk.auth is register but JIO_SIP_PASSWORD is missing in .env")

        prompts = render.build_prompts(model)
        missing = []
        bad_wavs = []
        for name in sorted(prompts):
            wav_path = prompts_dir / f"{name}.wav"
            if not wav_path.is_file():
                missing.append(f"{name}.wav")
            else:
                problem = check_wav(wav_path)
                if problem:
                    bad_wavs.append(f"{name}.wav: {problem}")

        info.append(
            f"prompts: {len(prompts) - len(missing)}/{len(prompts)} present in {prompts_dir}"
        )
        if missing:
            sample = ", ".join(missing[:5])
            more = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
            errors.append(f"{len(missing)} missing prompt WAV(s): {sample}{more}")
        for problem in bad_wavs[:10]:
            errors.append(f"bad prompt format: {problem}")
        if len(bad_wavs) > 10:
            errors.append(f"... and {len(bad_wavs) - 10} more badly formatted prompt WAV(s)")

    return {"errors": errors, "warnings": warnings, "info": info}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", nargs="?", type=Path, default=Path("config/clinics.yaml"))
    ap.add_argument("--env", type=Path, default=Path(".env"))
    ap.add_argument("--prompts", type=Path, default=Path("prompts"))
    ap.add_argument("--allow-missing-prompts", action="store_true",
                    help="treat missing prompt WAVs as warnings instead of errors")
    args = ap.parse_args(argv)

    result = run_preflight(args.config, args.env, args.prompts)
    errors = list(result["errors"])
    warnings = list(result["warnings"])
    if args.allow_missing_prompts:
        kept = []
        for err in errors:
            if "missing prompt WAV(s)" in err:
                warnings.append(err)
            else:
                kept.append(err)
        errors = kept

    for line in result["info"]:
        print(f"INFO  {line}")
    for line in warnings:
        print(f"WARN  {line}")
    for line in errors:
        print(f"FAIL  {line}")

    if errors:
        print(f"\nPreflight failed with {len(errors)} error(s) and {len(warnings)} warning(s).")
        return 1
    print(f"\nPreflight passed ({len(warnings)} warning(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

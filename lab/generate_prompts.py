#!/usr/bin/env python3
"""Synthesise placeholder voice prompts for the lab (NOT for production: record real voices).

    python3 generate_prompts.py prompts.json OUT_DIR [--rate 48000] [--cache DIR]

prompts.json maps "<path>" -> text; each becomes OUT_DIR/<path>.wav, mono 16-bit at
--rate (48 kHz for the LiveKit agent, 8 kHz for the lab Asterisk).

Voices, best available first (all offline):
  Piper neural TTS: the Linux build at /opt/ivr-lab-piper, voices hi_IN-pratham and
    en_US-lessac in $IVR_LAB_VOICES or <Windows LocalAppData>/clinic-ivr-lab/voices
  espeak-ng: robotic, only so the lab still works without Piper
Mixed Hindi/English prompts (the language menu) are split by sentence so each part
is spoken by the right voice. Clips are cached by text.
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
PIPER = "/opt/ivr-lab-piper/piper/piper"
PIPER_VOICES = {"hi": "hi_IN-pratham-medium.onnx", "en": "en_US-lessac-medium.onnx"}


def lab_text(text: str) -> str:
    """The generator leaves [bracketed] placeholders for things only the clinic knows."""
    if not text.startswith("["):
        return text
    if DEVANAGARI.search(text):
        return "यहाँ क्लिनिक का पता और पास का लैंडमार्क बताया जाएगा।"
    return "This is where the clinic's address and a nearby landmark will be."


def chunks(text: str) -> list[tuple[str, str]]:
    """Sentences grouped into runs of the same script: [(lang, text), ...]."""
    out: list[tuple[str, str]] = []
    for sentence in re.split(r"(?<=[।.?!])\s+", text.strip()):
        if not sentence:
            continue
        lang = "hi" if DEVANAGARI.search(sentence) else "en"
        if out and out[-1][0] == lang:
            out[-1] = (lang, out[-1][1] + " " + sentence)
        else:
            out.append((lang, sentence))
    return out


def find_piper_voices() -> dict[str, str]:
    if not os.access(PIPER, os.X_OK):
        return {}
    dirs = [os.environ.get("IVR_LAB_VOICES", "")]
    dirs += glob.glob("/mnt/c/Users/*/AppData/Local/clinic-ivr-lab/voices")
    for d in filter(None, dirs):
        found = {lang: str(Path(d) / f) for lang, f in PIPER_VOICES.items() if (Path(d) / f).exists()}
        if found:
            return found
    return {}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("prompts", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--cache", type=Path, default=Path("/var/tmp/ivr-lab-voice-cache"))
    args = ap.parse_args()
    prompts = json.loads(args.prompts.read_text(encoding="utf-8"))
    args.cache.mkdir(parents=True, exist_ok=True)
    piper = find_piper_voices()

    def engine(lang: str) -> str:
        return "piper" if lang in piper else "espeak"

    with tempfile.TemporaryDirectory() as tmp:
        for path, text in prompts.items():
            # booking pieces are strung together at call time ("For | today | 10:30 AM | press 1"):
            # keep their edges tight so the sentence flows
            piece = any(f"/{d}/" in path for d in ("book", "day", "time"))
            parts = []
            for i, (lang, chunk) in enumerate(chunks(lab_text(str(text)))):
                key = hashlib.sha1(f"{lang}|{engine(lang)}|{chunk}".encode()).hexdigest()
                clip = args.cache / f"{key}.wav"
                if not clip.exists():
                    if engine(lang) == "piper":
                        subprocess.run([PIPER, "-m", piper[lang], "-f", str(clip)],
                                       input=chunk.encode("utf-8"), check=True,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    else:
                        voice = "hi" if lang == "hi" else "en-us"
                        subprocess.run(["espeak-ng", "-v", voice, "-s", "145", "-w", str(clip), chunk],
                                       check=True)
                part = Path(tmp) / f"{i}.wav"
                # a short breath between the Hindi and English parts of one prompt
                subprocess.run(["sox", "-q", str(clip), "-r", str(args.rate), "-c", "1", "-b", "16",
                                str(part), *(["silence", "1", "0.02", "0.5%", "reverse", "silence", "1", "0.02",
                                              "0.5%", "reverse", "pad", "0", "0.08"] if piece else
                                             ["pad", "0", "0.25"])], check=True)
                parts.append(str(part))
            dst = args.out / f"{path}.wav"
            dst.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["sox", "-q", *parts, str(dst), "pad", "0.02" if piece else "0.15", "0"], check=True)
    names = {"piper": "Piper (neural)", "espeak": "espeak-ng"}
    print(f"generated {len(prompts)} prompts under {args.out} at {args.rate} Hz "
          f"(English: {names[engine('en')]}, Hindi: {names[engine('hi')]})")


if __name__ == "__main__":
    main()

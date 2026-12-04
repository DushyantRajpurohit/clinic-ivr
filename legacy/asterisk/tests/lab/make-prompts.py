#!/usr/bin/env python3
"""Synthesise placeholder voice prompts for the lab (NOT for production: record real voices).

    python3 make-prompts.py build/prompts.json <sounds dir> [--cache DIR]

Voices, best available first (all offline):
  Piper neural TTS (Linux build at /opt/ivr-lab-piper, voices hi_IN-pratham / en_US-lessac
  in $IVR_LAB_VOICES or <Windows LocalAppData>/clinic-ivr-lab/voices), else
  Hindi: espeak-ng; English: the Windows voice via powershell.exe, else espeak-ng.
Each prompt becomes <sounds dir>/<path>.wav, 8 kHz mono 16-bit. Clips are cached by text.
"""
import glob
import os
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
HERE = Path(__file__).resolve().parent


def lab_text(text: str) -> str:
    """The generator leaves [bracketed] placeholders for things only the clinic knows."""
    if not text.startswith("["):
        return text
    if DEVANAGARI.search(text):
        return "यहाँ क्लिनिक का पता और पास का लैंडमार्क बताया जाएगा।"
    return "This is where the clinic's address and a nearby landmark will be."


def chunks(text: str):
    """Split into sentences and group runs of the same script, so mixed Hindi/English
    prompts (the language menu) are spoken by the right voice."""
    out = []
    for sentence in re.split(r"(?<=[।.?!])\s+", text.strip()):
        if not sentence:
            continue
        lang = "hi" if DEVANAGARI.search(sentence) else "en"
        if out and out[-1][0] == lang:
            out[-1] = (lang, out[-1][1] + " " + sentence)
        else:
            out.append((lang, sentence))
    return out


PIPER = "/opt/ivr-lab-piper/piper/piper"
PIPER_VOICES = {"hi": "hi_IN-pratham-medium.onnx", "en": "en_US-lessac-medium.onnx"}


def find_piper_voices() -> dict:
    """{lang: model path} for every language Piper can speak here."""
    if not os.access(PIPER, os.X_OK):
        return {}
    dirs = [os.environ.get("IVR_LAB_VOICES", "")] + glob.glob("/mnt/c/Users/*/AppData/Local/clinic-ivr-lab/voices")
    for d in filter(None, dirs):
        found = {lang: str(Path(d) / f) for lang, f in PIPER_VOICES.items() if (Path(d) / f).exists()}
        if found:
            return found
    return {}


def have_windows_voice() -> bool:
    return shutil.which("powershell.exe") is not None and shutil.which("wslpath") is not None


def to_windows(path: Path) -> str:
    return subprocess.check_output(["wslpath", "-w", str(path)], text=True).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompts", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--cache", type=Path, default=Path("/var/tmp/ivr-lab-voice-cache"))
    args = ap.parse_args()
    prompts = json.loads(args.prompts.read_text(encoding="utf-8"))
    args.cache.mkdir(parents=True, exist_ok=True)
    piper = find_piper_voices()
    windows = "en" not in piper and have_windows_voice()

    def engine(lang):
        return "piper" if lang in piper else "win" if windows and lang == "en" else "espeak"

    # 1. work out every clip needed, synthesise the missing ones
    plan, english_jobs = {}, []
    for path, text in prompts.items():
        clips = []
        for lang, chunk in chunks(lab_text(text)):
            key = hashlib.sha1(f"{lang}|{engine(lang)}|{chunk}".encode()).hexdigest()
            clip = args.cache / f"{key}.wav"
            clips.append(clip)
            if clip.exists():
                continue
            if engine(lang) == "piper":
                subprocess.run([PIPER, "-m", piper[lang], "-f", str(clip)], input=chunk.encode("utf-8"),
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif engine(lang) == "win":
                if all(c != clip for c, _ in english_jobs):  # same sentence in several prompts
                    english_jobs.append((clip, chunk))
            else:
                voice = "hi" if lang == "hi" else "en-us"
                subprocess.run(["espeak-ng", "-v", voice, "-s", "140", "-w", str(clip), chunk], check=True)
        plan[path] = clips

    if english_jobs:
        # powershell.exe can't write into WSL's filesystem reliably; use a Windows temp dir
        win_tmp = Path(subprocess.check_output(["wslpath", "-u", subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command", "[IO.Path]::GetTempPath()"], text=True).strip()], text=True).strip())
        work = Path(tempfile.mkdtemp(prefix="ivr-lab-", dir=win_tmp))
        job = work / "job.tsv"
        lines = [f"{to_windows(work / (c.stem + '.wav'))}\t{t}" for c, t in english_jobs]
        job.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        to_windows(HERE / "sapi-batch.ps1"), to_windows(job)], check=True,
                       stdout=subprocess.DEVNULL)
        for clip, _ in english_jobs:
            shutil.move(str(work / (clip.stem + ".wav")), clip)
        shutil.rmtree(work, ignore_errors=True)

    # 2. join each prompt's clips, convert to 8 kHz mono 16-bit
    with tempfile.TemporaryDirectory() as tmp:
        for path, clips in plan.items():
            parts = []
            for i, clip in enumerate(clips):
                part = Path(tmp) / f"{i}.wav"
                subprocess.run(["sox", str(clip), "-r", "8000", "-c", "1", "-b", "16", str(part),
                                "pad", "0", "0.25"], check=True)
                parts.append(str(part))
            dst = args.out / f"{path}.wav"
            dst.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["sox", *parts, str(dst)], check=True)
    names = {"piper": "Piper", "win": "Windows voice", "espeak": "espeak-ng"}
    print(f"{len(plan)} prompts written to {args.out} "
          f"(English: {names[engine('en')]}, Hindi: {names[engine('hi')]})")


if __name__ == "__main__":
    main()

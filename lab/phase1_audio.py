"""Audio checks for phase1_test.py. Runs inside the agent image (needs numpy).

Input (argv[1]): JSON list of jobs
  {"id": ..., "recording": path, "templates": {label: path, ...}}
Output (stdout): JSON {id: {label: {"score": float, "at": seconds}}, ...}

The score is the best correlation between the template's spectral envelope
(log energy in 20 telephone bands, every 10 ms) and any stretch of the
recording: 1.0 = identical. The test phone hears the prompt after Opus (inside
LiveKit) and G.711 (to the phone), so the envelope is compared, not samples.
"""
from __future__ import annotations

import json
import sys
import wave

import numpy as np

RATE = 8000


def load(path: str) -> np.ndarray:
    with wave.open(path, "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        data = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError(f"{path}: expected 16-bit audio")
    samples = np.frombuffer(data, dtype="<i2").astype(np.float64)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != RATE:
        if rate % RATE:
            raise ValueError(f"{path}: cannot resample {rate} Hz")
        factor = rate // RATE
        # Box low-pass then decimate: good enough for speech correlation.
        trimmed = samples[: len(samples) // factor * factor]
        samples = trimmed.reshape(-1, factor).mean(axis=1)
    return samples


def trim_silence(x: np.ndarray, floor: float = 0.02) -> np.ndarray:
    if not len(x):
        return x
    level = np.abs(x)
    loud = np.nonzero(level > floor * level.max())[0]
    return x[loud[0]: loud[-1] + 1] if len(loud) else x


FRAME = 200   # 25 ms at 8 kHz
HOP = 80      # 10 ms
NFFT = 256
EDGES = np.geomspace(200, 3400, 21)  # 20 log-spaced telephone bands


def band_energy(x: np.ndarray) -> np.ndarray:
    """Band energies per 10 ms frame (frames x 20).

    Speech codecs (Opus inside LiveKit, G.711 to the phone) keep what speech
    sounds like, not the exact waveform, so compare spectral envelopes rather
    than samples.
    """
    if len(x) < FRAME:
        return np.zeros((0, len(EDGES) - 1))
    count = 1 + (len(x) - FRAME) // HOP
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(count)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * np.hanning(FRAME), NFFT)) ** 2
    freqs = np.fft.rfftfreq(NFFT, 1 / RATE)
    return np.stack([spec[:, (freqs >= lo) & (freqs < hi)].sum(axis=1)
                     for lo, hi in zip(EDGES[:-1], EDGES[1:])], axis=1)


def ncc_peak(signal_bands: np.ndarray, template: np.ndarray) -> tuple[float, int]:
    """Best Pearson correlation of the template's log envelope against any
    stretch of the recording. Both sides use the same log floor (30 dB under
    the template's loudest band), so pauses inside a prompt compare fairly.
    Returns (score, offset in samples)."""
    tb = band_energy(trim_silence(template))
    m = len(tb)
    if m == 0 or len(signal_bands) < m:
        return 0.0, 0
    floor = tb.max() * 1e-3 + 1e-9
    t = np.log10(tb + floor)
    r = np.log10(signal_bands + floor)
    t = t - t.mean()
    t_norm = np.linalg.norm(t)
    if t_norm == 0:
        return 0.0, 0
    n = len(r) - m + 1
    num = np.zeros(n)
    for b in range(r.shape[1]):
        num += np.correlate(r[:, b], t[:, b], mode="valid")
    row_sum = r.sum(axis=1)
    row_sq = (r * r).sum(axis=1)
    cs = np.concatenate(([0.0], np.cumsum(row_sum)))
    cs2 = np.concatenate(([0.0], np.cumsum(row_sq)))
    win_sum = cs[m:] - cs[:-m]
    win_sq = cs2[m:] - cs2[:-m]
    var = win_sq - win_sum * win_sum / (m * r.shape[1])
    score = num / (np.sqrt(np.maximum(var, 1e-9)) * t_norm)
    best = int(np.argmax(score))
    return float(score[best]), best * HOP


def main() -> None:
    jobs = json.loads(open(sys.argv[1], encoding="utf-8").read())
    cache: dict[str, np.ndarray] = {}
    out: dict[str, dict] = {}
    for job in jobs:
        try:
            rec = load(job["recording"])
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            out[job["id"]] = {"error": str(exc)}
            continue
        result = {"seconds": round(len(rec) / RATE, 1)}
        rec_bands = band_energy(rec)
        for label, path in job["templates"].items():
            if path not in cache:
                cache[path] = load(path)
            score, at = ncc_peak(rec_bands, cache[path])
            result[label] = {"score": round(score, 3), "at": round(at / RATE, 2)}
        out[job["id"]] = result
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()

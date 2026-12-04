"""Prompt playback for the IVR: 48 kHz mono frames into a LiveKit audio track."""
from __future__ import annotations

import asyncio
import logging
import math
import wave
from array import array
from pathlib import Path

from livekit import rtc

try:
    import audioop
except ImportError:  # Python 3.13+: prompts must already be 48 kHz mono
    audioop = None  # type: ignore[assignment]

logger = logging.getLogger("clinic-ivr.audio")

SAMPLE_RATE = 48000
CHANNELS = 1
# Frames handed to the SDK per call. Each capture_frame() is a Python->Rust
# round trip; 100 ms instead of 20 ms cut this thread's CPU about in half when
# profiled. Barge-in still stops within ~100 ms: the queue is cleared on a key.
FRAME_MS = 100
BYTES_PER_FRAME = SAMPLE_RATE * FRAME_MS // 1000 * 2


def load_prompt(path: Path) -> bytes:
    with wave.open(str(path), "rb") as wav:
        if wav.getcomptype() != "NONE":
            raise ValueError(f"{path.name}: must be uncompressed PCM WAV")
        if wav.getsampwidth() != 2:
            raise ValueError(f"{path.name}: must be 16-bit PCM WAV")
        channels = wav.getnchannels()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if channels < 1 or channels > 2:
        raise ValueError(f"{path.name}: must be mono or stereo")
    if rate <= 0:
        raise ValueError(f"{path.name}: bad sample rate")
    if channels != CHANNELS or rate != SAMPLE_RATE:
        if audioop is None:
            raise ValueError(f"{path.name}: is {rate} Hz/{channels}ch; convert prompts to 48 kHz mono")
        if channels == 2:
            frames = audioop.tomono(frames, 2, 0.5, 0.5)
        frames, _ = audioop.ratecv(frames, 2, 1, rate, SAMPLE_RATE, None)
    return frames


class PromptPlayer:
    def __init__(self, room: rtc.Room, prompts_dir: Path) -> None:
        self._room = room
        self._prompts_dir = prompts_dir
        self._source = rtc.AudioSource(SAMPLE_RATE, CHANNELS, queue_size_ms=1000)
        self._track = rtc.LocalAudioTrack.create_audio_track("clinic-ivr", self._source)

    async def start(self) -> None:
        options = rtc.TrackPublishOptions()
        options.source = rtc.TrackSource.SOURCE_MICROPHONE
        await self._room.local_participant.publish_track(self._track, options)

    async def _wait_for_playout(self, stop: asyncio.Event | None,
                                barge_in: asyncio.Event | None) -> bool:
        """Wait for playout to finish; return True if interrupted by stop or barge_in."""
        events = [ev for ev in (stop, barge_in) if ev is not None]
        if not events:
            await self._source.wait_for_playout()
            return False
        if any(ev.is_set() for ev in events):
            return True
        playout = asyncio.create_task(self._source.wait_for_playout())
        waiters = [asyncio.create_task(ev.wait()) for ev in events]
        tasks = [playout, *waiters]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            return any(ev.is_set() for ev in events) or any(w in done for w in waiters)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _feed(self, data: bytes, stop: asyncio.Event | None,
                    barge_in: asyncio.Event | None = None) -> None:
        def interrupted() -> bool:
            return ((stop is not None and stop.is_set())
                    or (barge_in is not None and barge_in.is_set()))

        for offset in range(0, len(data), BYTES_PER_FRAME):
            if interrupted():
                self._source.clear_queue()
                return
            chunk = data[offset:offset + BYTES_PER_FRAME]
            samples = len(chunk) // 2
            if samples <= 0:
                continue
            await self._source.capture_frame(
                rtc.AudioFrame(chunk, SAMPLE_RATE, CHANNELS, samples)
            )
            if interrupted():
                self._source.clear_queue()
                return
        if await self._wait_for_playout(stop, barge_in):
            self._source.clear_queue()

    async def play(self, names: list[str], stop: asyncio.Event | None = None,
                   barge_in: asyncio.Event | None = None) -> None:
        for name in names:
            if ((stop is not None and stop.is_set())
                    or (barge_in is not None and barge_in.is_set())):
                return
            path = self._prompts_dir / f"{name}.wav"
            try:
                # resolve() and the WAV read hit the filesystem: keep them off
                # the event loop, which is also pacing audio for this call.
                data = await asyncio.to_thread(self._load_checked, path)
            except (OSError, ValueError) as exc:
                logger.warning("prompt %s unavailable: %s", path.name, exc)
                continue
            await self._feed(data, stop, barge_in=barge_in)

    def _load_checked(self, path: Path) -> bytes:
        if not path.resolve().is_relative_to(self._prompts_dir.resolve()):
            raise ValueError("prompt path escapes the prompts directory")
        return load_prompt(path)

    async def beep(self, stop: asyncio.Event | None = None) -> None:
        samples = int(SAMPLE_RATE * 0.3)
        tone = array("h", (int(12000 * math.sin(2 * math.pi * 1000 * i / SAMPLE_RATE))
                           for i in range(samples)))
        await self._feed(tone.tobytes(), stop)

    async def close(self) -> None:
        await self._source.aclose()

"""Record the caller while they leave a voicemail."""
from __future__ import annotations

import asyncio
import logging
import wave
from pathlib import Path

from livekit import rtc

logger = logging.getLogger("clinic-ivr.recording")


async def find_audio_track(participant: rtc.RemoteParticipant, timeout: float = 5.0) -> rtc.Track | None:
    """Subscribe to the caller's audio and return the track.

    The agent joins without subscribing (keys arrive as SIP DTMF events, not
    audio), so the caller's audio is only received and decoded while a
    voicemail is being recorded.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        for publication in participant.track_publications.values():
            if publication.kind != rtc.TrackKind.KIND_AUDIO:
                continue
            if publication.track is not None:
                return publication.track
            if not publication.subscribed:
                publication.set_subscribed(True)
        await asyncio.sleep(0.1)
    return None


def _write_wav(path: Path, pcm: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(pcm)


async def record_voicemail(track: rtc.Track, path: Path, max_seconds: int,
                           hangup: asyncio.Event) -> float:
    """Record until the caller hangs up or max_seconds, and return the duration.

    Audio is kept in memory (15 s is ~1.4 MB) and written once at the end in a
    thread: writing frame by frame rewrites the WAV header every 10 ms on the
    event loop, which stalled the call's audio.
    """
    stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1)
    duration = 0.0
    pcm = bytearray()

    async def pump() -> None:
        nonlocal duration
        async for event in stream:
            frame = event.frame
            pcm.extend(bytes(frame.data))
            duration += frame.samples_per_channel / frame.sample_rate
            if duration >= max_seconds:
                return

    pump_task = asyncio.create_task(pump())
    hang_task = asyncio.create_task(hangup.wait())
    try:
        await asyncio.wait({pump_task, hang_task}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (pump_task, hang_task):
            task.cancel()
        await asyncio.gather(pump_task, hang_task, return_exceptions=True)
        await stream.aclose()
    if duration < 0.5:
        return 0.0
    await asyncio.to_thread(_write_wav, path, bytes(pcm))
    return duration

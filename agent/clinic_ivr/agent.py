"""LiveKit IVR agent: answer SIP calls, play prompts, collect DTMF, transfer, voicemail."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from google.protobuf.duration_pb2 import Duration
from livekit import api, rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, cli

from .alerts import send_alerts
from .audio import PromptPlayer
from .booking import BookingClient, BookingError, day_prompt, time_prompt
from .calllog import write_call
from .config import Config, Location, last10, load_config, split_action
from .dtmf import DtmfInbox
from .hours import is_open
from .live import LiveStatus
from .recording import find_audio_track, record_voicemail, request_audio

logger = logging.getLogger("clinic-ivr")
# Each call runs in its own process. Starting a Python process when the call
# arrives costs seconds of CPU, and a burst of calls makes them starve each
# other (late greetings, missed keys), so keep one warm process per trunk
# channel. A menu IVR is light: ~55 MB per idle process.
server = AgentServer(
    num_idle_processes=int(os.environ.get("CLINIC_IVR_IDLE_PROCESSES", "10")),
    load_threshold=float(os.environ.get("CLINIC_IVR_LOAD_THRESHOLD", "0.9")),
)

MENU_TIMEOUT = 6.0
BOOKING_TIMEOUT = 8.0
BOOKING_OPTIONS = 3
LANGUAGE_TIMEOUT = 5.0


@dataclass
class CallState:
    call_id: str
    start: dt.datetime
    caller_raw: str
    dialled_raw: str
    clinic_id: str = ""
    clinic_name: str = ""
    did: str = ""
    language: str = ""
    keys: list[str] = field(default_factory=list)
    invalid_keys: int = 0
    no_input: int = 0
    outcome: str = "abandoned"
    transfer_to: str = ""
    recording_file: str = ""
    voicemail_seconds: float = 0.0
    booking_id: str = ""
    booking_slot: str = ""
    finalized: bool = False


class IvrSession:
    def __init__(self, ctx: JobContext, config: Config, participant: rtc.RemoteParticipant,
                 player: PromptPlayer, dtmf: DtmfInbox, hangup: asyncio.Event,
                 call: CallState, booking: BookingClient | None = None) -> None:
        self.ctx = ctx
        self.booking = booking
        self.config = config
        self.participant = participant
        self.player = player
        self.dtmf = dtmf
        self.hangup = hangup
        self.call = call
        self.tz = ZoneInfo(config.timezone)
        self.alert_task: asyncio.Task | None = None
        self.live = LiveStatus(call.call_id)
        self.live.update(caller=call.caller_raw, did=call.did)

    def step(self, step: str, **extra) -> None:
        """Where the caller is now, for the optional live status."""
        self.live.update(step=step, clinic=self.call.clinic_id, clinic_name=self.call.clinic_name,
                         language=self.call.language, keys=list(self.call.keys), **extra)

    async def play(self, names: list[str], *, barge_in: bool = False) -> None:
        await self.player.play(
            names,
            self.hangup,
            barge_in=self.dtmf.has_digit if barge_in else None,
        )

    async def choose_language(self, languages: list[str]) -> str | None:
        if not languages:
            return "en"
        if len(languages) == 1:
            self.call.language = languages[0]
            return languages[0]
        path = f"custom/common/lang-select-{'-'.join(languages)}"
        self.step("language")
        self.dtmf.clear()
        await self.play([path], barge_in=True)
        if self.hangup.is_set():
            return None
        key = await self.dtmf.get_one_then_clear(LANGUAGE_TIMEOUT)
        for index, lang in enumerate(languages, 1):
            if key == str(index):
                self.call.language = lang
                return lang
        self.call.language = languages[0]
        return languages[0]

    async def clinic_flow(self, clinic: Location, language: str | None = None) -> None:
        if self.hangup.is_set():
            return
        self.call.clinic_id = clinic.id
        self.call.clinic_name = clinic.name
        self.call.did = clinic.did
        if language is not None and language not in clinic.languages:
            language = clinic.languages[0]
        lang = language or await self.choose_language(clinic.languages)
        if lang is None:
            self.call.outcome = "language"
            return
        self.call.language = lang
        self.step("welcome")

        prompts = [f"custom/{clinic.id}/{lang}/welcome"]
        if self.config.recording.get("notice", True):
            prompts.append(f"custom/common/{lang}/recording-notice")
        await self.play(prompts)
        if self.hangup.is_set():
            self.call.outcome = "welcome"
            return

        if not is_open(clinic.hours, clinic.holidays, dt.datetime.now(self.tz)):
            self.call.outcome = "closed"
            self.step("closed")
            await self.play([f"custom/{clinic.id}/{lang}/closed"])
            if clinic.after_hours == "voicemail" and not self.hangup.is_set():
                await self.voicemail(clinic, intro=False)
            await self.end_call()
            return

        await self.menu_loop(clinic, lang, common=False)

    async def common_flow(self, common: Location) -> None:
        self.call.clinic_id = "common"
        self.call.clinic_name = common.name
        self.call.did = common.did
        lang = await self.choose_language(common.languages)
        if lang is None:
            self.call.outcome = "language"
            return
        await self.play([f"custom/common-line/{lang}/welcome"])
        if self.hangup.is_set():
            self.call.outcome = "welcome"
            return
        await self.menu_loop(common, lang, common=True)

    async def menu_loop(self, location: Location, language: str, *, common: bool) -> None:
        self.call.outcome = "menu"
        menu_prompt = (f"custom/common-line/{language}/menu" if common
                       else f"custom/{location.id}/{language}/menu")
        tries = 0
        while tries < location.menu_tries:
            tries += 1
            if self.hangup.is_set():
                return
            self.dtmf.clear()
            self.step("menu")
            await self.play([menu_prompt], barge_in=True)
            if self.hangup.is_set():
                self.call.outcome = "menu"
                return
            key = await self.dtmf.get_one_then_clear(MENU_TIMEOUT)
            if self.hangup.is_set():
                self.call.outcome = "menu"
                return
            if key is None:
                self.call.no_input += 1
                continue
            self.call.keys.append(key)
            action = location.menu.get(key)
            if action is None:
                self.call.invalid_keys += 1
                await self.play([f"custom/common/{language}/invalid"])
                continue
            if await self.dispatch(location, action, language, common=common) == "end":
                return
        await self.dispatch(location, location.default_action, language, common=common, is_default=True)

    async def dispatch(self, location: Location, action: str, language: str, *,
                       common: bool, is_default: bool = False) -> str:
        kind, arg = split_action(action)
        if kind == "info":
            if common:
                return "continue"
            self.call.outcome = "info"
            self.step("info", info=arg)
            await self.play([f"custom/{location.id}/{language}/{arg}"])
            if self.hangup.is_set():
                return "end"
            self.call.outcome = "menu"
            return "continue"
        if kind == "clinic":
            target = self.config.clinics.get(arg)
            if target is None:
                logger.warning("menu points at unknown clinic %r", arg)
                return "continue"
            await self.clinic_flow(target, language=language)
            return "end"
        if kind in ("staff", "queue"):
            if location.is_clinic:
                await self.transfer(location)
            else:
                await self.end_call()
            return "end"
        if kind == "book":
            if location.is_clinic:
                await self.book(location, language)
                return "end"
            return "continue"
        if kind == "voicemail":
            if location.is_clinic:
                await self.voicemail(location, intro=True)
                await self.end_call()
            return "end"
        logger.warning("unknown menu action %r", action)
        if is_default:
            await self.end_call()
        return "continue"

    def slot_prompts(self, start: str, lang: str) -> list[str]:
        today = dt.datetime.now(self.tz).date()
        return [day_prompt(start, today, lang), time_prompt(start, lang)]

    def offer_prompts(self, slots: list[str], lang: str) -> list[str]:
        names = [f"custom/common/{lang}/book/intro"]
        for key, start in enumerate(slots, 1):
            # English: "For today 10:30 AM, press 1." Hindi: "आज सुबह साढ़े 10 बजे के लिए 1 दबाएँ।"
            if lang != "hi":
                names.append(f"custom/common/{lang}/book/for")
            names += self.slot_prompts(start, lang)
            names.append(f"custom/common/{lang}/book/press-{key}")
        names.append(f"custom/common/{lang}/book/staff-0")
        return names

    async def book(self, clinic: Location, lang: str) -> None:
        """Offer the next free slots from the booking system and book the one the caller picks."""
        self.call.outcome = "booking"
        self.step("booking")
        caller = last10(self.call.caller_raw) or self.call.caller_raw
        if self.booking is None:
            logger.warning("menu has 'book' but CLINIC_IVR_BOOKING_URL is not set")
            await self.booking_fallback(clinic, lang, "unavailable")
            return
        retakes = 0
        tries = 0
        while tries < 2 and not self.hangup.is_set():
            try:
                slots = await self.booking.free_slots(clinic.id, BOOKING_OPTIONS,
                                                      call_id=self.call.call_id, phone=caller)
            except BookingError as exc:
                logger.warning("booking system: %s", exc)
                await self.booking_fallback(clinic, lang, "unavailable")
                return
            if not slots:
                await self.booking_fallback(clinic, lang, "none")
                return
            self.dtmf.clear()
            self.step("booking", slots=slots)
            await self.play(self.offer_prompts(slots, lang), barge_in=True)
            if self.hangup.is_set():
                return
            key = await self.dtmf.get_one_then_clear(BOOKING_TIMEOUT)
            if self.hangup.is_set():
                return
            if key is None:
                self.call.no_input += 1
                tries += 1
                continue
            self.call.keys.append(key)
            if key == "0":
                await self.transfer(clinic)
                return
            if not key.isdigit() or not 1 <= int(key) <= len(slots):
                self.call.invalid_keys += 1
                tries += 1
                await self.play([f"custom/common/{lang}/invalid"])
                continue
            start = slots[int(key) - 1]
            self.step("booking", slots=slots, choice=start)
            try:
                booking = await self.booking.book(clinic.id, start, phone=caller, call_id=self.call.call_id)
            except BookingError as exc:
                logger.warning("booking system: %s", exc)
                await self.booking_fallback(clinic, lang, "unavailable")
                return
            if booking is None:
                # someone else got it between the offer and the key press: offer fresh times
                retakes += 1
                if retakes > 2:
                    break
                await self.play([f"custom/common/{lang}/book/taken"])
                continue
            self.call.outcome = "booked"
            self.call.booking_id = booking.booking_id
            self.call.booking_slot = booking.start
            self.step("booked", slot=booking.start, booking_id=booking.booking_id)
            logger.info("booked %s at %s for %s (%s)", booking.start, clinic.id, caller, booking.booking_id)
            await self.play([f"custom/common/{lang}/book/confirmed", *self.slot_prompts(booking.start, lang),
                             f"custom/common/{lang}/book/confirmed-end"])
            await self.end_call()
            return
        if not self.hangup.is_set():
            await self.transfer(clinic)

    async def booking_fallback(self, clinic: Location, lang: str, reason: str) -> None:
        """No booking possible (no free slots / system down): say so and put the caller through to staff."""
        self.call.outcome = f"booking_{reason}"
        await self.play([f"custom/common/{lang}/book/{reason}"])
        if not self.hangup.is_set():
            await self.transfer(clinic)

    async def transfer(self, clinic: Location) -> None:
        self.call.outcome = "transfer"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + clinic.queue_timeout
        transfer_error = False
        sip_call_error = getattr(api, "SipCallError", ())
        for staff in clinic.staff:
            if self.hangup.is_set():
                return
            remaining = deadline - loop.time()
            if remaining < 3:
                break
            timeout = min(clinic.ring_seconds, remaining)
            self.call.transfer_to = staff.e164
            self.step("ringing", staff=staff.name, staff_number=staff.e164)
            try:
                target = self.config.transfer_uri_template.format(number=staff.e164)
            except (AttributeError, IndexError, KeyError, ValueError) as exc:
                logger.error("invalid transfer URI template %r: %s",
                             self.config.transfer_uri_template, exc)
                transfer_error = True
                break
            request = api.TransferSIPParticipantRequest(
                participant_identity=self.participant.identity,
                room_name=self.ctx.room.name,
                transfer_to=target,
                ringing_timeout=Duration(seconds=int(timeout)),
                play_dialtone=True,
                dialtone=api.SIPDialtone.SIP_DIALTONE_ETSI,
            )
            try:
                response = await self.ctx.api.sip.transfer_sip_participant(request)
            except sip_call_error as exc:
                if getattr(exc, "sip_transfer_reason", None) == "STR_CALL_ENDED" or self.hangup.is_set():
                    self.call.outcome = "transfer"
                    return
                logger.info("transfer to %s not answered (%s)", staff.e164, exc)
                continue
            except Exception as exc:  # noqa: BLE001 - a failed transfer is a call outcome
                if self.hangup.is_set():
                    self.call.outcome = "transfer"
                    return
                logger.warning("transfer to %s failed: %s", staff.e164, exc)
                transfer_error = True
                break
            if response.status == api.SIPTransferStatus.STS_TRANSFER_SUCCESSFUL:
                self.call.outcome = "transferred"
                self.step("connected", staff=staff.name, staff_number=staff.e164)
                return
            if response.reason == api.SIPTransferReason.STR_CALL_ENDED or self.hangup.is_set():
                self.call.outcome = "transfer"
                return
            logger.info("transfer to %s not answered (status=%s reason=%s)",
                        staff.e164, response.status, response.reason)

        if self.hangup.is_set():
            return
        lang = self.call.language or clinic.languages[0]
        self.call.outcome = "transfer_error" if transfer_error else "all_busy"
        await self.play([f"custom/common/{lang}/all-busy"])
        if not self.hangup.is_set() and self.config.recording.get("voicemail", True):
            await self.voicemail(clinic, intro=False)
        if not self.hangup.is_set():
            await self.end_call()

    async def voicemail(self, clinic: Location, *, intro: bool) -> None:
        lang = self.call.language or clinic.languages[0]
        recording_on = self.config.recording.get("voicemail", True)
        loop = asyncio.get_running_loop()
        requested = loop.time()
        if recording_on:
            request_audio(self.participant)  # subscribe now; it can take seconds under load
        if intro:
            await self.play([f"custom/common/{lang}/vm-intro"])
            if self.hangup.is_set():
                return
        if not recording_on:
            self.call.outcome = "voicemail_disabled"
            return
        self.step("voicemail")
        await self.player.beep(self.hangup)
        if self.hangup.is_set():
            return
        beeped = loop.time()
        track = await find_audio_track(self.participant)
        logger.info("voicemail: caller audio %s %.1f s after the request, %.1f s after the beep",
                    "ready" if track is not None else "NOT ready", loop.time() - requested, loop.time() - beeped)
        if track is None:
            logger.warning("caller audio track not found; cannot record voicemail")
            self.call.outcome = "voicemail_no_audio"
            return
        path = self.recording_path(clinic)
        try:
            duration = await record_voicemail(track, path, clinic.voicemail_max_seconds, self.hangup)
        except Exception as exc:  # noqa: BLE001 - a failed recording must still end the call
            logger.warning("voicemail recording failed: %s", exc)
            self.call.outcome = "voicemail_error"
            return
        if duration >= 0.5:
            self.call.outcome = "voicemail"
            self.call.recording_file = str(path)
            self.call.voicemail_seconds = round(duration, 1)
            if not self.hangup.is_set():
                await self.play([f"custom/common/{lang}/vm-thanks"])
        elif self.call.outcome not in ("closed", "transfer_error"):
            self.call.outcome = "missed"

    def recording_path(self, clinic: Location) -> Path:
        now = dt.datetime.now(self.tz)
        caller = last10(self.call.caller_raw) or "withheld"
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", self.call.call_id)[:40] or "call"
        return (self.config.recordings_dir / clinic.id / now.strftime("%Y") / now.strftime("%m")
                / now.strftime("%d") / f"{now.strftime('%H%M%S')}-{caller}-{safe_id}.wav")

    async def unknown_number(self) -> None:
        self.call.outcome = "unknown"
        self.step("unknown")
        lang = (self.config.default_languages or ["en"])[0]
        await self.play([f"custom/common/{lang}/unknown-number"])
        await self.end_call()

    def finalize(self) -> None:
        if self.call.finalized:
            return
        self.call.finalized = True
        self.live.end()
        end = dt.datetime.now(self.tz)
        final_location = self.config.clinics.get(self.call.clinic_id)
        if final_location is None and self.call.clinic_id == "common":
            final_location = self.config.common
        record = {
            "call_id": self.call.call_id,
            "clinic": self.call.clinic_id or "unknown",
            "clinic_name": self.call.clinic_name or "Unknown number",
            "did": last10(self.call.dialled_raw) or self.call.did or self.call.dialled_raw,
            "caller": self.call.caller_raw,
            "start": self.call.start.isoformat(timespec="seconds"),
            "end": end.isoformat(timespec="seconds"),
            "duration_s": int((end - self.call.start).total_seconds()),
            "language": self.call.language,
            "keys": self.call.keys,
            "invalid_keys": self.call.invalid_keys,
            "no_input": self.call.no_input,
            "outcome": self.call.outcome,
            "transfer_to": self.call.transfer_to,
            "recording_file": self.call.recording_file,
            "voicemail_seconds": self.call.voicemail_seconds,
            "booking_id": self.call.booking_id,
            "booking_slot": self.call.booking_slot,
        }
        write_call(self.config.log_dir, record)
        self.alert_task = asyncio.create_task(send_alerts(self.config, final_location, record))
        self.alert_task.add_done_callback(self._alert_done)

    @staticmethod
    def _alert_done(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        if exc := task.exception():
            logger.warning("alert delivery failed: %s", exc)

    async def flush_alerts(self, timeout: float = 35.0) -> None:
        task = self.alert_task
        self.alert_task = None
        if task is None:
            return
        if task.done():
            if not task.cancelled():
                task.exception()
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout)
        except (asyncio.TimeoutError, TimeoutError):
            logger.warning("alert delivery still running after %.0fs; leaving it in the background", timeout)
        except Exception as exc:  # noqa: BLE001 - never fail a call over alerts
            logger.warning("alert delivery failed: %s", exc)

    async def end_call(self) -> None:
        self.finalize()
        if self.hangup.is_set():
            await self.flush_alerts()
            return
        try:
            await self.ctx.api.room.delete_room(api.DeleteRoomRequest(room=self.ctx.room.name))
        except Exception as exc:  # noqa: BLE001 - the caller may have hung up already
            logger.debug("delete_room: %s", exc)
        await self.flush_alerts()


def _call_id(participant: rtc.RemoteParticipant, room_name: str) -> str:
    attrs = participant.attributes or {}
    raw = attrs.get("sip.callID") or attrs.get("sip.callIDFull") or room_name.rsplit("-", 1)[-1]
    return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:64] or "call"


@server.rtc_session(agent_name="clinic-ivr")
async def clinic_ivr(ctx: JobContext) -> None:
    config = load_config()
    # Keys come as SIP DTMF events; caller audio is subscribed only for voicemail.
    await ctx.connect(auto_subscribe=AutoSubscribe.SUBSCRIBE_NONE)
    participant = await ctx.wait_for_participant(
        kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP
    )
    attrs = participant.attributes or {}
    dialled_raw = attrs.get("sip.trunkPhoneNumber") or ""
    caller_raw = attrs.get("sip.phoneNumber") or ""
    call = CallState(
        call_id=_call_id(participant, ctx.room.name),
        start=dt.datetime.now(ZoneInfo(config.timezone)),
        caller_raw=str(caller_raw),
        dialled_raw=str(dialled_raw),
        did=last10(str(dialled_raw)),
    )
    hangup = asyncio.Event()
    dtmf = DtmfInbox()

    @ctx.room.on("participant_disconnected")
    def _on_disconnected(remote: rtc.RemoteParticipant) -> None:
        if remote.identity == participant.identity:
            hangup.set()

    @ctx.room.on("sip_dtmf_received")
    def _on_dtmf(event: rtc.SipDTMF) -> None:
        sender = getattr(event, "participant", None)
        if sender is None or sender.identity == participant.identity:
            dtmf.push(event.digit)

    async def _on_shutdown(_reason: str) -> None:
        hangup.set()

    ctx.add_shutdown_callback(_on_shutdown)

    player = PromptPlayer(ctx.room, config.prompts_dir)
    session = IvrSession(ctx, config, participant, player, dtmf, hangup, call, BookingClient.from_env())
    try:
        await player.start()
        did = last10(call.dialled_raw)
        location = config.location_for_did(did)
        if location is None and config.common is not None:
            logger.warning("unknown dialled number %r; using the common line", call.dialled_raw)
            location = config.common
        if location is None:
            await session.unknown_number()
        elif location.is_clinic:
            await session.clinic_flow(location)
        else:
            await session.common_flow(location)
    finally:
        session.finalize()
        await session.flush_alerts()
        await player.close()


if __name__ == "__main__":
    cli.run_app(server)

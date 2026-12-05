"""Tests for the IVR agent: config, hours, DTMF, audio barge-in, call flows, alerts, retention."""
import asyncio
import copy
import datetime as dt
import hashlib
import hmac
import http.server
import json
import os
import smtplib
import sys
import threading
import types
import wave
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "generator"))
sys.path.insert(0, str(ROOT / "agent"))


def _ensure_livekit_stubs() -> None:
    """Install minimal livekit/protobuf stubs on laptops without livekit packages."""
    if "google.protobuf.duration_pb2" not in sys.modules:
        try:
            import google.protobuf.duration_pb2  # noqa: F401
        except ImportError:
            google = sys.modules.setdefault("google", types.ModuleType("google"))
            protobuf = sys.modules.setdefault("google.protobuf", types.ModuleType("google.protobuf"))
            duration_pb2 = types.ModuleType("google.protobuf.duration_pb2")

            class Duration:
                def __init__(self, seconds: int = 0) -> None:
                    self.seconds = seconds

            duration_pb2.Duration = Duration
            google.protobuf = protobuf  # type: ignore[attr-defined]
            protobuf.duration_pb2 = duration_pb2  # type: ignore[attr-defined]
            sys.modules["google.protobuf.duration_pb2"] = duration_pb2

    if "livekit" in sys.modules:
        return
    try:
        import livekit.agents  # noqa: F401
        import livekit.api  # noqa: F401
        import livekit.rtc  # noqa: F401
        return
    except ImportError:
        pass

    livekit = types.ModuleType("livekit")
    api = types.ModuleType("livekit.api")
    rtc = types.ModuleType("livekit.rtc")
    agents = types.ModuleType("livekit.agents")

    class SipCallError(Exception):
        def __init__(self, code: str = "sip_error", message: str = "SIP error",
                     status: int = 400, metadata: dict | None = None) -> None:
            super().__init__(message)
            self.code = code
            self.message = message
            self.status = status
            self.metadata = metadata or {}

        @property
        def sip_transfer_reason(self) -> str | None:
            return self.metadata.get("sip_transfer_reason")

        @property
        def sip_status_code(self) -> int | None:
            raw = self.metadata.get("sip_status_code")
            return int(raw) if raw is not None else None

    class SIPTransferStatus:
        STS_TRANSFER_ONGOING = 0
        STS_TRANSFER_FAILED = 1
        STS_TRANSFER_SUCCESSFUL = 2

    class SIPTransferReason:
        STR_UNSPECIFIED = 0
        STR_COMPLETED = 1
        STR_CALL_ENDED = 2
        STR_REJECTED = 3
        STR_RINGING_TIMEOUT = 4

    class SIPDialtone:
        SIP_DIALTONE_ETSI = 1

    class TransferSIPParticipantRequest:
        def __init__(self, **kwargs) -> None:
            for k, v in kwargs.items():
                setattr(self, k, v)

    class DeleteRoomRequest:
        def __init__(self, room: str = "") -> None:
            self.room = room

    api.SipCallError = SipCallError  # type: ignore[attr-defined]
    api.SIPTransferStatus = SIPTransferStatus  # type: ignore[attr-defined]
    api.SIPTransferReason = SIPTransferReason  # type: ignore[attr-defined]
    api.SIPDialtone = SIPDialtone  # type: ignore[attr-defined]
    api.TransferSIPParticipantRequest = TransferSIPParticipantRequest  # type: ignore[attr-defined]
    api.DeleteRoomRequest = DeleteRoomRequest  # type: ignore[attr-defined]

    class AudioFrame:
        def __init__(self, data: bytes, sample_rate: int, num_channels: int, samples_per_channel: int) -> None:
            self.data = data
            self.sample_rate = sample_rate
            self.num_channels = num_channels
            self.samples_per_channel = samples_per_channel

    class AudioSource:
        def __init__(self, sample_rate: int, num_channels: int, queue_size_ms: int = 1000) -> None:
            self.sample_rate = sample_rate
            self.num_channels = num_channels
            self.queue_size_ms = queue_size_ms
            self.frames: list[AudioFrame] = []
            self.cleared = 0

        def clear_queue(self) -> None:
            self.cleared += 1

        async def capture_frame(self, frame: AudioFrame) -> None:
            self.frames.append(frame)

        async def wait_for_playout(self) -> None:
            return None

        async def aclose(self) -> None:
            return None

    class LocalAudioTrack:
        @staticmethod
        def create_audio_track(name: str, source: AudioSource):
            return types.SimpleNamespace(name=name, source=source)

    class TrackPublishOptions:
        source = None

    class TrackSource:
        SOURCE_MICROPHONE = 1

    class TrackKind:
        KIND_AUDIO = 1

    class ParticipantKind:
        PARTICIPANT_KIND_SIP = 3

    class RemoteParticipant:
        pass

    class Room:
        pass

    class Track:
        pass

    class SipDTMF:
        pass

    class AudioStream:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

    rtc.AudioFrame = AudioFrame  # type: ignore[attr-defined]
    rtc.AudioSource = AudioSource  # type: ignore[attr-defined]
    rtc.LocalAudioTrack = LocalAudioTrack  # type: ignore[attr-defined]
    rtc.TrackPublishOptions = TrackPublishOptions  # type: ignore[attr-defined]
    rtc.TrackSource = TrackSource  # type: ignore[attr-defined]
    rtc.TrackKind = TrackKind  # type: ignore[attr-defined]
    rtc.ParticipantKind = ParticipantKind  # type: ignore[attr-defined]
    rtc.RemoteParticipant = RemoteParticipant  # type: ignore[attr-defined]
    rtc.Room = Room  # type: ignore[attr-defined]
    rtc.Track = Track  # type: ignore[attr-defined]
    rtc.SipDTMF = SipDTMF  # type: ignore[attr-defined]
    rtc.AudioStream = AudioStream  # type: ignore[attr-defined]

    class AgentServer:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def rtc_session(self, **_kwargs):
            return lambda fn: fn

    class AutoSubscribe:
        AUDIO_ONLY = 1
        SUBSCRIBE_NONE = 3

    class JobContext:
        pass

    agents.AgentServer = AgentServer  # type: ignore[attr-defined]
    agents.AutoSubscribe = AutoSubscribe  # type: ignore[attr-defined]
    agents.JobContext = JobContext  # type: ignore[attr-defined]
    agents.cli = types.SimpleNamespace(run_app=lambda _server: None)  # type: ignore[attr-defined]

    livekit.api = api  # type: ignore[attr-defined]
    livekit.rtc = rtc  # type: ignore[attr-defined]
    livekit.agents = agents  # type: ignore[attr-defined]
    sys.modules["livekit"] = livekit
    sys.modules["livekit.api"] = api
    sys.modules["livekit.rtc"] = rtc
    sys.modules["livekit.agents"] = agents


_ensure_livekit_stubs()

import render  # noqa: E402
from livekit import api  # noqa: E402
import clinic_ivr.agent as agent_mod  # noqa: E402
from clinic_ivr.agent import CallState, IvrSession  # noqa: E402
from clinic_ivr.alerts import send_alerts  # noqa: E402
from clinic_ivr.audio import PromptPlayer  # noqa: E402
from clinic_ivr.calllog import describe, write_call  # noqa: E402
from clinic_ivr.config import HoursRule, last10, load_config, split_action  # noqa: E402
from clinic_ivr.dtmf import DtmfInbox  # noqa: E402
from clinic_ivr.hours import is_open  # noqa: E402
import clinic_ivr.recording as recording_mod  # noqa: E402
from clinic_ivr.retention import run_once as retention_run_once  # noqa: E402

EXAMPLE = yaml.safe_load((ROOT / "config" / "clinics.example.yaml").read_text(encoding="utf-8"))


def rendered_config(tmp_path):
    model = render.build_model(copy.deepcopy(EXAMPLE), {}, "test.yaml")
    render.render(model, tmp_path)
    return load_config(tmp_path / "clinic-ivr" / "clinics.json")


def _write_wav(path: Path, seconds: float = 0.2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(48000 * seconds)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(b"\x01\x00" * frames)


def test_last10():
    assert last10("+91 98765 43210") == "9876543210"
    assert last10("123") == ""
    assert last10("") == ""


def test_split_action():
    assert split_action("staff") == ("staff", "")
    assert split_action("info:timings") == ("info", "timings")
    assert split_action("clinic:nowhere") == ("clinic", "nowhere")


def test_load_generated_config(tmp_path):
    config = rendered_config(tmp_path)
    assert config.timezone == "Asia/Kolkata"
    assert config.default_languages == ["hi", "en"]
    assert config.clinics["sector14"].staff_e164 == ["+919876543210", "+919876543211"]
    assert config.clinics["sector14"].menu["1"] == "staff"
    assert config.location_for_did("1204567895") is config.common
    assert config.common is not None and not config.common.is_clinic
    assert config.common.default_action == "clinic:sector14"
    assert config.clinics["vaishali"].alert_emails == ["admin@example.com"]


def test_transfer_uri_template_default_and_env(tmp_path, monkeypatch):
    monkeypatch.delenv("SIP_TRANSFER_URI_TEMPLATE", raising=False)
    assert rendered_config(tmp_path).transfer_uri_template == "tel:{number}"
    monkeypatch.setenv("SIP_TRANSFER_URI_TEMPLATE", "sip:{number}@172.23.76.205:5062")
    assert rendered_config(tmp_path).transfer_uri_template == "sip:{number}@172.23.76.205:5062"


def test_empty_alert_on_disables_alerts(tmp_path):
    data = copy.deepcopy(EXAMPLE)
    data["clinics"][0]["alerts"]["on"] = []
    model = render.build_model(data, {}, "test.yaml")
    render.render(model, tmp_path)
    config = load_config(tmp_path / "clinic-ivr" / "clinics.json")
    assert config.clinics["sector14"].alert_on == set()


def test_hours_boundaries_and_holiday():
    rule = HoursRule(days=(0, 1, 2, 3, 4, 5), start=540, end=1200)
    monday = dt.datetime(2026, 12, 7, 9, 0)
    assert is_open([rule], frozenset(), monday)
    assert is_open([rule], frozenset(), monday.replace(hour=19, minute=59))
    assert not is_open([rule], frozenset(), monday.replace(hour=20))
    assert not is_open([rule], frozenset(), monday.replace(hour=8, minute=59))
    assert not is_open([rule], frozenset({"2026-12-07"}), monday)
    assert not is_open([rule], frozenset(), monday.replace(day=6))


def test_dtmf_inbox_reads_one_and_clears():
    async def scenario():
        inbox = DtmfInbox()
        assert not inbox.has_digit.is_set()
        inbox.push("1")
        assert inbox.has_digit.is_set()
        inbox.push("2")
        assert await inbox.get(0.01) == "1"
        assert inbox.has_digit.is_set()
        assert await inbox.get_one_then_clear(0.01) == "2"
        assert not inbox.has_digit.is_set()
        assert await inbox.get(0.01) is None
        inbox.push("9")
        assert inbox.has_digit.is_set()
        inbox.clear()
        assert not inbox.has_digit.is_set()
        assert await inbox.get(0.01) is None
    asyncio.run(scenario())


def test_call_log_writes_month_file(tmp_path):
    record = {
        "call_id": "abc123",
        "clinic": "sector14",
        "clinic_name": "Sector 14 Clinic",
        "caller": "+919876543210",
        "start": "2026-12-03T10:00:00+05:30",
        "end": "2026-12-03T10:01:00+05:30",
        "duration_s": 60,
        "outcome": "voicemail",
        "recording_file": "/data/recordings/x.wav",
    }
    write_call(tmp_path, record)
    line = (tmp_path / "calls-2026-12.jsonl").read_text(encoding="utf-8").strip()
    assert json.loads(line)["call_id"] == "abc123"
    subject, body = describe(record)
    assert "Voicemail from" in subject
    assert "left a voicemail" in body


def test_call_log_survives_concurrent_writer_processes(tmp_path):
    """Every call runs in its own agent process; simultaneous hang-ups must not tear or lose lines."""
    import subprocess

    import pytest
    pytest.importorskip("fcntl")  # the cross-process lock is POSIX-only; the server is Linux
    child = (
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\n"
        "from clinic_ivr.calllog import write_call\n"
        "for i in range(int(sys.argv[4])):\n"
        "    write_call(Path(sys.argv[2]), {'start': '2026-12-03T10:00:00+05:30',"
        " 'call_id': f'{sys.argv[3]}-{i}', 'pad': 'x' * (300 + i % 200)})\n"
    )
    writers, per_writer = 8, 100
    procs = [subprocess.Popen([sys.executable, "-c", child, str(ROOT / "agent"), str(tmp_path), f"w{w}", str(per_writer)])
             for w in range(writers)]
    assert all(p.wait(timeout=60) == 0 for p in procs)
    lines = (tmp_path / "calls-2026-12.jsonl").read_text(encoding="utf-8").splitlines()
    ids = {json.loads(line)["call_id"] for line in lines}  # a torn line fails to parse here
    assert len(lines) == len(ids) == writers * per_writer


def test_missed_call_description():
    subject, body = describe({
        "call_id": "x", "clinic_name": "Noida 62 Clinic", "caller": "",
        "start": "2026-12-03T10:00:00", "outcome": "all_busy", "duration_s": 95,
    })
    assert subject.startswith("Missed call from withheld number")
    assert "nobody answered" in body
    assert "withheld their number" in body


# --------------------------------------------------------------------------- audio + session tests

class FakeAudioSource:
    def __init__(self, barge_on_frame: tuple[int, asyncio.Event] | None = None) -> None:
        self.frames = 0
        self.cleared = 0
        self._barge_on_frame = barge_on_frame

    def clear_queue(self) -> None:
        self.cleared += 1

    async def capture_frame(self, _frame) -> None:
        self.frames += 1
        if self._barge_on_frame is not None and self.frames == self._barge_on_frame[0]:
            self._barge_on_frame[1].set()

    async def wait_for_playout(self) -> None:
        await asyncio.sleep(0.05)

    async def aclose(self) -> None:
        return None


def test_prompt_player_barge_in_stops_playback_and_clears_queue(tmp_path):
    _write_wav(tmp_path / "custom" / "test.wav", seconds=0.5)

    async def scenario():
        room = types.SimpleNamespace(local_participant=types.SimpleNamespace())
        player = PromptPlayer(room, tmp_path)
        barge = asyncio.Event()
        fake_source = FakeAudioSource(barge_on_frame=(3, barge))
        player._source = fake_source

        await player.play(["custom/test"], barge_in=barge)
        assert fake_source.frames == 3  # 0.5s == 25 frames; stopped immediately on frame 3
        assert fake_source.cleared >= 1

    asyncio.run(scenario())


@dataclass
class FakePlayer:
    played: list[tuple[list[str], bool]] = field(default_factory=list)
    beeps: int = 0
    on_play: object = None

    async def play(self, names: list[str], _stop: asyncio.Event,
                   barge_in: asyncio.Event | None = None) -> None:
        self.played.append((list(names), barge_in is not None))
        if self.on_play is not None:
            self.on_play(names, barge_in)

    async def beep(self, _stop: asyncio.Event) -> None:
        self.beeps += 1


class FakeSipApi:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.targets: list[str] = []

    async def transfer_sip_participant(self, request):
        self.targets.append(request.transfer_to)
        return self._handler(request)


class FakeRoomApi:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def delete_room(self, request) -> None:
        self.deleted.append(request.room)


def _make_session(tmp_path, mutate=None, transfer_handler=None, *,
                  did: str = "1204567890", caller: str = "+919999900000"):
    data = copy.deepcopy(EXAMPLE)
    data["site"]["alerts"]["smtp_host"] = ""
    if mutate:
        mutate(data)
    model = render.build_model(data, {}, "test.yaml")
    render.render(model, tmp_path / "build")
    config = load_config(tmp_path / "build" / "clinic-ivr" / "clinics.json")
    config.log_dir = tmp_path / "logs"
    config.recordings_dir = tmp_path / "recordings"

    sip_api = FakeSipApi(transfer_handler or (lambda _req: types.SimpleNamespace(
        status=api.SIPTransferStatus.STS_TRANSFER_SUCCESSFUL,
        reason=api.SIPTransferReason.STR_COMPLETED,
    )))
    room_api = FakeRoomApi()
    ctx = types.SimpleNamespace(
        room=types.SimpleNamespace(name="clinic-call-test"),
        api=types.SimpleNamespace(sip=sip_api, room=room_api),
    )
    participant = types.SimpleNamespace(identity="sip_caller")
    player = FakePlayer()
    dtmf = DtmfInbox()
    hangup = asyncio.Event()
    call = CallState(
        call_id="SCL_test1",
        start=dt.datetime.now(agent_mod.ZoneInfo(config.timezone)),
        caller_raw=caller,
        dialled_raw=did,
        did=did,
    )
    session = IvrSession(ctx, config, participant, player, dtmf, hangup, call)
    return session, config, player, dtmf, hangup, sip_api, room_api


def test_session_clinic_info_then_barge_in_to_staff_transfer(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    session, config, player, dtmf, _, sip_api, room_api = _make_session(tmp_path)
    clinic = config.clinics["sector14"]

    def feed_digits(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")  # English
        elif names == ["custom/sector14/en/menu"]:
            # First menu visit -> info:timings; second -> staff
            if sum(1 for n, _ in player.played if n == ["custom/sector14/en/menu"]) == 1:
                dtmf.push("2")
            else:
                dtmf.push("1")

    player.on_play = feed_digits

    async def scenario():
        await session.clinic_flow(clinic)
        await session.end_call()

    asyncio.run(scenario())

    assert session.call.language == "en"
    assert session.call.keys == ["2", "1"]
    assert session.call.outcome == "transferred"
    assert sip_api.targets == ["tel:+919876543210"]
    assert room_api.deleted == ["clinic-call-test"]
    assert (["custom/common/lang-select-hi-en"], True) in player.played
    assert (["custom/sector14/en/timings"], False) in player.played
    assert (["custom/sector14/en/menu"], True) in player.played


def test_session_logs_wrong_key_and_no_input_then_default_action(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    monkeypatch.setattr(agent_mod, "MENU_TIMEOUT", 0.05)
    session, config, player, dtmf, _, sip_api, _ = _make_session(tmp_path)
    clinic = config.clinics["sector14"]
    menu = ["custom/sector14/en/menu"]

    def feed_digits(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == menu and sum(1 for n, _ in player.played if n == menu) == 1:
            dtmf.push("7")  # not in the menu; second visit gets no key at all

    player.on_play = feed_digits

    async def scenario():
        await session.clinic_flow(clinic)
        await session.end_call()

    asyncio.run(scenario())

    assert session.call.keys == ["7"]
    assert session.call.invalid_keys == 1
    assert session.call.no_input == 1
    assert (["custom/common/en/invalid"], False) in player.played
    assert session.call.outcome == "transferred"  # default_action: staff
    assert sip_api.targets == ["tel:+919876543210"]


def test_session_staff_failover_on_sip_call_error_then_second_staff_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    attempts = []

    def handler(req):
        attempts.append(req.transfer_to)
        if len(attempts) == 1:
            raise api.SipCallError("failed", "timeout", metadata={"sip_transfer_reason": "STR_RINGING_TIMEOUT"})
        return types.SimpleNamespace(
            status=api.SIPTransferStatus.STS_TRANSFER_SUCCESSFUL,
            reason=api.SIPTransferReason.STR_COMPLETED,
        )

    session, config, player, dtmf, _, _, _ = _make_session(tmp_path, transfer_handler=handler)
    clinic = config.clinics["sector14"]

    def feed(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("1")
        elif names == ["custom/sector14/hi/menu"]:
            dtmf.push("1")

    player.on_play = feed
    asyncio.run(session.clinic_flow(clinic))

    assert attempts == ["tel:+919876543210", "tel:+919876543211"]
    assert session.call.outcome == "transferred"
    assert session.call.transfer_to == "+919876543211"


def _fake_audio_stream(frames: list[bytes]):
    """Stand-in for rtc.AudioStream that yields the given 48 kHz mono 16-bit frames."""
    class _Stream:
        def __init__(self, *_a, **_k):
            self._frames = list(frames)

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._frames:
                await asyncio.sleep(3600)  # caller still on the line: wait for hang-up or cancel
            data = self._frames.pop(0)
            return types.SimpleNamespace(frame=types.SimpleNamespace(
                data=data, samples_per_channel=len(data) // 2, sample_rate=48000))

        async def aclose(self):
            pass
    return _Stream


def test_record_voicemail_keeps_speech_and_drops_silence(tmp_path, monkeypatch):
    from array import array

    import pytest

    quiet = array("h", [0, 3, -3] * 160).tobytes()       # 10 ms at the lab's silent level
    speech = array("h", [0, 9000, -9000] * 160).tobytes()

    async def record(frames, name):
        monkeypatch.setattr(recording_mod.rtc, "AudioStream", _fake_audio_stream(frames), raising=False)
        hangup = asyncio.Event()
        asyncio.get_running_loop().call_later(0.2, hangup.set)
        return await recording_mod.record_voicemail(object(), tmp_path / name, 15, hangup)

    assert asyncio.run(record([quiet] * 200, "silent.wav")) == 0.0
    assert not (tmp_path / "silent.wav").exists()

    secs = asyncio.run(record([quiet] * 100 + [speech] * 100, "spoken.wav"))
    assert secs == pytest.approx(2.0)
    with wave.open(str(tmp_path / "spoken.wav")) as wav:
        assert wav.getnframes() == 96000


def test_voicemail_subscribes_to_caller_audio_before_the_prompt(tmp_path, monkeypatch):
    """The first subscription can take seconds under load: start it before vm-intro plays,
    not after the beep, or the caller's message is lost (voicemail_no_audio)."""
    order = []

    class _Pub:
        kind = agent_mod.rtc.TrackKind.KIND_AUDIO
        subscribed = False

        def set_subscribed(self, on):
            order.append("subscribe")
            self.subscribed = on

    async def fake_find_track(_p):
        return object()

    async def fake_record(_track, path: Path, _max_s: int, _hangup: asyncio.Event) -> float:
        _write_wav(path, seconds=2.0)
        return 2.0

    monkeypatch.setattr(agent_mod, "find_audio_track", fake_find_track)
    monkeypatch.setattr(agent_mod, "record_voicemail", fake_record)
    session, config, player, _dtmf, _, _sip, _ = _make_session(tmp_path)
    session.participant.track_publications = {"TR_audio": _Pub()}
    player.on_play = lambda names, _barge: order.extend(names)

    asyncio.run(session.voicemail(config.clinics["sector14"], intro=True))

    assert order[:2] == ["subscribe", "custom/common/hi/vm-intro"]
    assert session.call.outcome == "voicemail"


def test_session_all_busy_falls_back_to_voicemail(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)

    def handler(_req):
        raise api.SipCallError("failed", "busy", metadata={"sip_transfer_reason": "STR_REJECTED", "sip_status_code": "486"})

    async def fake_find_track(_p):
        return object()

    async def fake_record(_track, path: Path, _max_s: int, _hangup: asyncio.Event) -> float:
        _write_wav(path, seconds=2.0)
        return 2.0

    monkeypatch.setattr(agent_mod, "find_audio_track", fake_find_track)
    monkeypatch.setattr(agent_mod, "record_voicemail", fake_record)

    session, config, player, dtmf, _, sip_api, _ = _make_session(tmp_path, transfer_handler=handler)
    clinic = config.clinics["sector14"]

    def feed(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == ["custom/sector14/en/menu"]:
            dtmf.push("1")

    player.on_play = feed
    asyncio.run(session.clinic_flow(clinic))

    assert sip_api.targets == ["tel:+919876543210", "tel:+919876543211"]
    assert session.call.outcome == "voicemail"
    assert session.call.voicemail_seconds == 2.0
    assert Path(session.call.recording_file).is_file()
    assert player.beeps == 1
    assert (["custom/common/en/all-busy"], False) in player.played
    assert (["custom/common/en/vm-thanks"], False) in player.played


def test_session_non_sip_transfer_error_preserved_when_voicemail_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)

    def mutate(data):
        data["site"]["recording"]["voicemail"] = False

    def handler(_req):
        raise RuntimeError("LiveKit RPC down")

    session, config, player, dtmf, _, _, _ = _make_session(tmp_path, mutate=mutate, transfer_handler=handler)
    clinic = config.clinics["sector14"]

    def feed(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")
        elif names == ["custom/sector14/en/menu"]:
            dtmf.push("1")

    player.on_play = feed
    asyncio.run(session.clinic_flow(clinic))
    assert session.call.outcome == "transfer_error"


def test_session_closed_message_and_after_hours_voicemail(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: False)

    # Case 1: after_hours == "message"
    session1, config1, player1, dtmf1, _, _, _ = _make_session(
        tmp_path / "msg",
        mutate=lambda d: d["defaults"].update(after_hours="message"),
    )
    player1.on_play = lambda names, _b: dtmf1.push("2") if "lang-select" in names[0] else None
    asyncio.run(session1.clinic_flow(config1.clinics["sector14"]))
    assert session1.call.outcome == "closed"
    assert player1.beeps == 0
    assert (["custom/sector14/en/closed"], False) in player1.played

    # Case 2: after_hours == "voicemail"
    async def fake_find_track(_p):
        return object()

    async def fake_record(_track, path: Path, _max_s: int, _hangup: asyncio.Event) -> float:
        _write_wav(path, seconds=3.5)
        return 3.5

    monkeypatch.setattr(agent_mod, "find_audio_track", fake_find_track)
    monkeypatch.setattr(agent_mod, "record_voicemail", fake_record)

    session2, config2, player2, dtmf2, _, _, _ = _make_session(tmp_path / "vm")
    player2.on_play = lambda names, _b: dtmf2.push("1") if "lang-select" in names[0] else None
    asyncio.run(session2.clinic_flow(config2.clinics["sector14"]))
    assert session2.call.outcome == "voicemail"
    assert session2.call.voicemail_seconds == 3.5
    assert player2.beeps == 1


def test_session_common_line_routes_to_clinic_keeping_language(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "is_open", lambda *_a: True)
    session, config, player, dtmf, _, sip_api, _ = _make_session(tmp_path, did="1204567895")

    def feed(names, _barge):
        if names == ["custom/common/lang-select-hi-en"]:
            dtmf.push("2")  # English chosen once on common line
        elif names == ["custom/common-line/en/menu"]:
            dtmf.push("2")  # indirapuram
        elif names == ["custom/indirapuram/en/menu"]:
            dtmf.push("1")  # staff

    player.on_play = feed
    asyncio.run(session.common_flow(config.common))

    assert session.call.clinic_id == "indirapuram"
    assert session.call.language == "en"
    assert session.call.outcome == "transferred"
    assert sip_api.targets == ["tel:+919876543212"]
    # Language prompt was played only once (on common_line), not repeated in indirapuram
    assert sum(1 for names, _ in player.played if "lang-select" in names[0]) == 1


def test_session_unknown_number(tmp_path):
    session, _, player, _, _, _, room_api = _make_session(tmp_path, did="9999999999")
    asyncio.run(session.unknown_number())
    assert session.call.outcome == "unknown"
    assert (["custom/common/hi/unknown-number"], False) in player.played
    assert room_api.deleted == ["clinic-call-test"]


def test_alerts_webhook_signature_and_email_attachment(tmp_path, monkeypatch):
    received = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            received.append(({k.lower(): v for k, v in self.headers.items()}, body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            return None

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    sent_emails = []

    class FakeSMTP:
        def __init__(self, host, smtp_port, timeout=20) -> None:
            self.host = host
            self.port = smtp_port

        def ehlo(self):
            return None

        def has_extn(self, _name):
            return False

        def login(self, user, password):
            self.auth = (user, password)

        def send_message(self, msg):
            sent_emails.append(msg)

        def quit(self):
            return None

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("WEBHOOK_SECRET", "super-secret")
    monkeypatch.setenv("SMTP_PASSWORD", "mail-pass")

    wav_path = tmp_path / "vm.wav"
    _write_wav(wav_path, seconds=0.2)

    try:
        model = render.build_model(copy.deepcopy(EXAMPLE), {}, "test.yaml")
        model["site"]["alerts"]["webhook_url"] = f"http://127.0.0.1:{port}/hook"
        render.render(model, tmp_path / "build")
        config = load_config(tmp_path / "build" / "clinic-ivr" / "clinics.json")
        config.log_dir = tmp_path / "logs"

        record = {
            "call_id": "SCL_vm1",
            "clinic": "sector14",
            "clinic_name": "Sector 14 Clinic",
            "caller": "+919876543210",
            "start": "2026-12-03T10:00:00+05:30",
            "duration_s": 25,
            "outcome": "voicemail",
            "recording_file": str(wav_path),
        }
        asyncio.run(send_alerts(config, config.clinics["sector14"], record))
    finally:
        srv.shutdown()
        srv.server_close()

    assert len(received) == 1
    headers, raw_body = received[0]
    expected_sig = "sha256=" + hmac.new(b"super-secret", raw_body, hashlib.sha256).hexdigest()
    assert headers.get("x-ivr-signature") == expected_sig
    assert json.loads(raw_body)["event"] == "voicemail"

    assert len(sent_emails) == 1
    msg = sent_emails[0]
    assert "Voicemail from +919876543210" in msg["Subject"]
    attachments = list(msg.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "vm.wav"

    alerts_log = (tmp_path / "logs" / "alerts.log").read_text(encoding="utf-8")
    assert "email sent SCL_vm1" in alerts_log
    assert "webhook sent SCL_vm1" in alerts_log


def test_retention_prunes_old_files_and_empty_dirs(tmp_path, monkeypatch):
    data = copy.deepcopy(EXAMPLE)
    rec_dir = tmp_path / "recordings"
    log_dir = tmp_path / "logs"
    data["site"]["retention"] = {"recordings_days": 10, "call_log_days": 30}
    model = render.build_model(data, {}, "test.yaml")
    render.render(model, tmp_path / "build")
    clinics_json = tmp_path / "build" / "clinic-ivr" / "clinics.json"
    raw_json = json.loads(clinics_json.read_text(encoding="utf-8"))
    raw_json["recordings_dir"] = str(rec_dir)
    raw_json["log_dir"] = str(log_dir)
    clinics_json.write_text(json.dumps(raw_json), encoding="utf-8")
    monkeypatch.setenv("CLINIC_IVR_CONFIG", str(clinics_json))

    old_wav = rec_dir / "sector14" / "2025" / "01" / "01" / "old.wav"
    new_wav = rec_dir / "sector14" / "2026" / "12" / "03" / "new.wav"
    _write_wav(old_wav, 0.1)
    _write_wav(new_wav, 0.1)
    old_log = log_dir / "calls-2025-01.jsonl"
    new_log = log_dir / "calls-2026-12.jsonl"
    log_dir.mkdir(parents=True, exist_ok=True)
    old_log.write_text("{}\n", encoding="utf-8")
    new_log.write_text("{}\n", encoding="utf-8")

    very_old = 1_000_000_000.0
    os.utime(old_wav, (very_old, very_old))
    os.utime(old_log, (very_old, very_old))

    removed_recs, removed_logs = retention_run_once()
    assert (removed_recs, removed_logs) == (1, 1)
    assert not old_wav.exists()
    assert not old_wav.parent.exists()
    assert new_wav.is_file()
    assert not old_log.exists()
    assert new_log.is_file()


def test_live_status_writes_steps_and_removes_at_end(tmp_path):
    from clinic_ivr.live import LiveStatus

    live = LiveStatus("SCL_test", str(tmp_path))
    live.update(step="menu", clinic="sector14", keys=["2"])
    data = json.loads((tmp_path / "SCL_test.json").read_text(encoding="utf-8"))
    assert data["step"] == "menu" and data["clinic"] == "sector14" and data["keys"] == ["2"]
    live.end()
    assert not (tmp_path / "SCL_test.json").exists()
    live.update(step="menu")  # after the end: ignored
    assert not (tmp_path / "SCL_test.json").exists()


def test_live_status_off_without_directory(tmp_path, monkeypatch):
    from clinic_ivr.live import LiveStatus

    monkeypatch.delenv("CLINIC_IVR_LIVE_DIR", raising=False)
    live = LiveStatus("SCL_test")
    live.update(step="menu")
    live.end()
    assert live.path is None

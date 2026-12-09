#!/usr/bin/env python3
"""Phase 1 acceptance test for the LiveKit IVR lab.

Checks the exit criteria from the "Clinic AI IVR - LiveKit Architecture" doc:
  * every clinic number lands on its own greeting,
  * keypresses work, including a wrong key, no input and hanging up mid-menu,
  * option 0 transfers to that clinic's staff line,
  * 10 simultaneous calls with clean audio, and server load during them,
  * every call is in the call log with clinic, keys, duration and outcome.

The lab Asterisk plays the caller: it places real SIP calls into LiveKit SIP,
sends RFC 4733 DTMF, keeps sending RTP and records what it hears. Audio is
scored against the prompt WAVs (lab/phase1_audio.py, run in the agent image).

Run inside WSL as root, with the lab stack up (bash lab/run.sh):
    python3 lab/phase1_test.py              # functional calls + 10-call load
    python3 lab/phase1_test.py --only load  # just the load test
    python3 lab/phase1_test.py --only booking  # book an appointment by phone (key 1)
Writes lab/data/lab-results/phase1-report-<time>.{md,json}.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

LAB = Path(__file__).resolve().parent
RESULTS = LAB / "data" / "lab-results"
LOGS = LAB / "data" / "logs"
PROMPTS = LAB / "prompts"
SOUNDS = LAB / "asterisk" / "sounds"
CONFIG = LAB / "build" / "clinic-ivr" / "clinics.json"
ASTERISK = "lab-asterisk-1"
AGENT_IMAGE = "lab-agent"
IN_CONTAINER = "/var/spool/asterisk/lab-results"
STACK = ["lab-livekit-1", "lab-sip-1", "lab-agent-1", "lab-asterisk-1", "lab-redis-1"]

GOOD_MATCH = 0.7      # prompt heard clearly (spectral-envelope match, 1.0 = identical)
ROUTE_MARGIN = 0.05   # expected clinic's greeting must beat every other clinic's by this much
MAX_LOSS_PCT = 1.0
MAX_JITTER_MS = 30.0


def sh(cmd: list[str], *, input: str | None = None, check: bool = True) -> str:
    res = subprocess.run(cmd, input=input, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout


def ast(cli: str) -> str:
    return sh(["docker", "exec", ASTERISK, "asterisk", "-rx", cli])


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def wav_peak(path: Path) -> int:
    """Loudest sample of a 16-bit WAV (0 = digital silence)."""
    from array import array
    with wave.open(str(path), "rb") as w:
        samples = array("h", w.readframes(w.getnframes()))
    return max(max(samples), -min(samples)) if samples else 0


@dataclass
class Call:
    id: str
    scenario: str
    clinic: str
    did: str
    caller: str
    steps: list[str]
    expect: dict
    audio: dict = field(default_factory=dict)       # label -> template path
    route_group: dict = field(default_factory=dict)  # label -> template path, pick-the-best set
    route_expect: str = ""
    staff_expect: str = ""   # staff number the REFER must reach
    log: dict | None = None
    phone: list[str] = field(default_factory=list)
    scores: dict = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)
    staff_lines: list[str] = field(default_factory=list)


class Lab:
    def __init__(self) -> None:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        self.clinics = cfg["clinics"]
        self.run = dt.datetime.now().strftime("%H%M%S")
        self.seq = 0
        self.lang = wav_seconds(PROMPTS / "custom/common/lang-select-en-hi.wav")
        self.notice = wav_seconds(PROMPTS / "custom/common/en/recording-notice.wav")
        self.invalid = wav_seconds(PROMPTS / "custom/common/en/invalid.wav")
        self.vm_intro = wav_seconds(PROMPTS / "custom/common/en/vm-intro.wav")
        confirmed = PROMPTS / "custom/common/en/book/confirmed.wav"
        self.confirm = wav_seconds(confirmed) if confirmed.exists() else 0.0

    def p(self, clinic: str, name: str) -> Path:
        return PROMPTS / f"custom/{clinic}/en/{name}.wav"

    # --- scenarios -----------------------------------------------------------

    def call(self, scenario: str, clinic: str) -> Call:
        self.seq += 1
        c = self.clinics[clinic]
        n = clinic[-1]
        welcome = wav_seconds(self.p(clinic, "welcome"))
        timings = wav_seconds(self.p(clinic, "timings"))
        # "n" waits until the language prompt is heard (0.4 s of sound), so
        # agent start-up time does not shift the script. Press the language key
        # ~1 s after that prompt ends (inside the 5 s window), then menu keys
        # 2 s into the menu prompt (barge-in).
        to_lang = ["n", f"w{self.lang - 0.4 + 1.0:.1f}", "d1"]
        to_menu = to_lang + [f"w{welcome + self.notice + 2.0:.1f}"]
        steps: list[str]
        expect: dict = {"clinic": clinic, "did": c["did"]}
        audio = {}
        if scenario == "info":
            steps = to_menu + ["d2", f"w{timings + 1.5:.1f}"]
            expect.update(keys=["2"], outcome="menu", language="en")
            audio["timings"] = str(self.p(clinic, "timings"))
        elif scenario == "staff":
            steps = to_menu + ["d0", "w45"]
            expect.update(keys=["0"], outcome="transferred", transfer_to=c["staff"][0]["e164"])
        elif scenario == "wrong-key":
            # Wrong key, then 2 on the second (last) menu visit: after the
            # timings the menu tries are used up, so the default action (staff)
            # runs.
            steps = to_menu + ["d7", f"w{self.invalid + 2.0:.1f}", "d2", "w60"]
            expect.update(keys=["7", "2"], invalid_keys=1, outcome="transferred",
                          transfer_to=c["staff"][0]["e164"])
            audio["invalid"] = str(PROMPTS / "custom/common/en/invalid.wav")
            audio["timings"] = str(self.p(clinic, "timings"))
        elif scenario == "no-input":
            steps = ["w120"]  # say nothing: language defaults, menu times out twice, then staff
            expect.update(keys=[], no_input=2, outcome="transferred", language="en",
                          transfer_to=c["staff"][0]["e164"])
        elif scenario == "voicemail":
            # 9 -> "leave a message" + beep, then a 4 s tone as the message.
            steps = to_menu + ["d9", f"w{self.vm_intro + 1.0:.1f}", "t440", "w4", "t0", "w1"]
            expect.update(keys=["9"], outcome="voicemail")
        elif scenario == "book":
            # 1 -> booking: the agent reads the next free slots; press 2 four seconds in
            # (barge-in), then hear the confirmation.
            steps = to_menu + ["d1", "w4", "d2", f"w{self.confirm + 8.0:.1f}"]
            expect.update(keys=["1", "2"], outcome="booked")
            audio["booked"] = str(PROMPTS / "custom/common/en/book/confirmed.wav")
        elif scenario == "hangup-in-menu":
            steps = to_menu  # steps end two seconds into the menu: the test hangs up
            expect.update(keys=[], outcome="menu")
        else:
            raise ValueError(scenario)
        call = Call(
            id=f"p1-{self.run}-{self.seq:02d}-{scenario}-{clinic}",
            scenario=scenario, clinic=clinic, did=c["did"],
            caller=f"7{self.run[:4]}{self.seq:05d}"[:10],
            steps=steps, expect=expect, audio=audio,
        )
        call.route_group = {cid: str(self.p(cid, "welcome")) for cid in self.clinics}
        call.route_expect = clinic
        if expect.get("outcome") == "transferred":
            call.staff_expect = c["staff"][0]["e164"][-10:]
            call.audio["staff-message"] = str(SOUNDS / f"staff-clinic{n}.wav")
        return call

    # --- placing calls ---------------------------------------------------------

    def place(self, call: Call) -> None:
        body = (
            f"Channel: Local/{call.did}@lt-dial/n\n"
            "Context: lt-phone\nExtension: s\nPriority: 1\n"
            "MaxRetries: 0\nWaitTime: 30\n"
            f"Setvar: __LT_ID={call.id}\n"
            f"Setvar: __LT_CALLER={call.caller}\n"
            f"Setvar: LT_STEPS={'_'.join(call.steps)}\n"
        )
        tmp = f"/var/spool/asterisk/tmp/{call.id}.call"
        sh(["docker", "exec", "-i", ASTERISK, "sh", "-c",
            f"mkdir -p /var/spool/asterisk/tmp && cat > {tmp} && "
            f"mv {tmp} /var/spool/asterisk/outgoing/"], input=body)

    def phone_events(self) -> dict[str, list[str]]:
        events: dict[str, list[str]] = {}
        path = RESULTS / "phone.log"
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split(" ", 2)
                if len(parts) == 3:
                    events.setdefault(parts[1], []).append(parts[2])
        return events

    def transfers(self) -> dict[str, list[str]]:
        """caller -> staff numbers the lab Asterisk received a REFER for."""
        out: dict[str, list[str]] = {}
        path = RESULTS / "transfers.log"
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    out.setdefault(parts[2], []).append(parts[1])
        return out

    def call_logs(self) -> dict[str, dict]:
        found = {}
        for path in sorted(LOGS.glob("calls-*.jsonl")):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                found[str(rec.get("caller", ""))] = rec
        return found

    def wait_done(self, calls: list[Call], timeout: float) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            events = self.phone_events()
            logs = self.call_logs()
            pending = [c for c in calls
                       if not any(e.startswith("ended") for e in events.get(c.id, []))
                       or c.caller not in logs]
            if not pending:
                break
            time.sleep(2)
        events, logs, transfers = self.phone_events(), self.call_logs(), self.transfers()
        for c in calls:
            c.phone = events.get(c.id, [])
            c.log = logs.get(c.caller)
            c.staff_lines = transfers.get(c.caller, [])

    def run_batch(self, calls: list[Call], timeout: float, stagger: float = 0.0,
                  during=None) -> None:
        for c in calls:
            self.place(c)
            if stagger:
                time.sleep(stagger)
        if during:
            during()
        self.wait_done(calls, timeout)

    # --- checks ----------------------------------------------------------------

    def score_audio(self, calls: list[Call]) -> None:
        jobs = []
        for c in calls:
            templates = dict(c.audio)
            templates.update({f"route:{k}": v for k, v in c.route_group.items()})
            jobs.append({"id": c.id, "recording": f"/lab/data/lab-results/{c.id}.wav",
                         "templates": {k: v.replace(str(LAB), "/lab") for k, v in templates.items()}})
        spec = RESULTS / f"audio-jobs-{self.run}.json"
        spec.write_text(json.dumps(jobs), encoding="utf-8")
        out = sh(["docker", "run", "--rm", "--network", "none", "--entrypoint", "python",
                  "-v", f"{LAB}:/lab:ro", AGENT_IMAGE, "/lab/phase1_audio.py",
                  f"/lab/data/lab-results/{spec.name}"])
        scores = json.loads(out)
        for c in calls:
            c.scores = scores.get(c.id, {"error": "no result"})

    def check(self, c: Call) -> None:
        f = c.failures
        if not any(e.startswith("answered") for e in c.phone):
            f.append("call was never answered by LiveKit")
        if c.log is None:
            f.append("no call-log record")
        else:
            for key, want in c.expect.items():
                got = c.log.get(key)
                if key == "transfer_to":
                    ok = str(got).endswith(str(want)[-10:])
                else:
                    ok = got == want
                if not ok:
                    f.append(f"log {key}={got!r}, expected {want!r}")
            if not c.log.get("duration_s"):
                f.append("log has no duration")
            if c.scenario == "book":
                check_booking(c.log, f)
            if c.scenario == "voicemail":
                secs = c.log.get("voicemail_seconds") or 0
                rec = c.log.get("recording_file") or ""
                if not rec or not 3.0 <= secs <= 7.0:
                    f.append(f"voicemail: {secs}s recorded to {rec or 'nothing'}, expected ~4-5 s")
                elif rec.startswith("/data/recordings/"):
                    local = LAB / "data" / "recordings" / rec[len("/data/recordings/"):]
                    # the caller's 4 s tone must be in the file, not just 4 s of line silence
                    if local.is_file() and wav_peak(local) < 1000:
                        f.append(f"voicemail: {rec} holds no caller audio (peak {wav_peak(local)})")
        s = c.scores
        if "error" in s:
            f.append(f"audio: {s['error']}")
            return
        for label in c.audio:
            if s.get(label, {}).get("score", 0) < GOOD_MATCH:
                f.append(f"audio: '{label}' prompt not heard clearly (score {s.get(label, {}).get('score')})")
        group = {k.split(":", 1)[1]: v["score"] for k, v in s.items() if k.startswith("route:")}
        if group:
            expected = c.route_expect
            best = max(group, key=group.get)
            others = [v for k, v in group.items() if k != expected]
            margin = group[expected] - (max(others) if others else 0)
            if best != expected or group[expected] < GOOD_MATCH or margin < ROUTE_MARGIN:
                f.append(f"audio: greeting best match {best} ({group[best]:.2f}); "
                         f"{expected} scored {group[expected]:.2f}")
        if c.staff_expect and c.staff_lines != [c.staff_expect]:
            f.append(f"staff line dialled {c.staff_lines or 'none'}, expected {c.staff_expect}")


BOOKING_URL = "http://127.0.0.1:8095"


def check_booking(log: dict, failures: list[str]) -> None:
    """The slot in the call log must be booked by this call in the appointment book."""
    import urllib.request
    slot, booking_id = log.get("booking_slot") or "", log.get("booking_id") or ""
    if not slot or not booking_id:
        failures.append(f"booking: call log has slot={slot!r} id={booking_id!r}")
        return
    try:
        with urllib.request.urlopen(f"{BOOKING_URL}/api/slots?clinic={log['clinic']}&date={slot[:10]}",
                                    timeout=5) as res:
            rows = json.loads(res.read())["slots"]
    except OSError as exc:
        failures.append(f"booking: appointment book not reachable ({exc})")
        return
    row = next((r for r in rows if r["start"] == slot), None)
    if row is None or row["status"] != "booked" or row["booking_id"] != booking_id or row["source"] != "ivr":
        failures.append(f"booking: {slot} in the appointment book is {row}, expected booking {booking_id} by the IVR")


def sample_load(stop: threading.Event, samples: list[dict]) -> None:
    while not stop.is_set():
        out = sh(["docker", "stats", "--no-stream", "--format",
                  "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"] + STACK, check=False)
        t = time.time()
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                cpu = float(parts[1].rstrip("%") or 0)
                mem = parts[2].split("/")[0].strip()
                samples.append({"t": t, "name": parts[0], "cpu": cpu, "mem": mem})


def parse_channelstats(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        nums = re.findall(r"\s(-?\d+(?:\.\d+)?)(?=\s|$)", line)
        if "ulaw" not in line and "alaw" not in line:
            continue
        if len(nums) < 9:
            continue
        rx_count, rx_lost, rx_pct, rx_jit, tx_count, tx_lost, tx_pct, tx_jit, rtt = map(float, nums[-9:])
        rows.append({"line": line.strip(), "rx_count": rx_count, "rx_lost": rx_lost,
                     "rx_pct": rx_pct, "rx_jitter_ms": rx_jit * 1000, "tx_count": tx_count})
    return rows


def host_info() -> dict:
    cpus = sh(["nproc"]).strip()
    mem = sh(["sh", "-c", "free -m | awk '/Mem:/ {print $2}'"]).strip()
    return {"cpus": cpus, "mem_mb": mem}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", choices=["functional", "booking", "load"])
    parser.add_argument("--concurrent", type=int, default=10)
    parser.add_argument("--one-at-a-time", action="store_true",
                        help="place the functional calls one by one (for screen recordings)")
    args = parser.parse_args()

    running = sh(["docker", "ps", "--format", "{{.Names}}"]).split()
    missing = [n for n in STACK if n not in running]
    if missing:
        print(f"Lab containers not running: {', '.join(missing)}. Start with: bash lab/run.sh")
        return 2
    contacts = ast("pjsip show contacts")
    online = [n for n in ("staff", "webstaff") if re.search(rf"(?<![\w-]){n}/", contacts)]
    if online:
        print(f"Staff phone online ({', '.join(online)}): transfers would ring it. "
              "Unregister the softphone / close the lab console first.")
        return 2
    RESULTS.mkdir(parents=True, exist_ok=True)
    for name in ("phone.log", "transfers.log"):  # FILE(...,l) only appends to existing files
        (RESULTS / name).touch()

    # After a restart the agent spends a while starting its warm processes;
    # calls placed then would be measuring start-up, not the IVR.
    for _ in range(45):
        out = sh(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", "lab-agent-1"], check=False)
        try:
            # ~2% per warm process (10 by default) when no calls are up
            if float(out.strip().rstrip("%")) < 30:
                break
        except ValueError:
            pass
        time.sleep(2)
    else:
        print("Agent never went idle; results may be skewed.")

    lab = Lab()
    clinics = sorted(lab.clinics)
    all_calls: list[Call] = []
    sections = []

    if args.only in (None, "functional"):
        print("Functional calls: each clinic's greeting + info, staff transfer per clinic, "
              "wrong key, no input, hang-up, voicemail ...")
        batches = [
            [lab.call("info", cid) for cid in clinics],
            [lab.call("staff", cid) for cid in clinics],
            [lab.call("wrong-key", clinics[1]), lab.call("no-input", clinics[2]),
             lab.call("hangup-in-menu", clinics[3]), lab.call("voicemail", clinics[4])],
            [lab.call("book", clinics[0]), lab.call("book", clinics[2])],
        ]
        if args.one_at_a_time:
            batches = [[c] for batch in batches for c in batch]
        for batch in batches:
            lab.run_batch(batch, timeout=180, stagger=1.0)
            all_calls += batch
            done = sum(1 for c in batch if c.log)
            if not args.one_at_a_time:
                print(f"  batch of {len(batch)}: {done} logged")
        sections.append(("Functional", list(all_calls)))

    if args.only == "booking":
        print("Booking calls: press 1, hear the next free slots, press 2, hear the confirmation ...")
        batch = [lab.call("book", clinics[0]), lab.call("book", clinics[2])]
        lab.run_batch(batch, timeout=120, stagger=1.0)
        all_calls += batch
        sections.append(("Booking", list(batch)))

    load_info = {}
    if args.only in (None, "load"):
        n = args.concurrent
        print(f"Load: {n} simultaneous calls across {len(clinics)} clinics ...")
        calls = [lab.call("info" if i % 2 == 0 else "staff", clinics[i % len(clinics)]) for i in range(n)]
        samples: list[dict] = []
        stop = threading.Event()
        sampler = threading.Thread(target=sample_load, args=(stop, samples), daemon=True)
        snapshots: list[str] = []
        peak_channels = [0]

        def during() -> None:
            # Snapshot RTP stats while every call is listening to prompts.
            time.sleep(lab.lang + 6)
            for _ in range(3):
                snapshots.append(ast("pjsip show channelstats"))
                legs = [l for l in ast("core show channels concise").splitlines()
                        if l.startswith("PJSIP/livekit-")]
                peak_channels[0] = max(peak_channels[0], len(legs))
                time.sleep(4)

        sampler.start()
        lab.run_batch(calls, timeout=180, stagger=0.0, during=during)
        stop.set()
        sampler.join(timeout=10)
        rows = [r for snap in snapshots for r in parse_channelstats(snap)]
        cpu: dict[str, float] = {}
        mem: dict[str, str] = {}
        for s in samples:
            cpu[s["name"]] = max(cpu.get(s["name"], 0.0), s["cpu"])
            mem[s["name"]] = s["mem"]
        load_info = {
            "concurrent_calls": n,
            "peak_active_calls_seen_by_asterisk": peak_channels[0],
            "rtp_rows": len(rows),
            "max_rx_loss_pct": max((r["rx_pct"] for r in rows), default=None),
            "max_rx_jitter_ms": max((r["rx_jitter_ms"] for r in rows), default=None),
            "peak_cpu_pct": cpu,
            "mem_at_end": mem,
            "host": host_info(),
        }
        sections.append((f"Load ({n} simultaneous)", calls))
        all_calls += calls

    print("Scoring audio ...")
    lab.score_audio(all_calls)
    for c in all_calls:
        lab.check(c)

    load_failures = []
    if load_info:
        if load_info["peak_active_calls_seen_by_asterisk"] < load_info["concurrent_calls"]:
            load_failures.append(f"only {load_info['peak_active_calls_seen_by_asterisk']} calls were up at once")
        if load_info["rtp_rows"] == 0:
            load_failures.append("no RTP statistics captured")
        else:
            if load_info["max_rx_loss_pct"] > MAX_LOSS_PCT:
                load_failures.append(f"RTP loss {load_info['max_rx_loss_pct']}% > {MAX_LOSS_PCT}%")
            if load_info["max_rx_jitter_ms"] > MAX_JITTER_MS:
                load_failures.append(f"jitter {load_info['max_rx_jitter_ms']:.1f} ms > {MAX_JITTER_MS} ms")

    # --- report ------------------------------------------------------------------
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    lines = [f"# Phase 1 test report ({dt.datetime.now().isoformat(timespec='seconds')})", ""]
    total_fail = sum(1 for c in all_calls if c.failures) + len(load_failures)
    lines.append(f"**Result: {'PASS' if total_fail == 0 else 'FAIL'}** "
                 f"({len(all_calls)} calls, {sum(1 for c in all_calls if not c.failures)} passed)")
    lines.append("")
    for title, calls in sections:
        lines += [f"## {title}", "",
                  "| Call | Clinic | Keys | Outcome | Staff line | Greeting match | Other audio | Result |",
                  "|---|---|---|---|---|---|---|---|"]
        for c in calls:
            log = c.log or {}
            route = c.scores.get(f"route:{c.route_expect}", {}).get("score", "")
            other = ", ".join(f"{k} {v['score']}" for k, v in c.scores.items()
                              if isinstance(v, dict) and "score" in v and not k.startswith("route:")
                              )
            result = "pass" if not c.failures else "FAIL: " + "; ".join(c.failures)
            lines.append(f"| {c.scenario} | {c.clinic} ({c.did}) | {' '.join(log.get('keys', [])) or '-'} "
                         f"| {log.get('outcome', '-')} | {' '.join(c.staff_lines) or '-'} | {route} "
                         f"| {other or '-'} | {result} |")
        lines.append("")
    if load_info:
        lines += ["## Load and audio quality", ""]
        lines.append(f"- Calls up at once (Asterisk): {load_info['peak_active_calls_seen_by_asterisk']}"
                     f" of {load_info['concurrent_calls']}")
        if load_info["rtp_rows"]:
            lines.append(f"- RTP from LiveKit: worst loss {load_info['max_rx_loss_pct']}%, "
                         f"worst jitter {load_info['max_rx_jitter_ms']:.1f} ms "
                         f"({load_info['rtp_rows']} channel samples)")
        lines.append(f"- Host (WSL): {load_info['host']['cpus']} CPUs, {load_info['host']['mem_mb']} MB RAM")
        for name, peak in sorted(load_info["peak_cpu_pct"].items()):
            lines.append(f"- {name}: peak CPU {peak:.0f}% (100% = one core), memory {load_info['mem_at_end'].get(name, '?')}")
        for msg in load_failures:
            lines.append(f"- FAIL: {msg}")
        lines.append("")
    report = "\n".join(lines)
    (RESULTS / f"phase1-report-{stamp}.md").write_text(report, encoding="utf-8")
    (RESULTS / f"phase1-report-{stamp}.json").write_text(json.dumps({
        "load": load_info, "load_failures": load_failures,
        "calls": [{k: getattr(c, k) for k in ("id", "scenario", "clinic", "did", "caller", "steps",
                                              "expect", "log", "phone", "scores", "failures")}
                  for c in all_calls],
    }, indent=1, default=str), encoding="utf-8")
    print()
    print(report)
    print(f"Report: {RESULTS / f'phase1-report-{stamp}.md'}")
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

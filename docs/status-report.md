# Clinic IVR on LiveKit: status and known issues

Status as of 5 December 2026, measured against the "Clinic AI IVR – LiveKit Architecture"
document. Code: `~/clinic-ivr`, branch `livekit-phase1`.

## Summary

The clinic IVR now runs on LiveKit, as the architecture document asks. Phase 1 is close to
done: five clinic numbers each reach their own greeting and menu, keypresses work
(including wrong keys and no input), option 0 transfers to that clinic's staff line, voicemail
records, and every call is logged and alerted. An automated acceptance test proves this on
every run, and a browser console lets anyone place and follow test calls.

Two things stand between Phase 1 and "done": the **10 simultaneous calls** check needs the real
server (this laptop runs out of CPU), and an **intermittent transfer bug in LiveKit SIP** needs
watching on the real Jio line. Phase 2 is prepared but waits on Jio. Phase 3 has not started.

| Phase | Goal | Progress |
|---|---|---|
| 1 | LiveKit platform as a working IVR (softphones, no Jio, no AI) | **About 90%**. Server and 10-call test remain |
| 2 | Real phone calls through Jio | **About 25%**. Config, firewall and checklist ready; blocked on Jio |
| 3 | AI voice agent replaces the menu | **Not started**. Open questions in the document still unanswered |

## Latest acceptance test

`python3 lab/phase1_test.py`, run with the machine otherwise idle. The test phone is an
Asterisk that places real SIP calls into LiveKit, presses keys, records what it hears and
scores the audio against the prompt files (1.0 = identical).

| Part | Result | Detail |
|---|---|---|
| Single calls | **14 of 14 pass** | Greeting + timings for all 5 clinics, transfer to each clinic's staff line, wrong key, no input, hang-up at the menu, voicemail. Audio 0.89 to 1.00 |
| 10 calls at once | **7 of 10 pass** | All 10 connected together, 0% RTP loss, 0 ms jitter. 2 greetings choppy (0.48, 0.54) from CPU starvation, 1 transfer hit the LiveKit bug below |
| Peak CPU during the 10 calls | | Agent 220%, LiveKit SIP 96%, test phones 75%, LiveKit server 50% (100% = one core) |

## Progress against the document

### Phase 1: LiveKit platform as a working IVR

| Document item | Status |
|---|---|
| Linux server (Ubuntu 22.04+, 4+ cores, 8 GB, static IP) | Not provisioned. Everything runs in WSL on a laptop |
| Redis | Done (Docker Compose) |
| LiveKit server: API key/secret, port 7880, RTC UDP 50000-60000 | Done, generated from `config/clinics.yaml` |
| LiveKit SIP: port 5060 and RTP range | Done |
| `lk` CLI for trunks and dispatch rules | Done differently: a bootstrap service creates them from config on every deploy |
| Inbound trunk, five test numbers, dispatch rule, one room per call, dialled number passed on | Done. Clinic is chosen from the dialled number in the agent's config (one source of truth) |
| IVR service: joins the room, loads the clinic, greeting + menu, DTMF, 0 = transfer, call log | Done, plus language choice, opening hours, voicemail, alerts, retention |
| Recorded prompts | Placeholder voices (Piper neural TTS). Real recordings still needed |
| Test: each number lands on the right greeting | Done, automated and checked by audio |
| Test: keypresses incl. wrong key and no input | Done |
| Test: transfer to staff and hang-up | Done (see issue 1) |
| Test: Zoiper/Linphone on 2-3 laptops and phones | Partly. MicroSIP and browser phones on this PC; other devices can't reach WSL |
| Test: 10 simultaneous calls, audio and server load | Partly. Measured, but fails on the laptop (issue 2) |
| **Exit criteria** | 3 of 4 met. "10 concurrent calls with clear audio" open |

### Phase 2: real calls through Jio

| Document item | Status |
|---|---|
| Order the Jio trunk (10+ channels), get SIP details | Not done. Questions listed in `docs/jio-checklist.md` |
| Inbound trunk with Jio IPs and real numbers | Ready: fill in `config/clinics.yaml` |
| Firewall allowing only Jio | Ready: `scripts/apply-firewall.sh` (rolls back if you lose SSH). Not yet run on a server |
| Outbound trunk for transfer to staff mobiles | Created by the bootstrap. Whether Jio supports SIP REFER is the key open question |
| Test calls from Jio, Airtel, Vi, landlines; one week stable | Blocked on the trunk |
| Interim GSM gateway or cloud number | Not started |
| Asterisk fallback if LiveKit SIP and Jio don't work together | Kept in `legacy/asterisk/` |

### Phase 3: AI voice agent

Not started. The agent already runs on the LiveKit Agents framework that Phase 3 builds on.
Still open from the document: which clinic pilots, which Hindi TTS voice, which booking
system and API, how long to keep recordings.

## Known issues

### 1. LiveKit SIP sometimes reports a successful transfer as failed

**What happens.** About 1 in 10 to 40 transfers, LiveKit SIP logs
`inbound call failed to transfer: transaction failed to complete (0 intermediate responses)`
5 ms after sending the SIP REFER, although the other side accepted it. The caller does reach
the staff line, but the agent thinks the transfer failed: it logs the call as "voicemail",
records a silent message and may send a false voicemail alert.

**Evidence.** Seen on 2 of about 22 transfers in our runs, both under load. It is open
upstream as [livekit/sip#906](https://github.com/livekit/sip/issues/906) ("REFER over UDP
reported failed although the peer answered 202"). Cause: when the 202 Accepted arrives within
about a millisecond, the SIP library deletes the transaction before reading it. The fix,
[livekit/sipgo#18](https://github.com/livekit/sipgo/pull/18), is not merged.

**Versions.** v1.27.0 (25 Nov 2026) is the newest release. The 9 commits on `main` since
then don't touch transfers. No upgrade fixes it yet.

**Impact on the real system.** Our lab carrier is Asterisk on the same machine, so it answers
in under a millisecond, the worst case. Jio is tens of milliseconds away, so this should be
much rarer there (inference, not yet measured).

**Next step.** Keep v1.27.0 pinned, recheck each LiveKit SIP release, and watch the first Jio
test calls for this log line.

### 2. The 10-call test fails on the development laptop

**What happens.** With 10 calls at once, some greetings start late or play choppy, and the
test's timed keypresses miss.

**Cause.** The lab runs on an Intel i5-3437U (2 cores, 4 threads, 2013) that also runs
Windows, the browser and the fake carrier. Network delivery is perfect (0% loss); the CPU
is not.

**Next step.** Run `lab/phase1_test.py` on the real server, with the fake phones on a
second machine or real softphones.

### 3. Each call costs more CPU on LiveKit than on Asterisk

Profiled with 4 calls held:

| Process | CPU per call |
|---|---|
| Agent call process | 25-33% of a core: Opus encoder about 7-8%, our Python about 5%, the rest LiveKit's media stack |
| LiveKit SIP | about 12% (Opus to G.711 and resampling) |

About half of this is kernel time, which WSL inflates. Turning off redundant audio, enabling
DTX, lowering the bitrate or using a 16 kHz source gave nothing; feeding audio in 100 ms
frames halved our Python thread and is kept.

**Next step.** Size the server from a measurement on real Linux. Until then, plan on **6 to
8 cores** rather than the document's 4.

### 4. Prompts are synthetic

All prompts are Piper TTS placeholders (the earlier espeak voices sounded robotic and were
replaced). Real Hindi and English recordings are needed; `build/PROMPTS.md` lists every file
and its wording.

### 5. Lab limits

- No real carrier. Transfers are proven only against Asterisk using a SIP URI; production
  uses `tel:` and must be checked with Jio.
- Softphones on other devices can't reach the WSL lab. On the real server they can.
- The WSL VM shuts down when no Windows process uses it; `lab/keepalive.ps1` keeps it up.

### 6. Staff conversations are not recorded by LiveKit

After a transfer (SIP REFER) the call leaves LiveKit, so the patient-staff conversation can't
be recorded by this system. If clinics need it, use Jio-side call recording.

## Fixed during this work

| Problem | Fix |
|---|---|
| Prompt loading did a blocking file check on the audio loop (1 s stalls in the lab) | Moved to a thread |
| Voicemail recording rewrote the WAV header every frame on the audio loop (100-330 ms stalls) | Buffered in memory, written once in a thread |
| Bursts of calls each started a new Python process | 10 warm processes (`CLINIC_IVR_IDLE_PROCESSES`) |
| Python overhead per call | Prompts fed in 100 ms frames |
| Caller audio decoded all call long | Subscribed only while recording voicemail |
| Call log dropped wrong keys and timeouts | Logs every key, `invalid_keys` and `no_input` |
| Robotic lab voices | Piper neural voices |
| Console: End button stayed disabled; test call could hang | Fixed; End also ends calls placed elsewhere |

## What is needed to finish

1. **A server** on the office network with a static IP: Ubuntu 24.04, 6-8 cores, 8 GB.
2. **Jio's answers** to `docs/jio-checklist.md`, especially SIP REFER support, SBC addresses,
   authentication and number format.
3. **Real prompt recordings** in Hindi and English.
4. **Clinic data**: real numbers, staff mobiles, hours, holidays, addresses.
5. **Phase 3 decisions**: pilot clinic, Hindi TTS, booking system and API, recording retention.

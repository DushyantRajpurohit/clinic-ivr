# Local SIP lab

This is a zero-cost, local-only replacement for a real SIP trunk. It proves the
LiveKit IVR, DTMF menus, staff transfer and voicemail recording without a
carrier, DID or PSTN bill.

It is **not** a production phone system. It has no real phone number, no PSTN
caller ID, no carrier REFER test and no inbound calls from outside the machine.
For a real clinic line you still need a paid SIP trunk/DID provider.

## Topology

```text
Patient softphones 1001-1003          Staff softphone "staff" (optional)
        |  SIP/UDP 5062                        ^
        v                                      |
Asterisk 20 container (fake carrier) ----------+
        |  SIP/UDP 5060, DIDs 1204567891..1204567895 (Sunrise, Lotus, Greenfield, Riverside, Hilltop)
        v
 LiveKit SIP -> room per call -> clinic-ivr agent -> menu / transfer / voicemail
        |
        +-- staff transfer 987654321N (clinic N) -> rings "staff" if registered,
        |   otherwise Asterisk answers "<clinic> staff desk connected"
        +-- recordings and logs under lab/data/
```

This is Phase 1 of the LiveKit architecture doc: five clinic numbers, each
with its own greeting, menu and staff line, no carrier and no AI.

Asterisk is the fake carrier. It accepts the softphones, forwards the five lab
DIDs to LiveKit, and handles the REFER when the agent transfers to staff: if a
softphone is registered as `staff` it rings (caller ID shows the clinic),
otherwise it auto-answers with that clinic's staff message so a transfer can be
heard end-to-end. The lab transfer uses a SIP URI (`sip:9876543211@<lab-ip>:5062`)
because Asterisk rejects a `tel:` URI in `Refer-To`; production keeps the default
`tel:{number}` template.

## Ports

| Service | Port |
|---|---|
| Asterisk SIP | `5062/udp` |
| LiveKit SIP | `5060/udp` |
| LiveKit API/WebSocket | `7880/tcp` |
| LiveKit RTC TCP | `7881/tcp` |
| LiveKit RTP | `50000-50100/udp` |
| Asterisk RTP | `21000-21100/udp` |

All containers use host networking inside WSL. Windows reaches them through the
WSL IP (`172.23.76.205` at the time of writing).

## Prerequisites

- Docker Engine and Compose inside WSL Ubuntu-24.04
- `sox`, Python 3 in WSL
- Piper neural TTS at `/opt/ivr-lab-piper` with the `hi_IN-pratham` and
  `en_US-lessac` voices in `%LOCALAPPDATA%\clinic-ivr-lab\voices` (from the
  Asterisk lab). Without them `generate_prompts.py` falls back to `espeak-ng`,
  which sounds robotic.
- MicroSIP 3.23.x on Windows
- The Windows firewall must allow UDP traffic to the WSL IP on the ports above

## First run

From Windows PowerShell:

```powershell
wsl -d Ubuntu-24.04
cd "/mnt/c/Users/<you>/clinic-ivr"
bash lab/run.sh
```

`run.sh` calls `setup.sh`, renders the generated configs, generates TTS prompts
and the Asterisk staff prompt, writes `lab/.env` with the current WSL IP, starts
the stack and prints status. The first run also builds the agent image.

To keep the WSL VM alive when no terminal is open, run this once from Windows:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\lab\keepalive.ps1
```

Stop the keeper with `.\lab\keepalive.ps1 -Stop`.

Configure the softphone **after** `setup.sh` has run, because it needs the
current WSL IP:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\lab\configure_softphone.ps1
```

This backs up `%APPDATA%\MicroSIP\MicroSIP.ini` to
`MicroSIP.ini.before-clinic-lab`, adds a second account called `Clinic Lab`, sets
both the SIP server and proxy to the WSL IP on port `5062`, and makes it active.
The proxy setting is required: without it MicroSIP sends the INVITE straight to
LiveKit on `5060` and bypasses Asterisk. The lab Asterisk endpoint is
deliberately no-auth, so the password is blank. Do not reuse this configuration
outside the lab.

Start MicroSIP and dial one of the clinic numbers:

| Dial | Clinic | Staff line |
|---|---|---|
| `1204567891` | Sunrise Clinic | `9876543211` |
| `1204567892` | Lotus Clinic | `9876543212` |
| `1204567893` | Greenfield Clinic | `9876543213` |
| `1204567894` | Riverside Clinic | `9876543214` |
| `1204567895` | Hilltop Clinic | `9876543215` |

More testers: register other softphones (Zoiper, Linphone) as `1002` or `1003`,
same server, no password. To hear a transfer ring a person, register one as
`staff` and press 0 in any clinic menu. WSL is only reachable from this PC; on
the real server, phones on the office network register to the server's IP.

After recreating the Asterisk container, the old MicroSIP registration goes
stale. Restart MicroSIP before the next call (or wait for registration refresh).
The same applies after a WSL IP change.

## Menu

The generated lab menu is:

| Key | Action |
|---|---|
| `0` or `1` | Transfer to that clinic's staff line (see above) |
| `2` | Timings information |
| `3` | Directions information |
| `9` | Voicemail (record up to 15 seconds) |

The spoken menu says `0` for staff because both `0` and `1` map to the same
action. Pressing either works.

## Lab console (browser UI)

`run.sh` also starts the console: open **http://localhost:8090** in Chrome on
Windows. No softphone needed.

- **Patient's phone** (left): tap a clinic to call it. "Calling as" sets the
  caller ID the clinic sees in its call log. The keypad sends DTMF. The red
  button ends the call, including a call this page is only showing (a
  softphone or lab test caller): the console hangs that caller up in the lab
  Asterisk.
- **The line** (middle): which step the call is on, live: language, welcome,
  menu (with keys pressed), transfer, then put through or voicemail.
- **Receptionist's phone** (right): rings when a caller presses 0, showing the
  patient's number and which clinic's staff line it is. If you don't answer in
  25 seconds, the lab desk answers.
- **Play a test call**: no microphone needed. It calls Sunrise Clinic, picks
  English and asks for staff while you listen.
- **Every call, on record**: the agent's call log (outcome, keys, transfer,
  duration) with voicemail players; alerts for missed calls and voicemails;
  each clinic's setup; how it works.

Answering or calling with your own voice asks Chrome for the microphone. Use
headphones: both phones share it.

How it is wired: `console/server.py` (stdlib + PyYAML, runs in WSL) proxies the
browser phones' SIP WebSocket to the lab Asterisk (`webpatient` / `webstaff`,
WebRTC on `127.0.0.1:8088`), reads live call steps that the agent writes to
`data/live/` (`CLINIC_IVR_LIVE_DIR`, set only in the lab), the call log in
`data/logs/`, and receives the agent's alert webhook on `127.0.0.1:8091`.
Restart it with `bash lab/run.sh` or
`nohup python3 lab/console/server.py > lab/data/console.log 2>&1 &`.
Set `DEMO_PASSWORD` before sharing it beyond this PC.

The automated test refuses to run while the console is open (its receptionist
phone would ring on every transfer); close the tab first.

## Automated Phase 1 test

With the stack up, from WSL as root:

```bash
python3 lab/phase1_test.py                 # functional calls + 10-call load test
python3 lab/phase1_test.py --only load     # just the load test
python3 lab/phase1_test.py --concurrent 20 # a heavier load test
```

The lab Asterisk plays the patient: it places real SIP calls into LiveKit SIP,
waits until it hears the IVR, sends RFC 4733 DTMF, keeps RTP flowing and records
what it hears. The test then checks:

- each clinic number plays that clinic's greeting (the recording is scored
  against all five greetings and the right one must win),
- key 2 plays that clinic's timings, a wrong key plays `invalid`, no input
  falls through to the default action, hanging up mid-menu is logged,
- key 0 reaches that clinic's staff line (scored against all five staff
  messages),
- every call has a call-log line with clinic, keys, invalid keys, timeouts,
  duration and outcome,
- 10 calls at once: all up together, RTP loss and jitter from Asterisk's
  `pjsip show channelstats`, peak CPU/memory per container.

The report is written to `lab/data/lab-results/phase1-report-<time>.md` (and
`.json`), with the recordings next to it. Unregister any `staff` softphone
first, or transfers would ring it.

## Manual test checklist

1. Dial `1204567891`.
2. Hear the language prompt; press `1` for English or `2` for Hindi, then
   "Welcome to Sunrise Clinic".
3. Press `1` or `0`; confirm the call transfers and you hear "Sunrise Clinic staff
   desk connected" (or the `staff` softphone rings).
4. Repeat for `1204567892`..`1204567895` and check each greeting names the
   right clinic.
5. Call again, press `2`, and confirm the timings prompt plays.
6. Call again, press `3`, and confirm the directions prompt plays.
7. Call again, press `9`, speak a test message, hang up, then confirm a WAV
   appears under `lab/data/recordings/clinic1/...`.
8. Confirm a JSONL call record appears under `lab/data/logs/calls-*.jsonl`.
9. Repeat with `2` at the language prompt to sanity-check Hindi audio.

DTMF keys work immediately while the language or menu prompt is playing
(barge-in stops the prompt and handles the key right away), or during the pause
after the prompt finishes. MicroSIP can send the key from the command line, for
example `MicroSIP.exe /dtmf:9`; dial a number with `MicroSIP.exe 1204567891`.

Useful commands:

```bash
docker compose -f lab/docker-compose.yml ps
docker compose -f lab/docker-compose.yml logs -f asterisk agent sip
docker compose -f lab/docker-compose.yml down
```

## WSL IP changes

The WSL IP is not stable across restarts. If registration stops working:

```bash
cd "/mnt/c/Users/<you>/clinic-ivr"
bash lab/setup.sh
bash lab/run.sh
```

Then rerun `configure_softphone.ps1` on Windows so MicroSIP uses the new IP.

## Files

- `clinics.lab.yaml.in` — lab config template; `__LAB_IP__` is replaced by
  `setup.sh`
- `build/` — generated LiveKit/SIP/agent config and prompt scripts (ignored)
- `prompts/` — generated TTS WAVs (ignored)
- `data/` — lab recordings and call logs (ignored)
- `asterisk/` — Asterisk transport, softphone endpoints, dialplan (including the
  scripted test phone) and generated staff prompts
- `phase1_test.py` — automated Phase 1 acceptance test (functional + load)
- `phase1_audio.py` — audio scoring for the test (runs in the agent image)
- `docker-compose.yml` — isolated lab stack and its own Redis volume; sets
  `SIP_TRANSFER_URI_TEMPLATE="sip:{number}@${LAB_IP}:5062"` for Asterisk
- `setup.sh`, `run.sh` — render/start helpers; `setup.sh` writes `lab/.env`
- `keepalive.ps1` — starts/stops the hidden WSL keeper process
- `configure_softphone.ps1` — Windows MicroSIP account setup

## Limitations

- No real carrier: no PSTN, no real DID, no external callers, no carrier REFER
  or caller-ID test. The lab proves a SIP-URI REFER against Asterisk only;
  production uses the default `tel:` template and must be checked against the
  chosen carrier.
- No SMTP alert test. Webhook alerts (missed call, voicemail) go to the lab
  console on `127.0.0.1:8091`.
- No auth or TLS: intended only for a local WSL lab.
- Prompts are Piper TTS (neural, offline), so they sound natural but are still
  synthetic, and Hindi pronunciation of names can be off. Replace `lab/prompts/`
  with real recordings before judging production audio.
  Replace `lab/prompts/` with real recordings before judging production audio.
- `lab/data/` is lab data, not production data.

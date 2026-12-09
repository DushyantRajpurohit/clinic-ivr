# clinic-ivr

Phase 1 of the clinic phone system on **LiveKit**, behind a Jio SIP trunk.

Each clinic keeps its own number. The system knows which number was dialled, plays that
clinic's Hindi/English greeting and menu, rings that clinic's staff mobiles one at a time,
takes voicemail, and alerts the clinic about missed calls and messages.

Everything is generated from one file, `config/clinics.yaml`. Nobody edits the LiveKit
configs in `build/` by hand.

```
patient -> PSTN -> Jio SBC -> SIP/RTP -> LiveKit SIP -> LiveKit room -> clinic-ivr agent
                                                                         |
                       language -> welcome + recording notice -> open? -+
                                                                         |
                       menu -> transfer staff (one by one) -> voicemail
                                                                         |
                       call log + email/webhook alert + recording
```

## What's here

| Path | What it is |
|---|---|
| `config/clinics.example.yaml` | Every setting, commented. Copy to `config/clinics.yaml`. |
| `generator/render.py` | Validates the YAML and writes `build/`: LiveKit server, SIP, trunks, agent config, firewall, prompts. |
| `generator/templates/` | Jinja templates for the generated files. |
| `agent/clinic_ivr/` | The IVR agent: prompt playback, DTMF menu, sequential transfer, voicemail, alerts, retention. |
| `agent/Dockerfile` | Agent image (Python 3.12, non-root). |
| `docker-compose.yml` | Redis, LiveKit server, LiveKit SIP, bootstrap, agent, retention. |
| `scripts/deploy.sh` | Render, check prompts, build and start the stack. |
| `scripts/apply-firewall.sh` | Load nftables rules, rolling back automatically if you lose SSH. |
| `scripts/convert-prompts.sh` | Turn recorded prompts (m4a/mp3/wav) into 48 kHz mono WAV. |
| `tests/` | Generator, config, hours, DTMF and call-log tests. |
| `docs/` | Jio checklist, server setup, operations, compliance. |
| `docs/Clinic-IVR-Status-Report.pdf` | Progress against the architecture document and known issues (source: `status-report.md`). |
| `docs/Clinic-IVR-Install-Guide.pdf` | Install and use guide for the lab and the clinic server, with screenshots (source: `install-guide.md`). |
| `docs/Clinic-IVR-Jio-SIP-Guide.pdf` | Getting the Jio SIP trunk: cost, time to go live, documents and steps (source: `jio-sip-trunk-guide.md`). |
| `docs/Clinic-IVR-Jio-Integration.pdf` | How Jio calls reach the server: what Jio provides, the call path and SIP messages, clinic routing, booking, transfer, our configuration, tests and troubleshooting (source: `jio-integration.html`, printed with headless Chrome). |
| `docs/Clinic-IVR-Phone-Booking.pdf` | How a phone booking works, step by step: who does what, the requests sent, what the caller hears, the call log, what can go differently, and what is left before go-live (source: `phone-booking.html`). |
| `booking/` | Demo appointment book the IVR books into (menu key 1): SQLite slots API plus a live slot-grid page on http://localhost:8095. Stands in for the clinic's booking software. |
| `legacy/asterisk/` | The previous Asterisk implementation, kept as a fallback reference. |

## Quick start

### On a laptop

Python 3.10+ with `pyyaml`, `jinja2`, `pytest`:

```bash
cp config/clinics.example.yaml config/clinics.yaml   # fill in real numbers
python generator/render.py config/clinics.yaml        # validates; writes build/
cat build/PROMPTS.md                                  # what to record, per clinic
python -m pytest tests                                # generator and agent tests
```

### On the server

Ubuntu 24.04 or Debian 12, with a static IP on the voice VLAN. See
[docs/server-setup.md](docs/server-setup.md) for the full first-time setup.

```bash
sudo apt install -y docker.io docker-compose-v2 nftables
sudo usermod -aG docker "$USER"       # log out and back in

git clone <repo> /opt/clinic-ivr
cd /opt/clinic-ivr
cp config/clinics.example.yaml config/clinics.yaml
$EDITOR config/clinics.yaml
cp .env.example .env
$EDITOR .env                          # LiveKit keys, Jio password, SMTP password

python3 generator/render.py config/clinics.yaml
sudo scripts/deploy.sh config/clinics.yaml
sudo scripts/apply-firewall.sh
```

Put the prompt WAVs under `prompts/` (mounted read-only into the agent), or convert
recordings with `scripts/convert-prompts.sh`.

## How a call flows

1. Jio sends the call to the LiveKit SIP service. The inbound trunk only accepts the Jio
   SBC addresses (or the registered username).
2. The dispatch rule creates a room named `clinic-call-...` and asks the `clinic-ivr`
   agent to join it.
3. The agent reads the dialled number from `sip.trunkPhoneNumber` and finds the clinic.
   Unknown numbers go to the common line when one is configured, otherwise they hear
   `unknown-number`.
4. Clinic calls: language menu (if more than one language), welcome plus the DPDP
   recording notice, opening-hours check, then the menu.
5. Staff: the agent tries each staff mobile in order with `TransferSIPParticipant`; each
   attempt rings for `ring_seconds`, and the whole pass is capped by `queue_timeout`.
   Answered calls leave LiveKit and are handled by Jio/staff.
6. Nobody answered: play `all-busy`, beep, record a voicemail over the caller's LiveKit
   audio track, play `vm-thanks`, then delete the room to hang up.
7. After hours: play `closed`; if `after_hours: voicemail`, take a message. If
   `after_hours: message`, just hang up.
8. At the end of every call: one JSON line in `data/logs/calls-YYYY-MM.jsonl`, plus email
   and/or webhook alerts according to `alerts.on`.

Connected staff calls cannot be recorded by LiveKit: once the call is transferred with
SIP REFER it leaves the SFU. Use Jio-side call recording if the clinic needs it.

## Configuration

The example file is heavily commented. The main sections are:

- `site`: IP, ports, networks, timezone, container paths, retention, recording, alerts.
- `trunk`: Jio auth mode, SBC addresses, number format, outbound caller ID.
- `defaults`: languages, ring timing, hours, menu, after-hours behaviour, alert defaults.
- `clinics`: one block per clinic, with its DID and staff mobiles.
- `common_line`: optional single number whose menu routes to clinics.

Numbers can be written any way (`+91 120 456 7890`, `01204567890`, `1204567890`). They are
normalised to the 10-digit national number internally; trunk-facing values use
`number_format`.

Secrets never go in the YAML. They live in `.env`: `LIVEKIT_API_KEY`,
`LIVEKIT_API_SECRET`, `JIO_SIP_PASSWORD`, `SMTP_PASSWORD`, `WEBHOOK_SECRET`. The generator
reads `.env` only to validate the register mode; secrets are never written into `build/`.

Staff transfers use `tel:{number}` by default. If your trunk requires a SIP URI, set
`SIP_TRANSFER_URI_TEMPLATE` in `.env`, for example
`sip:{number}@sbc.example.com:5060`. The agent substitutes the staff member's E.164
number for `{number}`.

## Day-to-day

```bash
sudo scripts/deploy.sh config/clinics.yaml          # after changing the YAML
sudo scripts/deploy.sh config/clinics.yaml --restart # after changing ports/bind IP
docker compose logs -f agent
docker compose ps
```

Call logs and voicemail:

```
data/logs/calls-YYYY-MM.jsonl
data/logs/alerts.log
data/recordings/<clinic>/<YYYY>/<MM>/<DD>/<HHMMSS>-<caller>-<callid>.wav
```

The `retention` service runs daily and deletes recordings and call logs past
`site.retention`. The agent sends alerts in the background at the end of each call.

See [docs/operations.md](docs/operations.md) for test calls, log fields, alert delivery,
firewall changes and troubleshooting.

## Phase 1 lab (no carrier, no AI)

`lab/` runs the whole stack in WSL with Asterisk standing in for Jio: five test
clinic numbers, softphones for patients and staff, and an automated acceptance
test for the Phase 1 exit criteria of the LiveKit architecture doc (each clinic's
greeting, keypresses incl. wrong key and no input, transfer to the clinic's staff
line, 10 simultaneous calls with RTP loss/jitter and server load, call logs).
See [lab/README.md](lab/README.md).

## Tests

```bash
python -m pytest tests
python -m compileall -q agent generator tests
python generator/render.py config/clinics.example.yaml --out build --secrets .env
```

The tests cover number normalisation, hours, menu/action validation, the generated
LiveKit/SIP/firewall files, secret leakage, config loading, DTMF handling and call logs.

## Migration from Asterisk

The old implementation is under `legacy/asterisk/`. It is not used by the Compose stack.
The LiveKit stack is a full replacement: one YAML, Docker Compose, no `/etc/asterisk`,
no dialplan, no local Asterisk install.

## About this guide

This guide covers two installs:

- **Part A, the lab**: the whole system on a Windows PC (WSL), with a fake phone line, five
  test clinics and a browser console. Use it to try the IVR, demo it and run the
  acceptance test. No phone numbers or carrier needed.
- **Part B, the clinic server**: the real install on an Ubuntu server behind the Jio SIP trunk.

Both run the same code: the IVR agent, LiveKit server and LiveKit SIP, all generated from one
config file.

```
patient's phone
  -> phone line (Jio, or the lab Asterisk)
  -> LiveKit SIP -> one LiveKit room per call
  -> IVR agent: language, welcome, menu
  -> transfer to staff, timings, directions or voicemail
  -> call log, alerts, voicemail recordings
```

# Part A: the lab on Windows

## A1. What you need

| On | Software |
|---|---|
| Windows 10/11 | WSL 2 with the **Ubuntu-24.04** distribution; Google Chrome |
| Inside Ubuntu (WSL) | Docker Engine with the Compose plugin; `python3`, `python3-yaml`, `python3-jinja2`, `sox`, `espeak-ng` |
| Voices (optional but recommended) | Piper TTS at `/opt/ivr-lab-piper/piper/piper`, and the voices `hi_IN-pratham-medium.onnx` and `en_US-lessac-medium.onnx` (with their `.json` files) in `%LOCALAPPDATA%\clinic-ivr-lab\voices`. Without Piper the lab falls back to the robotic espeak-ng voice |

Install the Ubuntu packages once:

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 python3 python3-yaml python3-jinja2 sox espeak-ng
```

## A2. Get the code

Put the repository in your Windows user folder, for example `C:\Users\<you>\clinic-ivr`.
WSL sees it as `/mnt/c/Users/<you>/clinic-ivr`.

## A3. Keep WSL running

WSL stops its VM when no Windows program is using it, which would stop the lab. From
PowerShell in the repository folder, run this once per Windows session:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\lab\keepalive.ps1
```

## A4. Start the lab

```powershell
wsl -d Ubuntu-24.04 -u root
```

then, inside Ubuntu:

```bash
cd "/mnt/c/Users/<you>/clinic-ivr"
bash lab/run.sh
```

`run.sh` finds the WSL address, renders the configs, generates the voice prompts, starts
Redis, LiveKit, LiveKit SIP, the lab Asterisk and the IVR agent in Docker, and starts the
console. The first run builds the agent image and synthesises every prompt, which takes a
few minutes; later runs take seconds. It ends with:

```
Console: http://localhost:8090 (open it in Chrome on Windows)
Dial 1204567891..1204567895 (Sunrise..Hilltop Clinic) from the softphone.
```

The five lab clinics:

| Clinic | Number | Staff line |
|---|---|---|
| Sunrise Clinic | 1204567891 | 9876543211 |
| Lotus Clinic | 1204567892 | 9876543212 |
| Greenfield Clinic | 1204567893 | 9876543213 |
| Riverside Clinic | 1204567894 | 9876543214 |
| Hilltop Clinic | 1204567895 | 9876543215 |

Each clinic's menu: **1** or **0** talk to staff, **2** timings, **3** directions, **9** leave a
message. The language menu comes first: **1** English, **2** Hindi.

## A5. Open the console

Open **http://localhost:8090** in Chrome. The three dots at the top right must be green:
**IVR** (the agent is running), **Patient** and **Receptionist** (the two browser phones are
connected to the lab line).

![The lab console start page](images/console-home.jpg)

**Play a test call** places a scripted call while you listen: it calls Sunrise Clinic,
presses 1 for English, then 0 for staff. No microphone needed.

## A6. Call a clinic yourself

Scroll to the phones. The patient's phone lists the five clinics; tap the green button next
to one to call it. **Calling as** is the caller ID the clinic will see in its call log.

![The patient's phone with the five clinics](images/console-dial.jpg)

To talk or press keys on a live call, Chrome asks for the microphone the first time. Use
headphones: both phones on the page share your microphone and speakers.

## A7. Follow the call

While a call is up, the black capsule shows the clinic, caller, language and time, and the
line between the phones lights each step: phone line, language, welcome, menu (with the keys
pressed), transfer, then "put through" or voicemail.

When the caller presses 0, the agent transfers the call to that clinic's staff line and the
**receptionist's phone rings**, showing the caller's number and which clinic's line it is.
Accept to talk to the patient. If nobody answers within 25 seconds, the lab desk answers
with a short message instead.

![A live call: the caller pressed 0 and the receptionist's phone is ringing](images/console-live-call.jpg)

The red button on the patient's phone ends the call, including calls placed from a
softphone or by the test.

## A8. Calls, alerts and clinic setup

Below the phones, **Every call, on record** has four tabs.

**Calls** lists every finished call from the agent's call log: clinic, caller, outcome, keys
pressed, duration, and a player for voicemails.

![The call log](images/console-calls.jpg)

**Alerts** shows what the clinic would be told: missed calls (with where the caller hung up)
and voicemails, with a player.

![Missed-call and voicemail alerts](images/console-alerts.jpg)

**Clinics** shows each clinic's number, hours, languages, staff and menu, read from the lab
config. **How it works** explains the call flow in plain words.

![Clinic setup](images/console-clinics.jpg)

## A9. Optional: a desktop softphone

The lab line also accepts SIP softphones. For MicroSIP on Windows, close MicroSIP and run:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\lab\configure_softphone.ps1
```

It adds a "Clinic Lab" account (user `1001`, no password, server and proxy `<WSL IP>:5062`).
Dial a clinic number to call it. Other softphones (Zoiper, Linphone) can register as `1002`
or `1003`, or as `staff` to receive transfers. Rerun the script if the WSL address changes.

## A10. Run the acceptance test

The acceptance test checks the Phase 1 exit criteria automatically. **Close the console tab
first**: its receptionist phone would otherwise ring on every test transfer, and the test
refuses to start while it is online.

```bash
cd "/mnt/c/Users/<you>/clinic-ivr"
python3 lab/phase1_test.py                 # single calls + 10 calls at once (about 8 minutes)
python3 lab/phase1_test.py --only functional
python3 lab/phase1_test.py --only load --concurrent 10
```

It places real SIP calls through LiveKit, presses keys, records what the caller hears and
scores it against the prompt files. It checks every clinic's greeting and timings, a wrong
key, no input, hanging up mid-menu, a transfer to each staff line, a voicemail, and 10
calls at once (RTP loss, jitter and CPU per container). The report is written to
`lab/data/lab-results/phase1-report-<time>.md`.

On a small laptop the 10-call part fails for lack of CPU; run it on the real server for a
fair result.

## A11. Stop the lab

```bash
bash lab/run.sh down
```

and, in PowerShell, `.\lab\keepalive.ps1 -Stop`.

# Part B: the clinic server

## B1. Server

Ubuntu 24.04 (or Debian 12), with a static address on the voice network. Plan on 6 to 8 CPU
cores and 8 GB of RAM for 10 simultaneous calls (see the status report).

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 nftables ffmpeg git python3 python3-yaml python3-jinja2
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"      # log out and back in
```

All services use host networking, because SIP and RTP need the server's real address. Keep
ports 5060, 6379, 7880-7881, 8080 and 10000-60000 free.

## B2. Code and configuration

```bash
sudo mkdir -p /opt/clinic-ivr && sudo chown "$USER" /opt/clinic-ivr
git clone <repo> /opt/clinic-ivr
cd /opt/clinic-ivr
cp config/clinics.example.yaml config/clinics.yaml
nano config/clinics.yaml
```

Set at least: `site.server_ip`, `site.admin_cidrs` (where you SSH from),
`site.client_cidrs`, `trunk.sbc_hosts` (Jio's SBC addresses), each clinic's `did` and staff
mobiles, and the alert email settings. Jio's details come from `docs/jio-checklist.md`.

## B3. Secrets

```bash
cp .env.example .env
openssl rand -hex 32      # use as LIVEKIT_API_SECRET
nano .env
chmod 600 .env
```

`.env` holds the LiveKit key and secret, `JIO_SIP_PASSWORD` (only if Jio uses registration),
`SMTP_PASSWORD` and `WEBHOOK_SECRET`. It is never committed.

## B4. Prompts

```bash
python3 generator/render.py config/clinics.yaml
cat build/PROMPTS.md
```

`PROMPTS.md` lists every prompt file and what to say in it. Have someone at the clinic
record them in Hindi and English, then convert them:

```bash
scripts/convert-prompts.sh /path/to/recordings
```

## B5. Start

```bash
sudo scripts/deploy.sh config/clinics.yaml
docker compose ps
docker compose logs -f agent
```

The `bootstrap` container must exit 0: it creates the SIP trunks and the dispatch rule.

## B6. Firewall

```bash
sudo scripts/apply-firewall.sh
```

Confirm from a second SSH session with `sudo touch /run/clinic-ivr-fw-ok` within 60 seconds,
or the rules are removed automatically. Only Jio may reach SIP and RTP; SSH only from
`admin_cidrs`.

## B7. First real calls

1. Call each clinic number from a mobile; check language, welcome and menu.
2. Press keys; press 0 and answer on the staff mobile.
3. Let it ring out and leave a voicemail.
4. Check `data/logs/calls-YYYY-MM.jsonl`, the alert email, and the WAV under
   `data/recordings/`.
5. Repeat from Jio, Airtel, Vi and a landline.

## B8. Day to day

```bash
sudo scripts/deploy.sh config/clinics.yaml        # after editing the config
docker compose logs -f agent sip                   # watch calls
```

Call logs: `data/logs/calls-YYYY-MM.jsonl`. Voicemails:
`data/recordings/<clinic>/<year>/<month>/<day>/`. Old files are removed daily according to
`site.retention`.

# Troubleshooting

| Problem | Fix |
|---|---|
| Console dots not green | Run `bash lab/run.sh` again; check `docker ps` shows the `lab-` containers |
| Lab stops after a while | Start `lab/keepalive.ps1` (WSL shut its VM down) |
| Softphone won't register | WSL's address changed: rerun `lab/setup.sh`, `lab/run.sh`, then `configure_softphone.ps1`, and restart MicroSIP |
| No sound in the browser | Allow the microphone for localhost:8090; use headphones |
| Acceptance test says "Staff phone online" | Close the console tab and unregister any `staff` softphone |
| Voices sound robotic | Piper or its voices are missing; see A1 and rerun `lab/run.sh` |
| Real server: no inbound calls | Work through `docs/jio-checklist.md` before changing the agent |

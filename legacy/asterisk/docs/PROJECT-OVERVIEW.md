# 1. What it is

This document explains what the clinic phone system does, how it works, what it's built
with, where everything lives in the code, how far Phase 1 has got, and how to run it.
Status as of 30 November 2026.

Each clinic keeps its own phone number. When a patient calls one, our own server in India
answers as that clinic:

- It greets the patient in Hindi or English.
- It plays a short notice that the call is recorded.
- It checks whether the clinic is open.
- It offers a menu: talk to staff, timings, directions, or leave a message.

If the patient wants staff, the server rings that clinic's staff mobiles. The mobiles show the
**clinic's** number, not the patient's, so staff know which clinic is being called. The staff
member presses 1 to accept, and the conversation is recorded under that clinic. If nobody
answers, or the clinic is closed, the patient leaves a voicemail.

Every call ends up in a log with the patient's real number. Every missed call or voicemail
sends an alert to the clinic so someone can call back.

It replaces a hosted service like Heyo with something we own: our server, our Jio line, our
recordings. Phase 2 will add an AI assistant on our own language model. This document covers
Phase 1 only.

# 2. How a call works

Step by step, in plain words (the diagram after this list shows the same flow):

1. **The patient dials the clinic's own number.** Jio delivers the call to our server and tells
   it which number was dialled. That's how the server knows which clinic to answer as.
2. **The IVR answers for that clinic:** language choice, welcome, then a recording notice that
   nobody can skip.
3. **It checks the opening hours and holidays.** If the clinic is closed, the patient hears the
   timings and the 112 emergency advice, then can leave a message.
4. **The menu.** Patients who press nothing are put through to staff anyway, because many
   patients never press keys.
5. **Staff mobiles ring**, all at once or one by one (set per clinic), each showing the clinic's
   number. Staff hear "Call for Sector 14 Clinic" and press 1 to accept. This check means a
   switched-off phone's network voicemail can never take the patient's call. If a staff member
   hangs up instead, the patient goes back into the queue rather than being cut off.
6. **Talk or leave a message.** Only the conversation with staff is recorded, filed under the
   clinic and the date.
7. **When the call ends,** a small program writes one line to the call log. For a missed call or
   a voicemail, it also emails the clinic (with the voicemail attached) and can notify an app.

```mermaid title="One call, start to finish"
flowchart TD
    A["Patient dials Sector 14's number<br/>(Jio tells our server which number)"] --> B["Hindi or English, welcome, recording notice"]
    B --> C{Open now?}
    C -->|Yes| D["Menu: staff, timings, directions, message"]
    C -->|No| V["Voicemail"]
    D -->|"Staff, or no key"| E["Ring staff mobiles<br/>showing the clinic's number"]
    D -->|Message| V
    E -->|"Staff presses 1"| F["Connected and recorded"]
    E -->|Nobody answers| V
    F --> L["Call logged"]
    V --> M["Call logged, clinic alerted"]
```

# 3. The tech stack

Everything is free and open source except the Jio line itself.

| Piece | What it is | What it does here |
|---|---|---|
| **Jio SIP trunk** | Phone lines delivered over a data connection (about 30 calls at once) | Brings patients' calls in and carries our calls out to staff mobiles. The only paid, external part. |
| **Asterisk 22 LTS** | Open-source phone-system software, used worldwide for 20+ years | The engine: answers calls, plays messages, reads keypresses, rings staff, records, takes voicemail. |
| **The dialplan** | Asterisk's rulebook (generated, never hand-edited) | The script the "receptionist" follows for every call. |
| **clinics.yaml** | One plain settings file | Clinics, numbers, staff mobiles, hours, holidays, menu, ring style. The only file you edit. |
| **Generator (Python)** | A program that turns clinics.yaml into Asterisk's files | Checks the settings for mistakes, then writes every config file, the firewall rules and the list of voice prompts to record. |
| **Voice prompts** | Short audio clips (8 kHz WAV) | What callers hear. The real ones will be recorded by a person. The lab uses computer voices. |
| **Call-end script (Python)** | Runs when each call ends | Writes the call log line and sends missed-call or voicemail alerts (email, webhook). |
| **Retention job (Python + systemd)** | Daily cleanup | Deletes recordings (90 days), voicemail (30) and call logs (365) after the set time, for DPDP. |
| **Firewall (nftables)** | The server's gatekeeper | Only Jio's equipment can send calls in. Only the admin network can log in. Stops toll fraud. |
| **Linux server** | Debian 12 or Ubuntu 24.04 | In the office, with mirrored disks and a UPS. |

Used only for testing and demos:

| Piece | What it does |
|---|---|
| **Lab "Jio"** | A second Asterisk on the same computer that pretends to be Jio, so everything can be tested with no real line. |
| **pytest + end-to-end test** | 42 checks on the generator, plus 8 scripted calls through two real Asterisk servers. |
| **Demo console** | A web page with two phones in the browser (WebRTC, JsSIP), a live view of each call, recordings, alerts and clinic settings. |
| **Piper** | Offline text-to-speech that gives the lab natural Hindi and English voices. |

```mermaid title="How the pieces connect"
flowchart TB
    P["Patient's mobile"] --> J["Jio line"]
    Y["clinics.yaml"] --> G["Generator"]
    J --> AST["Asterisk on our server"]
    G -->|"writes its settings"| AST
    AST -->|"rings through Jio"| S["Staff mobiles"]
    AST --> R[("Recordings and voicemail")]
    AST --> H["Call-end script"]
    H --> LOG[("Call log")]
    H --> AL["Email and app alerts"]
```

A daily retention job deletes old recordings, voicemail and log files.

# 4. File structure

Everything lives in the `clinic-ivr` folder (a git repository).

| Path | What's in it |
|---|---|
| `README.md` | Short introduction and quick start. |
| `config/clinics.example.yaml` | Every setting, explained. Copied to `config/clinics.yaml` with real data. |
| `generator/render.py` | The generator: reads clinics.yaml, checks it, writes everything into `build/`. |
| `generator/templates/asterisk/` | Templates for each Asterisk file. `extensions.conf.j2` is the call flow; `pjsip.conf.j2` is the Jio connection; `queues.conf.j2` rings the staff; `voicemail.conf.j2` holds the mailboxes. |
| `generator/templates/clinic-ivr.nft.j2` | The firewall rules template. |
| `bin/ivr-call-end` | Runs at the end of every call: call log, alerts. |
| `bin/ivr-retention` | The daily cleanup of old recordings, voicemail and logs. |
| `scripts/install-asterisk.sh` | Sets up a fresh server: builds Asterisk 22 and installs everything else. |
| `scripts/deploy.sh` | Applies clinics.yaml to the server: render, back up, install, reload. |
| `scripts/apply-firewall.sh` | Loads the firewall, and undoes it automatically if you lose access. |
| `scripts/convert-prompts.sh` | Converts recorded prompts (phone recordings, mp3) into the format Asterisk plays. |
| `systemd/` | Timer and service for the daily cleanup, plus log rotation. |
| `docs/jio-checklist.md` | The questions to ask Jio, and the go-live test plan. |
| `docs/server-setup.md` | Hardware, network, install and backups. |
| `docs/operations.md` | Day-to-day changes, where files live, troubleshooting. |
| `docs/compliance.md` | Recording notice, DPDP, retention, telecom rules. |
| `tests/test_render.py` | 42 unit tests for the generator. |
| `tests/e2e/` | The end-to-end test: real IVR plus fake Jio, scripted patients and staff. |
| `tests/lab/` | The hands-on lab and demo console (`run-lab.sh`, `demo_server.py`, `ui/`). |
| `build/` (not in git) | Generated output. Rebuilt every time, never edited. |

About 5,100 lines of code, templates, tests and docs in total.

# 5. How much of Phase 1 is done

**In short: the software is built and tested. The on-site and telecom work hasn't started,
because it needs the Jio line and the server.**

| Phase 1 item (from the brief) | Status |
|---|---|
| One route per number: the right clinic's greeting and menu, Hindi/English | **Done**, tested |
| Reading the dialled number from the Request-URI or the To header | **Done**, both tested. Which one Jio uses is still to confirm with them. |
| A queue per clinic ringing staff mobiles over the trunk, one by one or all together | **Done**, tested |
| Clinic's own number shown as caller ID to staff | **Done** in the lab. Whether Jio accepts it is to confirm with them. |
| "Press 1 to accept", so network voicemail can't take calls | **Done**, tested (extra safeguard, not in the brief) |
| Voicemail per clinic | **Done**, tested |
| Missed-call alerts | **Done**: email and webhook built and tested. Needs the SMTP account details. |
| Record all calls, tag by clinic, retention period | **Done**, tested (recordings, voicemail and logs) |
| Firewall: calls only from Jio, admin access only | **Done**, rules generated and checked. Not yet applied to a server. |
| Common line (optional sixth number) | **Done**, tested |
| Recording and DPDP notice, retention | **Done** in software. Wording needs review by whoever handles DPDP. |
| Install and deploy scripts for the server | **Written**, not yet run on real hardware |
| Jio confirmations (codec, DTMF, number format, caller ID, failover) | **Waiting on Jio**. The questions are in docs/jio-checklist.md. |
| Server hardware (8 cores, mirrored SSDs, UPS) | **Not started**: to be bought and set up |
| Voice VLAN and network | **Not started**: on-site work |
| Real voice prompts (about 70 clips, Hindi and English) | **Not started**: scripts ready in build/PROMPTS.md, need recording |
| Real clinic data (numbers, staff mobiles, hours) | **Not started**: needs the clinics' details |
| Go-live tests on the real line | **Not started**: needs Jio |

Rough progress, by effort:

| Area | Progress |
|---|---|
| Software (IVR, alerts, recording, retention, firewall, scripts) | about 95% |
| Testing (automated tests, lab, demo console) | done |
| Telecom (Jio trunk and numbers) | 0%, waiting on Jio |
| Server and network on site | 0% |
| Content (voice prompts, real clinic data) | 0% |
| **Phase 1 overall** | **about 60%** |

The 60% is an estimate. The remaining 40% is mostly waiting and on-site work rather than
programming. Once the Jio line and the server exist, going live is a matter of days: install,
deploy, record prompts, run the go-live checks.

The things in the way, in order:

1. **Contact Jio** with docs/jio-checklist.md, and ask for one number to be activated early.
2. **Buy the server** and set up the voice VLAN (docs/server-setup.md).
3. **Record the prompts** from build/PROMPTS.md, and collect each clinic's real details.

# 6. How to run it

## 6.1 The demo (on this Windows PC, with WSL)

This runs the real IVR with a lab line. No phone number is needed.

1. Open PowerShell and start the lab:

   ```
   wsl -d Ubuntu-24.04 -u root --cd "C:\Users\<you>\clinic-ivr" -- bash tests/lab/run-lab.sh
   ```

   Leave that window open. It prints each call as it ends; Ctrl+C stops the lab.
2. Open **http://localhost:8080** in Chrome or Edge and allow the microphone.
3. Click **Play a test call** to hear a complete call with no microphone. Or click a clinic on
   the patient's phone to call it yourself, and answer on the receptionist's phone. Use
   headphones.

What to try: Sector 14 rings you and a bot desk; Indirapuram rings out to voicemail;
Noida 62 is set as closed today; the common line asks which clinic.

The lab's settings are in `tests/lab/clinics.lab.yaml`. Restart the lab after changing them.

## 6.2 The tests

| Test | Command | Checks |
|---|---|---|
| Unit tests (Windows or Linux) | `python -m pytest tests` | 42 checks on settings validation and generated files |
| End-to-end (in WSL, lab stopped) | `wsl -d Ubuntu-24.04 -u root --cd "C:\Users\<you>\clinic-ivr" -- bash tests/e2e/run-e2e.sh` | 8 scripted calls: answered, voicemail, closed, staff declines, missed, common line, unknown number, plus alerts, retention and firewall |

## 6.3 The real server (once Jio and the hardware are ready)

1. Install Debian 12 or Ubuntu 24.04 with mirrored disks, and copy the `clinic-ivr` folder to
   the server.
2. `sudo scripts/install-asterisk.sh` builds Asterisk 22 and installs everything (about 10
   minutes).
3. Fill in `/etc/clinic-ivr/secrets.env` (SMTP password, and the Jio password if needed).
4. Copy `config/clinics.example.yaml` to `config/clinics.yaml` and enter the real clinics, Jio's
   answers and staff mobiles.
5. Record the prompts listed in `build/PROMPTS.md`, then run
   `sudo scripts/convert-prompts.sh <folder>`.
6. `sudo scripts/deploy.sh config/clinics.yaml`, and again after every settings change.
7. `sudo scripts/apply-firewall.sh`, then confirm from a second login within 60 seconds.
8. Run the go-live checks at the end of `docs/jio-checklist.md`.

# 7. What the demo console looks like

![The demo console mid-call: the patient's phone on a call, the live line, and the receptionist's phone ringing with the clinic's number](images/demo-console-mid-call.jpg){width=full}

Left: the patient's phone on a call. Middle: the live card with the clinic, caller, language
and timer, and the line showing which step the caller is on. Right: the receptionist's phone
ringing, showing the clinic's number.

# 8. After Phase 1

- **Phase 1b, the staff app:** call logs, recordings and missed calls in a proper app for each
  clinic, built on Asterisk's ARI with Postgres. The call log written today is ready to import.
- **Phase 2, the AI assistant:** answers bookings, timings, directions and report status using
  our own language model, speech recognition and text-to-speech. Asterisk 22 was chosen partly
  because Phase 2 needs it. Recordings are kept in the 8 kHz format needed to test speech
  recognition on real calls.

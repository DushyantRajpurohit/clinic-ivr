# Hands-on lab: call the IVR from your PC

The real generated IVR runs in WSL behind a lab "Jio". You call it from a softphone, hear
the prompts, press keys, and answer as staff. No phone number or provider is involved.

Prompts are spoken by machine voices, offline. They're only for trying the flow.
Production prompts are recorded by a person (see `build/PROMPTS.md`).

- Best: **Piper** neural voices (Hindi `hi_IN-pratham`, English `en_US-lessac`). This
  needs the Linux Piper build in WSL at `/opt/ivr-lab-piper/piper/piper` and the voice files in
  `%LOCALAPPDATA%\clinic-ivr-lab\voices`. The Windows Piper build can't read Hindi text,
  so use the Linux one.
- Fallback: the Windows voice for English and espeak-ng (robotic) for Hindi.

## Start

```powershell
wsl -d Ubuntu-24.04 -u root --cd "C:\Users\<you>\clinic-ivr" -- bash tests/lab/run-lab.sh
```

Leave that window open: it prints each call as it ends, and closing it stops the lab
(Ctrl+C). The banner shows the server address, which changes if WSL restarts.

## Demo console (easiest): http://localhost:8080

Open it in Chrome or Edge and allow the microphone. Use headphones, because both phones share it.

- **Patient's mobile.** Click a clinic to call it, and use the keypad for menu choices. "Calling
  from" sets the patient number the clinic sees in its logs.
- **Receptionist's mobile.** Rings with a ringtone for Sector 14 calls and shows the *clinic's*
  number. Answer it, hear "Call for Sector 14 Clinic" plus the caller's number, and press 1.
  If you don't answer within 10 s, the bot desk takes the call.
- **Live call.** Shows which step the caller is on, and which staff phones are ringing.
- **Calls / Alerts / Clinics.** The call log with playable recordings and voicemail, the missed-call
  alerts the clinic would receive, and each clinic's setup. **How it works** explains the system to the audience.
- No microphone? "Place a scripted test call" runs a call end to end.

The console is `tests/lab/demo_server.py` + `tests/lab/ui/`. Browser phones use JsSIP over
WebRTC; their SIP WebSocket goes through the console at `/ws` (proxied to the lab Jio on :8088),
so one address carries everything. It's lab-only: the production IVR keeps HTTP off.

## Letting other people test it (Cloudflare quick tunnel, free)

1. Settings live in `tests/lab/lab.env` (git-ignored). `DEMO_PASSWORD` must be set before you
   share a link; the console then asks for it. A random one was generated for you.
2. Start the lab (above), then in a second PowerShell window:

   ```
   & "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://localhost:8080
   ```

   It prints an address like `https://some-words.trycloudflare.com`. Send testers that and the
   password. The address changes every time the tunnel restarts, and both windows (lab and
   tunnel) must stay open, with this PC awake.
3. **Audio for testers on other networks.** The tunnel carries the page and the phones'
   signalling, but call audio travels separately. STUN is already on, which works for many home
   connections. For mobile data and office networks, add a free TURN relay:
   - Create a free account at metered.ca (TURN server, free plan) or use Cloudflare's TURN
     service, and copy its TURN address, username and credential.
   - Put them in `lab.env`, for example
     `TURN_URLS=turn:global.relay.metered.ca:80,turns:global.relay.metered.ca:443?transport=tcp`
     plus `TURN_USERNAME=` and `TURN_CREDENTIAL=`, then restart the lab.
   - To prove the relay works, set `FORCE_RELAY=1`, restart, and place a test call.
4. Several testers can have the console open at once. They all share one lab: every
   receptionist phone rings for Sector 14 calls, and the live view shows the newest call.

The IVR's alert webhook listens on `127.0.0.1:8081`, which the tunnel never exposes.
Needs `asterisk asterisk-core-sounds-en-wav sox espeak-ng python3-yaml python3-jinja2` in WSL.

Self-check without a softphone: `... -- bash tests/lab/run-lab.sh selftest` places one
scripted call (English, key 1) and the lab window shows the result.

## Softphone (MicroSIP, free: https://www.microsip.org)

Menu ▸ Add account:

| Field | Value |
|---|---|
| SIP server | `<address from the banner>:5070`, e.g. `172.23.76.205:5070` |
| Username / Login | `patient` |
| Domain | same as SIP server |
| Password | `lab-patient-1` |
| Transport | UDP |

Settings ▸ DTMF method: **RFC2833**. Codecs: keep G.711 A-law / µ-law enabled.

To also be the receptionist, register a second softphone (e.g. Linphone or Zoiper, which
allow several accounts) as `staff` / `lab-staff-1` on the same server. If no staff
account is registered, only the bot answers.

## What to dial (from the patient account)

| Dial | Clinic | What happens |
|---|---|---|
| `1` | Sector 14 | Language ▸ welcome ▸ menu. Press **1**: your staff softphone and a bot ring together. The staff phone shows **+91 1204567890** (the clinic's number), hears "Call for Sector 14 Clinic" plus your number, and must press 1. If you don't answer within 10 s, the bot does. The conversation is recorded. Also try 2 (timings), 3 (directions), 9 (voicemail), or press nothing. |
| `2` | Indirapuram | Press 1: nobody answers, then "all staff are busy": leave a voicemail after the beep. |
| `3` | Noida 62 | Closed today (set as a holiday): closed message, then voicemail. |
| `0` | Common line | Choose a clinic (1/2/3). |

Things worth trying: hang up at the menu (missed call); answer as staff but hang up instead
of pressing 1 (you go back into the queue); press 1 at the very start of "Call for…".

## Results

- Lab window: one line per call (outcome, who answered, recording or voicemail file).
- Files, in Windows Explorer: `\\wsl.localhost\Ubuntu-24.04\var\tmp\ivr-lab\ivr\spool`
  (`recordings\<clinic>\YYYY\MM\DD\`, `voicemail\clinics\<clinic>\INBOX\`).
- Call log: `\\wsl.localhost\Ubuntu-24.04\var\tmp\ivr-lab\ivr\log\clinic-ivr\calls-*.jsonl`.
- Live Asterisk console: `wsl -d Ubuntu-24.04 -u root -- asterisk -C /var/tmp/ivr-lab/ivr/etc/asterisk.conf -rvvv`

Lab settings are in `tests/lab/clinics.lab.yaml`. Edit and restart the lab to try your own
menu, hours or ring strategy.

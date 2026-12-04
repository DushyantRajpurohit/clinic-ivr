# Compliance notes

This is engineering guidance, not legal advice. Have the clinic's compliance owner review
the wording, retention and access rules before go-live.

## What the system records

- **Voicemail only** in this phase. The agent records the caller's audio while they leave a
  message, from the beep until they hang up or reach `voicemail_max_seconds`.
- Connected staff calls are transferred out of LiveKit with SIP REFER and are **not**
  recorded by this stack. If the clinic needs those calls recorded, use Jio-side recording
  or a recording solution on the staff side, and tell callers about it.
- Call metadata (caller ID, dialled number, menu keys, outcome, duration, staff number
  tried) is written to `data/logs/calls-YYYY-MM.jsonl`.

## Notice

The agent plays `custom/common/<lang>/recording-notice.wav` before the clinic menu when
`site.recording.notice: true`. The suggested wording in `build/PROMPTS.md` says that calls
are recorded for quality and record-keeping, that details are used to manage appointments
and care, and that callers can ask at the clinic for more. Keep the notice accurate for
what you actually record: in this phase that is voicemail, not connected staff calls.

If you change the recording scope, change the notice in every language and re-record it.

## Purpose and minimisation

- Record only what is needed: a voicemail from a patient who chose to leave one.
- Alerts email the caller's number and, for voicemail, attach the WAV. Send them to a
  clinic mailbox, not a personal address. Consider omitting the attachment if email is not
  appropriately secured.
- The webhook payload contains call metadata; protect the endpoint and the
  `WEBHOOK_SECRET`.
- Do not add marketing or unrelated use of the recordings without a separate lawful basis.

## Retention

- `site.retention.recordings_days` controls voicemail deletion.
- `site.retention.call_log_days` controls metadata deletion.
- The retention service runs daily. Check `data/logs/alerts.log` and the container logs to
  confirm it runs.
- Keep retention as short as the clinic's purpose allows. Deleting on a schedule is part
  of the promise made in the notice.

## Access and security

- Restrict SSH to `site.admin_cidrs`; restrict the LiveKit API/WebRTC ports to
  `site.client_cidrs`.
- Keep `.env` at mode 600 and out of git. Rotate the LiveKit API secret and Jio/SMTP
  passwords if they leak.
- `data/recordings` and `data/logs` are owned by UID 10001 (the agent). Only administrators
  and the clinic's authorised staff should be able to read them.
- The LiveKit API key/secret in `.env` grants room and SIP admin rights. Treat it as a
  production secret.
- Email is not a secure channel. For strict environments, use the webhook with a private
  endpoint instead of attaching voicemail to email.

## Data subject requests

To find a caller's data, search the call log for their number and the recording path in the
matching line. The `call_id` links the two. Delete the WAV and edit or remove the log line
if a request requires it, then record the action in the clinic's register.

## Jio

The SIP trunk carries call metadata and audio. Confirm Jio's own recording, retention and
lawful-intercept terms. If Jio records calls, the clinic notice must cover that too.

# Compliance notes (Phase 1)

This is an engineering checklist, not legal advice. Have the recording notice, privacy
notice and retention periods reviewed by whoever handles your DPDP Act compliance.

## What the system does

- **Recording notice.** Every caller hears it in their chosen language before the menu,
  and can't skip it (`custom/common/<lang>/recording-notice`). Recording starts only once a
  staff member is connected. Suggested wording is in `build/PROMPTS.md`.
- **DPDP notice.** The same prompt says why the data is used (appointments and care) and
  where to ask for more. Keep a written privacy notice at each clinic and on your website
  that covers call recordings, voicemail and the call log: what is kept, for how long, who
  can access it, and how a patient can ask for it to be deleted.
- **Retention.** `ivr-retention` runs daily and deletes recordings (default 90 days),
  voicemail (30 days) and call logs (365 days). Every run is logged in
  `/var/log/clinic-ivr/retention.log`. Any copy you make (NAS, backups) needs the same limits.
- **Access.** Recordings and voicemail are readable only by the `asterisk` user and root
  (750 dirs). There's no web access in Phase 1. Alert emails contain the caller's number
  and the voicemail audio, so send them only to clinic addresses, not personal inboxes.
- **Erasure requests.** Find a patient's data with
  `grep <number> /var/log/clinic-ivr/calls-*.jsonl` (recording/voicemail paths are in each
  line), then delete those files. The Phase 1b app should make this a button.

## Telecom rules we stay inside

- **Own use only.** The trunk carries calls for our own clinics; we don't resell minutes or
  numbers.
- **No softphones answering PSTN calls from outside the clinic.** Staff are reached on
  their mobiles through the Jio trunk (a normal PSTN call), and there are no SIP extensions
  at all. Don't add internet softphones or apps that answer these calls remotely without
  checking the licence terms first.
- **No GSM/SIM gateways.**
- **Caller ID.** We only ever present our own Jio numbers, and staff calls show the clinic
  number.
- **Out-of-city clinic.** Its local number is call-forwarded to its own Jio number by its
  local operator; we never bridge one city's local network to another over IP.
- **Emergencies.** The closed-hours prompt tells callers to dial 112. Phase 2's assistant
  must transfer emergencies to a person and also say 112.

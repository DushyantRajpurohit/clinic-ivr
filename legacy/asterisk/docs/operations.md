# Day-to-day operations

Every change follows the same steps: edit `config/clinics.yaml`, run
`python generator/render.py config/clinics.yaml` to check it, commit it, then on the server run
`sudo scripts/deploy.sh config/clinics.yaml`. A deploy reloads without dropping live calls,
except with `--restart`.

## Common changes

| Task | Change in clinics.yaml |
|---|---|
| Add or remove a staff mobile | that clinic's `staff:` list |
| Ring one by one instead of all at once | `ring_strategy: linear` (order = list order); raise `queue_timeout` to about 35 s × number of staff |
| Change opening hours | `hours:` e.g. `["mon-sat 09:00-20:00", "sun 10:00-14:00"]`. Then re-record the `timings` and `closed` prompts. |
| Close for a holiday | `holidays: [2026-12-25]` |
| Change what a key does | `menu:` (`queue`, `voicemail`, `info:<prompt>`, `clinic:<id>`) |
| Who gets missed-call emails | `alerts.email` per clinic; `site.alerts.default_emails` for the common line |
| Keep recordings longer/shorter | `site.retention`, or per clinic `retention: {recordings_days: 180}` |

If you add a menu option or a clinic, `deploy.sh` lists the new prompts to record.

## Where things are

| What | Where |
|---|---|
| Per-call log (one JSON object per line) | `/var/log/clinic-ivr/calls-YYYY-MM.jsonl` |
| Alert delivery log | `/var/log/clinic-ivr/alerts.log` |
| Retention deletions | `/var/log/clinic-ivr/retention.log` |
| Recordings | `/var/spool/asterisk/recordings/<clinic>/YYYY/MM/DD/` |
| Voicemail | `/var/spool/asterisk/voicemail/clinics/<clinic>/INBOX/` |
| CDRs | `/var/log/asterisk/cdr-csv/Master.csv` and `<clinic>.csv` |
| Queue events (who was rung, who answered) | `/var/log/asterisk/queue_log` |
| Asterisk log | `/var/log/asterisk/full.log`, `messages.log` |

Missed calls today, as a quick check:

```bash
jq -r 'select(.outcome=="missed" or .outcome=="voicemail") | [.start, .clinic, .caller, .outcome, .stage] | @tsv' \
  /var/log/clinic-ivr/calls-$(date +%Y-%m).jsonl | grep "$(date +%F)"
```

## Troubleshooting

| Symptom | Look at |
|---|---|
| No calls arrive | `asterisk -rx "pjsip show contacts"` (both SBCs Avail?); `nft list ruleset`; `pjsip set logger on` while calling. Is the INVITE coming from an IP in `sbc_hosts`? |
| Calls go to the wrong clinic, or the common line | `full.log`: `Dialled number: …`. Wrong digits usually means `did_source` is wrong (ruri vs to). |
| Staff phones never ring | `full.log` around `Ringing staff`: `DIALSTATUS` CHANUNAVAIL means the trunk is down or qualify failed; CONGESTION or 403 means Jio rejected the caller ID or the number format (`cli_format`, `dial_format`). |
| Staff press 1 but nothing happens | DTMF not reaching us: confirm RFC 2833 with Jio. Mobile networks sometimes deliver DTMF late; ask staff to press after the message starts. |
| Callers' key presses ignored | Keys pressed during the welcome/recording notice are ignored on purpose. The menu accepts keys while it plays. |
| Voicemail cut off right after the beep | No audio packets from Jio (silence suppression). See jio-checklist #12. |
| No alert emails | `alerts.log`; SMTP settings in `site.alerts` and `SMTP_PASSWORD` in `secrets.env`. |
| Silence where a prompt should be | `deploy.sh` output lists missing prompts. Files must be 8 kHz mono WAV in `/var/lib/asterisk/sounds/custom/...`. |

Live view of a call: `asterisk -rvvv`. Live queue state: `asterisk -rx "queue show"`.

## Rolling back a bad deploy

```bash
sudo tar -xzf /var/backups/clinic-ivr/asterisk-<time>.tgz -C /etc && sudo asterisk -rx "core reload"
```

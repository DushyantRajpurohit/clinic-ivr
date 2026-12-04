# Operations

## Daily checks

```bash
docker compose ps
docker compose logs --tail=100 agent
docker compose logs --tail=100 sip
tail -n 20 data/logs/calls-$(date +%Y-%m).jsonl
tail -n 20 data/logs/alerts.log
```

The agent logs a warning for every missing prompt; the deploy script also lists them.

## Call log

One JSON object per call, appended to `data/logs/calls-YYYY-MM.jsonl`:

| Field | Meaning |
|---|---|
| `call_id` | SIP Call-ID (sanitised), useful when talking to Jio. |
| `clinic`, `clinic_name` | Clinic the call reached. `common` for the common line. |
| `did` | Dialled number. |
| `caller` | Caller ID as Jio presented it. |
| `start`, `end`, `duration_s` | Timestamps and line time. |
| `language` | Chosen language code. |
| `keys` | Digits the caller pressed on menus. |
| `outcome` | `transferred`, `voicemail`, `all_busy`, `menu`, `closed`, `unknown`, etc. |
| `transfer_to` | Last staff number tried. |
| `recording_file` | Absolute path to the voicemail WAV. |
| `voicemail_seconds` | Recorded length. |

`transferred` means the caller reached a staff mobile. It does not mean the staff member
answered; that happens after the call leaves LiveKit.

## Alerts

Alerts are sent in the background at the end of the call. Configure them per clinic:

```yaml
alerts:
  email: [reception@example.com]
  on: [missed, voicemail]
```

Calls that never reach a clinic (unknown number, common line) use
`site.alerts.default_emails`. A clinic with an empty `email` list also falls back to the
default list. Email requires `site.alerts.smtp_host` and `SMTP_PASSWORD` in `.env`.

Webhook payload:

```json
{"event": "voicemail", "call": {"call_id": "...", "outcome": "voicemail", "...": "..."}}
```

If `WEBHOOK_SECRET` is set, the request carries
`X-IVR-Signature: sha256=<hmac>` over the exact JSON body.

Every delivery attempt, success or failure, is appended to `data/logs/alerts.log`.
Voicemail email attachments are capped at 15 MB.

## Voicemail and retention

```
data/recordings/<clinic>/<YYYY>/<MM>/<DD>/<HHMMSS>-<caller>-<callid>.wav
```

The `retention` service runs once a day and deletes recordings older than
`site.retention.recordings_days` and `calls-*.jsonl` older than
`site.retention.call_log_days`. It also removes empty date folders.

Run it manually:

```bash
docker compose exec retention python -m clinic_ivr.retention
```

## Common changes

### Add a clinic

Add a block under `clinics`, add its number to the Jio trunk, then deploy. There is no
per-clinic process to start.

### Add or change a staff mobile

Edit that clinic's `staff` list and deploy. The next call uses the new order.

### Change hours or holidays

Edit `hours` / `holidays` and deploy. Hours are evaluated in `site.timezone`.

### Change the menu

Keys are single digits or `*`. Actions:

- `staff` (or the legacy alias `queue`) - try the clinic's staff, then voicemail.
- `voicemail` - go straight to voicemail.
- `info:<name>` - play `custom/<clinic>/<lang>/<name>.wav`, then replay the menu.
- `clinic:<id>` - jump to another clinic's flow, keeping the chosen language.

`default_action` runs after `menu_tries` without a valid key. It cannot be `info:`.

### Change ports or bind addresses

Edit `site`, run `sudo scripts/deploy.sh config/clinics.yaml --restart`, then re-apply the
firewall. Update the Jio side too.

### Redis state

LiveKit keeps SIP trunks and the dispatch rule in Redis. The `redis-data` volume
persists them across restarts, and every deploy reruns `bootstrap` so YAML changes are
applied. `docker compose down -v` erases the volume; the next deploy recreates the
trunks from `build/livekit/trunks.json`.

## Firewall

`build/nftables/clinic-ivr.nft` is generated from `site.admin_cidrs`, `client_cidrs`,
`trunk.sbc_hosts` and `trunk.media_cidrs`. Re-apply after any change:

```bash
sudo scripts/apply-firewall.sh
```

## Troubleshooting

| Symptom | Check |
|---|---|
| No calls at all | `docker compose logs sip`; Jio SBC reachability; `nft list ruleset`; `trunk.sbc_hosts`. |
| Call connects, no audio | `site.server_ip`, `build/livekit/sip.yaml` `listen_ip`/`nat_1_to_1_ip`, RTP ports in the firewall. |
| No DTMF | `build/livekit/trunks.json` has `sip.sendDtmf: "true"`; Jio sends RFC 2833. |
| Agent never joins | `bootstrap` logs; dispatch rule exists; agent logs show `registered worker`. |
| Staff transfer fails | Jio REFER support; outbound trunk address and CLI; `transfer` in call log. If the carrier rejects `tel:` URIs, set `SIP_TRANSFER_URI_TEMPLATE` to its required SIP URI form. |
| Voicemail empty | Caller audio track was not subscribed; check `agent` logs, then `recording.voicemail`. |
| Alerts not arriving | `.env` `SMTP_PASSWORD`; `data/logs/alerts.log`; SMTP host/port; spam folder. |
| Bootstrap says 404/unauthorised | `LIVEKIT_API_KEY`/`SECRET` differ between `.env`, LiveKit and the containers. |

Useful commands:

```bash
docker compose logs -f agent
docker compose logs -f sip
docker compose logs -f livekit
docker compose exec redis redis-cli ping
ss -lunpt | grep -E '5060|7880|7881|10000|50000'
```

## Backup

Back up:

- `config/clinics.yaml`
- `.env` (store encrypted; it holds secrets)
- `prompts/`
- `data/` (recordings and call logs)
- `build/` is reproducible; no need to back it up, but it is harmless.

## Rolling back to Asterisk

The old implementation is under `legacy/asterisk/` and its install scripts are still
there. It is a separate stack; stop this Compose project before running it, and do not run
both on the same SIP port.

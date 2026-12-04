# Server setup

## Hardware

- 8 cores, 16–32 GB RAM. Phase 1 needs a fraction of this; the headroom is for Phase 2's
  on-prem STT/TTS if they run on the same box (they will want a GPU; plan a separate box).
- Two SSDs in RAID 1 (mirror). Easiest: set it up in the Debian/Ubuntu installer
  ("Configure software RAID", md0 for `/`, both disks). Then check with `cat /proc/mdstat`
  and add `mdadm --monitor` email alerts (`/etc/mdadm/mdadm.conf`, `MAILADDR`).
- UPS, with `nut` installed so the server shuts down cleanly before the battery runs out:
  `apt install nut`, set the UPS in `/etc/nut/ups.conf`, and `SHUTDOWNCMD` in `upsmon.conf`.
- Storage for recordings: 8 kHz WAV is about 1 MB per minute.
  For example, 5 clinics × 100 calls a day × 3 minutes × 90 days ≈ 135 GB. Size the SSDs or the NAS for that.

## Network

```
                ┌──────────── voice VLAN (e.g. 20) ───────────── Jio last-mile / router
 server  eno1.20│  10.10.20.5   SIP 5060/udp + RTP 10000-10999/udp, only from Jio
        eno1    │  admin LAN    SSH from admin_cidrs only
        (eno2)  │  Phase 1b: app/API line, behind the firewall, TLS
```

- Put the Jio handoff on its own VLAN. Asterisk binds SIP only on that address (`site.sip_bind_ip`).
- Nothing on the voice VLAN should reach the internet, and nothing on the internet should reach SIP.
- The app/API line for Phase 1b is a separate interface or line. ARI stays bound to
  127.0.0.1 behind a reverse proxy with TLS.
- Mark voice traffic for QoS if your switch honours DSCP: SIP is sent as CS3, RTP as EF.

## Install

1. Debian 12 or Ubuntu 24.04 server, minimal, with SSH. Set a static IP on the voice VLAN.
2. Clone this repo onto the server, e.g. `/opt/clinic-ivr`. Put `config/clinics.yaml` there.
   It contains staff mobile numbers: keep the repo private.
3. `sudo scripts/install-asterisk.sh`. This builds Asterisk 22 LTS from source (about 10 min)
   and installs sox, ffmpeg, nftables, fail2ban and chrony. It creates `/etc/clinic-ivr/secrets.env`
   and sets the time zone to Asia/Kolkata.
4. Fill in `/etc/clinic-ivr/secrets.env` (`sudoedit`).
5. Record prompts (`build/PROMPTS.md` lists every file and suggested wording), then
   `sudo scripts/convert-prompts.sh <folder>`.
6. `sudo scripts/deploy.sh config/clinics.yaml`. It lists any missing prompts.
7. `sudo scripts/apply-firewall.sh`. Confirm from a second SSH session within 60 s.
8. Run the go-live checks at the end of [jio-checklist.md](jio-checklist.md).

## Backups

- `deploy.sh` saves `/etc/asterisk` + `/etc/clinic-ivr` to `/var/backups/clinic-ivr/` on every deploy.
- Recordings and voicemail: rsync to the NAS hourly, e.g. a systemd timer running
  `rsync -a /var/spool/asterisk/recordings/ nas:/clinic-ivr/recordings/`.
  Record to local disk and sync, rather than recording straight onto a NAS mount. A NAS
  outage would then silently stop recordings.
- If the NAS keeps its own copy, its retention must match ours (see compliance.md).

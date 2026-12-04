# Server setup

Tested on Ubuntu 24.04 and Debian 12. The host needs a static address on the voice VLAN.

## 1. Base system

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 nftables ffmpeg git python3 python3-yaml python3-jinja2
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"      # log out and back in
docker compose version
```

The Compose stack uses `network_mode: host` for Redis, LiveKit, SIP and the agent. That is
deliberate: SIP and RTP need the host's real addresses, not Docker NAT. Do not run another
service on ports 5060, 6379, 7880-7881, 8080 or 10000-60000 on this host.

## 2. Get the code and configuration

```bash
sudo mkdir -p /opt/clinic-ivr
sudo chown "$USER" /opt/clinic-ivr
git clone <repo> /opt/clinic-ivr
cd /opt/clinic-ivr
cp config/clinics.example.yaml config/clinics.yaml
$EDITOR config/clinics.yaml
```

Set at least:

- `site.server_ip` to this host's voice-network address.
- `site.admin_cidrs` to the network you SSH from.
- `site.client_cidrs` to the network allowed to reach the LiveKit API/WebRTC ports.
- `trunk.sbc_hosts` to the Jio SBC addresses.
- Each clinic's `did` and staff mobiles.
- `site.alerts.smtp_host` and the clinic alert emails.

## 3. Secrets

```bash
cp .env.example .env
openssl rand -hex 32   # use for LIVEKIT_API_SECRET
$EDITOR .env
chmod 600 .env
```

`.env` holds:

```
LIVEKIT_API_KEY=...
LIVEKIT_API_SECRET=...
JIO_SIP_PASSWORD=...      # only for trunk.auth: register
SMTP_PASSWORD=...
WEBHOOK_SECRET=...
```

Never commit `.env`. It is passed to the containers by Compose; it is not copied into
`build/`.

## 4. Render and check prompts

```bash
python3 generator/render.py config/clinics.yaml
cat build/PROMPTS.md
```

Record the prompts in Hindi and English, then:

```bash
scripts/convert-prompts.sh /path/to/recordings
```

The agent expects `prompts/<path>.wav` at 48 kHz, mono, 16-bit. Missing prompts are
logged and skipped, so callers hear a gap instead of the message. The deploy script
prints a count of missing files.

## 5. Start the stack

```bash
sudo scripts/deploy.sh config/clinics.yaml
```

This creates `data/recordings` and `data/logs`, builds the agent image, starts Redis,
LiveKit, SIP, the one-shot bootstrap and the agent, then starts the retention loop.

Check:

```bash
docker compose ps
docker compose logs -f agent
docker compose logs -f sip
docker compose logs -f livekit
```

The `bootstrap` container should exit 0 after creating or updating the trunks and the
dispatch rule. If it keeps retrying, LiveKit is not reachable on `127.0.0.1:7880`.

## 6. Firewall

```bash
sudo scripts/apply-firewall.sh
```

Open a second SSH session as instructed and confirm with:

```bash
sudo touch /run/clinic-ivr-fw-ok
```

If you do not confirm within 60 seconds the rules are removed automatically. The rules
allow SSH only from `admin_cidrs`, SIP only from the Jio SBCs, RTP only from the SBCs (or
`media_cidrs`), and the LiveKit API/WebRTC ports only from `client_cidrs`.

## 7. First test call

1. Call a clinic DID from a mobile.
2. Check the language menu, welcome and recording notice.
3. Press a menu key; confirm DTMF works.
4. Let it ring the staff mobile; answer on the mobile.
5. Call again, let the queue timeout, leave a voicemail.
6. Check `data/logs/calls-YYYY-MM.jsonl` and the clinic alert mailbox.
7. Check the voicemail WAV under `data/recordings/...`.

If inbound calls do not arrive, work through [jio-checklist.md](jio-checklist.md) before
changing the agent.

## 8. Updating

```bash
cd /opt/clinic-ivr
git pull
$EDITOR config/clinics.yaml
sudo scripts/deploy.sh config/clinics.yaml
```

Use `--restart` only when changing the SIP bind IP/port or LiveKit ports; it stops the
whole stack and drops live calls. A normal deploy rebuilds changed containers, reruns the
trunk bootstrap and restarts only what changed; it does not stop the whole stack.

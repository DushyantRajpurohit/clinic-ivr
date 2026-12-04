# Jio SIP trunk checklist

Ask Jio for these before the first deploy. Most failed installs are missing one of them.

## From Jio

| Item | Why it matters | Where it goes |
|---|---|---|
| SBC signalling IPs (primary and secondary) | The firewall and the inbound trunk accept SIP only from these addresses. | `trunk.sbc_hosts` |
| SBC port and transport (UDP/TCP/TLS) | The SIP service must listen on the same transport/port. | `trunk.sbc_port`, `site.sip_port` |
| Authentication mode | IP whitelist or username/password registration. | `trunk.auth`, `trunk.register.username`, `JIO_SIP_PASSWORD` |
| DID numbers assigned to us | The agent maps the dialled number to a clinic. | `clinics[].did`, `common_line.did` |
| Number format expected on the wire | Some trunks want `+91...`, some want `0...`. | `trunk.number_format` |
| Outbound caller ID allowed | Staff transfers and callbacks must present an allowed CLI. | `trunk.outbound_cli` |
| Media/RTP source networks | If RTP does not come from the signalling SBCs, the firewall needs these. | `trunk.media_cidrs` |
| Concurrent call limit | Sizing and expectations; Jio enforces it, this repository only records it. | `trunk.max_channels` (advisory) |
| **REFER / call transfer support** | Staff transfer uses SIP REFER via `TransferSIPParticipant`. Without it, staff transfer will fail. | no config; confirm with Jio |
| Ringing timeout behaviour | The agent controls its own ring timeout, but the carrier may cut the call earlier. | `ring_seconds`, `queue_timeout` |
| Caller ID format from Jio | The agent logs and emails it; format does not affect routing. | no config |
| Test numbers and a test window | Verify inbound, DTMF, transfer and voicemail. | no config |

## Give Jio

- The server's voice-network IP (`site.server_ip`).
- SIP signalling port (`site.sip_port`, usually 5060).
- RTP UDP range (`site.sip_rtp_port_start` to `site.sip_rtp_port_end`, usually 10000-20000).
- Supported codecs: G.711 A-law and mu-law (PCMA/PCMU) are enough for the IVR. LiveKit
  transcodes internally.
- The public DIDs you will use.

## After Jio confirms

1. Fill `trunk` and the DIDs in `config/clinics.yaml`.
2. Put the Jio password in `.env` only if `trunk.auth: register`.
3. Run `python3 generator/render.py config/clinics.yaml`.
4. Check `build/livekit/trunks.json`: numbers, SBC addresses, auth username.
5. Run `sudo scripts/deploy.sh config/clinics.yaml`; the `bootstrap` service creates the
   inbound trunk, outbound trunk and dispatch rule through the LiveKit API.
6. Apply the firewall: `sudo scripts/apply-firewall.sh`.
7. Make a test call from a mobile that is not on the office network.

## Common Jio-side failures

| Symptom | Likely cause |
|---|---|
| SIP INVITE never arrives | Wrong SBC IPs in the firewall, wrong port/transport, or Jio has not enabled the trunk. |
| 403/407 on inbound | `trunk.auth` mode does not match what Jio configured. |
| One-way audio | RTP blocked, or `site.server_ip` / `nat_1_to_1_ip` is not the address Jio can reach. |
| Call drops after about 30 seconds | Jio's session timer or media timeout; check SDP address and RTP reachability. |
| DTMF does nothing | `sip.sendDtmf` missing from the dispatch rule, or Jio is using SIP INFO instead of RFC 2833. |
| Staff transfer fails | Jio does not allow REFER, or the outbound trunk/CLI is rejected. |
| Caller hears nothing | Missing prompt files; run the deploy prompt check. |

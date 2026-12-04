# Questions for Jio

Ask these before the trunk is commissioned. Each answer goes into `config/clinics.yaml`.

| # | Ask Jio | Why it matters | Set in YAML |
|---|---|---|---|
| 1 | Is authentication by our IP (whitelist) or username/password registration? | Decides how Asterisk talks to the trunk. | `trunk.auth: ip` or `register` (+ `trunk.register.*`, password in `secrets.env`) |
| 2 | Signalling IPs of your SBCs, primary and secondary. Which port and transport (UDP 5060?) | We only accept SIP from these IPs; the second is used for failover. | `trunk.sbc_hosts`, `trunk.sbc_port` |
| 3 | Media (RTP) source IP ranges, if different from the SBC IPs | Lets the firewall lock down RTP too. | `trunk.media_cidrs` |
| 4 | Codec: G.711 A-law (PCMA) confirmed? Is μ-law allowed as a fallback? | Matches our offer; avoids transcoding. | `trunk.codecs` |
| 5 | DTMF as RFC 2833 / RFC 4733 telephone-event, payload type? Not SIP INFO, not in-band. | Menus and the staff "press 1" depend on it. | (fixed: `dtmf_mode=rfc4733`) |
| 6 | **Where is the dialled number:** Request-URI user part, or To header (with a pilot number in the Request-URI)? | This is how the IVR knows which clinic was called. | `trunk.did_source: ruri` or `to` |
| 7 | Number format you send us (e.g. `+911204567890`, `01204567890`, `1204567890`) | Any of these works; we normalise to 10 digits. Just confirm it's consistent. | none |
| 8 | Number format you expect when we dial out (`+91…`, `0…`, or 10 digits) | Staff mobiles are dialled in this format. | `trunk.dial_format` |
| 9 | **Can each of our 6 numbers be sent as caller ID** on outbound calls? In From, P-Asserted-Identity, or both? Format? | Staff see the clinic's own number. If Jio overrides with a pilot number, staff can't tell clinics apart. | `trunk.cli_format` (we send it in both) |
| 10 | Do you need a specific From domain or host? | Some SBCs reject other domains. | `trunk.from_domain` |
| 11 | Do your SBCs answer SIP OPTIONS? | We ping each SBC every 30 s to detect failure. If they don't answer, all calls fail. | `trunk.qualify` (set `false` if not) |
| 12 | **Silence suppression / VAD on the media?** Please confirm it is OFF. | Asterisk drops a voicemail recording after 4 s without any audio packets. | none (must be off) |
| 13 | Concurrent channels on the plan (30?) and what happens when exceeded (busy / 503)? | Ring-all to 4 mobiles uses 5 channels per caller. | `trunk.max_channels` (warning only) |
| 14 | Delivery: dedicated last-mile/MPLS to our site or over the internet? Our public/private IP on that link? | Decides NAT settings and the voice VLAN addressing. | `site.sip_bind_ip`, `site.public_ip`, `site.local_nets` |
| 15 | Failover: if our server is down, can you route the numbers to a fallback (e.g. a mobile)? | Patients still reach someone during an outage. | none (Jio side) |
| 16 | Session timers, re-INVITE handling, max call duration | Avoids calls dropping at fixed times. | none |
| 17 | For the out-of-city clinic: can its local number forward to its Jio number with the original caller ID kept? | Otherwise staff see the forwarding line, not the patient. | `did` of that clinic = its Jio number |

## Before go-live, on a test call to each number

1. `asterisk -rx "pjsip show contacts"`: both Jio SBCs `Avail`.
2. Call each clinic number from a mobile. In `asterisk -rvvv`, check `Dialled number: <right 10 digits>`.
3. Press 1 at the menu. The staff mobile should show **the clinic's number**. Press 1 on it,
   talk, hang up. Check that a recording exists under `/var/spool/asterisk/recordings/<clinic>/`.
4. Call again and don't answer the staff phone. Leave a voicemail. The clinic's email arrives
   with the audio attached.
5. Switch a staff phone off and call. The patient must **not** land in that phone's network
   voicemail.
6. Pull the primary SBC (ask Jio to disable it). Calls should still get out via the secondary.

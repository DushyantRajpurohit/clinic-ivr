#!/usr/bin/env bash
# End-to-end test: the generated IVR plus a fake Jio, both real Asterisk
# processes on loopback, with scripted patients and staff.
#
#   sudo tests/e2e/run-e2e.sh            # needs the asterisk, sox, python3-yaml/jinja2 packages
#
# Everything lives under /var/tmp/ivr-e2e (override with IVR_E2E_DIR). The system's own /etc/asterisk is not touched.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
W="${IVR_E2E_DIR:-/var/tmp/ivr-e2e}"

stop_all() {
  for inst in ivr jio; do
    [ -f "$W/$inst/etc/asterisk.conf" ] && asterisk -C "$W/$inst/etc/asterisk.conf" -rx "core stop now" >/dev/null 2>&1 || true
  done
  pkill -f "asterisk -C $W/" 2>/dev/null || true
}
stop_all
rm -rf "$W"
mkdir -p "$W/bin"

# ---- render the IVR config for the test site
TODAY="$(TZ=Asia/Kolkata date +%F)"
sed -e "s#__W__#$W#g" -e "s#__TODAY__#$TODAY#g" "$REPO/tests/e2e/clinics.test.yaml" > "$W/clinics.yaml"
python3 "$REPO/generator/render.py" "$W/clinics.yaml" --out "$W/build" --secrets /nonexistent
install -m 755 "$REPO/bin/ivr-call-end" "$REPO/bin/ivr-retention" "$W/bin/"

# ---- one directory tree per Asterisk instance
. "$REPO/tests/asterisk-instance.sh"
make_instance "$W/ivr"
make_instance "$W/jio"

# IVR: our generated config over the stock files
cp "$W/build/asterisk/"*.conf "$W/ivr/etc/"
# Placeholder prompts: a short tone per prompt the dialplan plays
while read -r p; do
  [ -n "$p" ] || continue
  mkdir -p "$(dirname "$W/ivr/data/sounds/$p")"
  sox -n -r 8000 -c 1 -b 16 "$W/ivr/data/sounds/$p.wav" synth 0.5 sine 600
done < "$W/build/prompts.txt"

# Test-only dialplan: check the To-header / number parser on tricky inputs
cat >> "$W/ivr/etc/extensions.conf" <<'EOF'

[test-did-parse]
exten => s,1,Set(DID_SRC=<sip:+911204567890@49.44.0.10>\;tag=abc)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 1 ${DID})
 same => n,Set(DID_SRC="Jio" <sip:01204567891@10.0.0.1:5060>)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 2 ${DID})
 same => n,Set(DID_SRC=tel:+911204567892\;phone-context=jio.in)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 3 ${DID})
 same => n,Set(DID_SRC=1204567893)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 4 ${DID})
 same => n,Set(DID_SRC=+911204567894)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 5 ${DID})
 same => n,Set(DID_SRC=123)
 same => n,Gosub(sub-did-parse,s,1)
 same => n,Log(NOTICE,DIDTEST 6 ${DID})
 same => n,Hangup()
EOF

# Fake Jio
cp "$REPO/tests/e2e/fakejio/"*.conf "$W/jio/etc/"
cp "$W/build/asterisk/modules.conf" "$W/build/asterisk/logger.conf" "$W/build/asterisk/http.conf" \
   "$W/build/asterisk/manager.conf" "$W/jio/etc/"
printf '[general]\nrtpstart=20000\nrtpend=20999\n' > "$W/jio/etc/rtp.conf"
printf '[general]\nenable=no\n' > "$W/jio/etc/cdr.conf"
: > "$W/jio/etc/queues.conf"
mkdir -p "$W/jio/data/sounds/custom/test"
sox -n -r 8000 -c 1 -b 16 "$W/jio/data/sounds/custom/test/speech.wav" synth 5 sine 300:900

# ---- webhook receiver + the secret the call-end hook signs with
echo "WEBHOOK_SECRET=e2e-secret" > "$W/build/clinic-ivr/secrets.env"
python3 "$REPO/tests/e2e/webhook_sink.py" 8099 "$W/webhooks.jsonl" e2e-secret &
SINK_PID=$!

# ---- start both
IVR_CONFIG_DIR="$W/build/clinic-ivr" asterisk -C "$W/ivr/etc/asterisk.conf"
asterisk -C "$W/jio/etc/asterisk.conf"
trap 'stop_all; kill $SINK_PID 2>/dev/null || true' EXIT
for inst in ivr jio; do
  for _ in $(seq 1 30); do [ -S "$W/$inst/run/asterisk.ctl" ] && break; sleep 1; done
  timeout 30 asterisk -C "$W/$inst/etc/asterisk.conf" -rx "core waitfullybooted" >/dev/null
done
IVR() { asterisk -C "$W/ivr/etc/asterisk.conf" -rx "$1"; }
# IVR_E2E_SIPLOG=1: write every SIP message to the IVR's full.log
[ "${IVR_E2E_SIPLOG:-}" = 1 ] && IVR "pjsip set logger on" >/dev/null
sleep 3
echo "== IVR endpoints"; IVR "pjsip show contacts" | grep -E "Contact:|jio" || true

IVR "channel originate Local/s@test-did-parse application Wait 1" >/dev/null

# ---- patient calls, all at once (call files, so each gets its own caller ID)
call() {  # call <dialled number> <caller id> <script context>
  local f="$W/jio/spool/$2.call"
  printf 'Channel: PJSIP/%s@ivr\nCallerID: <%s>\nContext: %s\nExtension: s\nPriority: 1\nMaxRetries: 0\nWaitTime: 15\n' \
    "$1" "$2" "$3" > "$f"
  mv "$f" "$W/jio/spool/outgoing/"
}
call 01204567890 9810000001 caller-answered
call +911204567891 9810000002 caller-voicemail
call 1204567892 9810000003 caller-closed
call 1204567893 9810000004 caller-linear
call 01204567890 9810000005 caller-hangup
call 1204567899 9810000006 caller-common
call 1111111111 9810000007 caller-unknown
call 1204567894 9810000008 caller-declined

echo "== waiting for calls to finish"
for _ in $(seq 1 90); do
  sleep 1
  n="$(IVR "core show channels count" | sed -n 's/^\([0-9]*\) active call.*/\1/p')"
  [ "${n:-1}" = "0" ] && [ "$(ls "$W/jio/spool/outgoing" | wc -l)" = "0" ] && break
done
sleep 3   # let the backgrounded call-end hooks finish

# ---- retention: age some files past their limits, keep today's
old_rec="$W/ivr/spool/recordings/alpha/2020/01/01/old.wav"
mkdir -p "$(dirname "$old_rec")" && cp /dev/null "$old_rec" && touch -d '100 days ago' "$old_rec"
old_vm="$W/ivr/spool/voicemail/clinics/beta/INBOX/msg0099.wav"
cp /dev/null "$old_vm" && touch -d '40 days ago' "$old_vm"
echo '{}' > "$W/ivr/log/clinic-ivr/calls-2020-01.jsonl"
IVR_CONFIG_DIR="$W/build/clinic-ivr" "$W/bin/ivr-retention" > "$W/retention.out"

# ---- firewall rules parse
if command -v nft >/dev/null; then nft -c -f "$W/build/nftables/clinic-ivr.nft" && echo ok > "$W/nft.ok" || true; fi

python3 "$REPO/tests/e2e/check.py" "$W"

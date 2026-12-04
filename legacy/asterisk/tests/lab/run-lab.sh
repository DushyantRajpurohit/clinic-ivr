#!/usr/bin/env bash
# Hands-on lab: the real generated IVR plus a lab "Jio" that your softphones
# register to. Stays running and prints each call as it ends. Ctrl+C stops it.
#
#   sudo tests/lab/run-lab.sh          # start (re-renders, re-speaks changed prompts)
#   sudo tests/lab/run-lab.sh stop
#
# Lives in /var/tmp/ivr-lab. See tests/lab/README.md for softphone settings.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
W=/var/tmp/ivr-lab
LAB="$REPO/tests/lab"
PATIENT_PW=lab-patient-1
STAFF_PW=lab-staff-1
. "$REPO/tests/asterisk-instance.sh"
# Optional, git-ignored: DEMO_PASSWORD (required before sharing a tunnel link), TURN_URLS,
# TURN_USERNAME, TURN_CREDENTIAL (audio for testers on other networks), FORCE_RELAY=1.
if [ -f "$LAB/lab.env" ]; then set -a; . "$LAB/lab.env"; set +a; fi

stop_all() {
  pkill -f "demo_server.py $W" 2>/dev/null || true
  for inst in ivr jio; do
    [ -f "$W/$inst/etc/asterisk.conf" ] && asterisk -C "$W/$inst/etc/asterisk.conf" -rx "core stop now" >/dev/null 2>&1 || true
  done
  pkill -f "asterisk -C $W/" 2>/dev/null || true
}
if [ "${1:-}" = selftest ]; then   # place one scripted call into the running lab
  asterisk -C "$W/jio/etc/asterisk.conf" -rx "channel originate Local/1@from-patient extension s@lab-selftest"
  echo "self-test call placed (Sector 14, English, key 1); watch the lab window"
  exit 0
fi
stop_all
[ "${1:-}" = stop ] && { echo "lab stopped"; exit 0; }

# Keep recordings/voicemail/call logs from earlier lab sessions; rebuild the rest.
mkdir -p "$W/keep"
for d in ivr/spool/recordings ivr/spool/voicemail ivr/log/clinic-ivr; do
  [ -d "$W/$d" ] && { mkdir -p "$W/keep/$(dirname "$d")"; rm -rf "$W/keep/$d"; mv "$W/$d" "$W/keep/$d"; }
done
rm -rf "$W/ivr" "$W/jio" "$W/build" "$W/bin"
mkdir -p "$W/bin"

echo "== render lab config"
TODAY="$(TZ=Asia/Kolkata date +%F)"
sed -e "s#__W__#$W#g" -e "s#__TODAY__#$TODAY#g" "$LAB/clinics.lab.yaml" > "$W/clinics.yaml"
python3 "$REPO/generator/render.py" "$W/clinics.yaml" --out "$W/build" --secrets /nonexistent 2>/dev/null
install -m 755 "$REPO/bin/ivr-call-end" "$REPO/bin/ivr-retention" "$W/bin/"

make_instance "$W/ivr"
make_instance "$W/jio"
for d in ivr/spool/recordings ivr/spool/voicemail ivr/log/clinic-ivr; do
  [ -d "$W/keep/$d" ] && { mkdir -p "$W/$(dirname "$d")"; mv "$W/keep/$d" "$W/$d"; }
done

cp "$W/build/asterisk/"*.conf "$W/ivr/etc/"
cp "$LAB/fakejio/extensions.conf" "$W/jio/etc/"
sed -e "s/__PATIENT_PW__/$PATIENT_PW/" -e "s/__STAFF_PW__/$STAFF_PW/" "$LAB/fakejio/pjsip.conf" > "$W/jio/etc/pjsip.conf"
cp "$W/build/asterisk/"{modules,logger,manager}.conf "$W/jio/etc/"
# Browser phones: SIP over WebSocket on :8088 and ICE for WebRTC media (lab Jio only;
# the IVR itself keeps HTTP off, as in production).
printf '[general]\nenabled=yes\nbindaddr=0.0.0.0\nbindport=8088\n' > "$W/jio/etc/http.conf"
# STUN tells the lab Jio its public address, so browsers on other networks (reached through a
# tunnel) know where to send audio, and a TURN relay's permissions match.
printf '[general]\nrtpstart=20000\nrtpend=20999\nicesupport=yes\nstunaddr=stun.l.google.com:19302\n' > "$W/jio/etc/rtp.conf"
printf '[general]\nenable=no\n' > "$W/jio/etc/cdr.conf"
: > "$W/jio/etc/queues.conf"

echo "== speak prompts (cached; first run takes a minute)"
python3 "$LAB/make-prompts.py" "$W/build/prompts.json" "$W/ivr/data/sounds"
printf '{"lab/bot-hello": "Hello, Sector 14 Clinic reception, this is the test desk. You are now connected to a staff member, and this part of the call is being recorded. Say something, then hang up whenever you like."}\n' > "$W/bot.json"
python3 "$LAB/make-prompts.py" "$W/bot.json" "$W/jio/data/sounds" >/dev/null

echo "== start"
IVR_CONFIG_DIR="$W/build/clinic-ivr" asterisk -C "$W/ivr/etc/asterisk.conf"
asterisk -C "$W/jio/etc/asterisk.conf"
wait_booted "$W/ivr/etc/asterisk.conf"
wait_booted "$W/jio/etc/asterisk.conf"
pkill -f "demo_server.py $W" 2>/dev/null || true
python3 "$LAB/demo_server.py" "$W" > "$W/demo-server.log" 2>&1 &
DEMO_PID=$!
trap 'echo; kill $DEMO_PID 2>/dev/null; stop_all; echo "lab stopped"' EXIT

IP="$(ip -4 -o addr show scope global | awk '!/docker|br-/ {split($4,a,"/"); print a[1]; exit}')"
WINPATH="\\\\wsl.localhost\\${WSL_DISTRO_NAME:-Ubuntu-24.04}$(echo "$W/ivr/spool" | tr / \\\\)"
cat <<EOF

=====================================================================
 Clinic IVR lab is running.

 Demo console (phones in the browser, live call view, recordings):
     http://localhost:8080        open in Chrome or Edge, allow the microphone
     Password: $( [ -n "${DEMO_PASSWORD:-}" ] && echo "on (DEMO_PASSWORD in tests/lab/lab.env)" || echo "OFF. Set DEMO_PASSWORD in tests/lab/lab.env before sharing a tunnel link." )
     Audio relay for other networks: $( [ -n "${TURN_URLS:-}" ] && echo "TURN on" || echo "STUN only (add TURN_* to tests/lab/lab.env)" )

 Or use a softphone. Account 1, "patient" (you calling a clinic):
     server / domain : $IP:5070      transport: UDP
     username        : patient
     password        : $PATIENT_PW
 Softphone account 2, "staff" (optional: you as Sector 14's receptionist):
     username        : staff         password: $STAFF_PW   (same server)

 From the patient account, dial:
     1  Sector 14 Clinic    rings your staff account and a bot (bot answers after 10 s)
     2  Indirapuram Clinic  nobody answers: leave a voicemail
     3  Noida 62 Clinic     closed today (holiday): closed message, voicemail
     0  common line         choose a clinic

 Recordings and voicemail (open in Windows Explorer):
     $WINPATH
 Each finished call is printed below. Ctrl+C stops the lab.
=====================================================================

EOF

# Live view: one line per finished call, plus each time a staff phone is rung.
LOG="$W/ivr/log/clinic-ivr/calls-$(date +%Y-%m).jsonl"
mkdir -p "$(dirname "$LOG")" && touch "$LOG"
tail -n0 -qF "$LOG" "$W/jio/log/messages.log" | python3 -u "$LAB/live-view.py"

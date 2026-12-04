#!/usr/bin/env bash
set -euo pipefail

LAB_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$LAB_DIR/.." && pwd)"
LAB_IP="${LAB_IP:-$(hostname -I | awk '{print $1}')}"

if [ -z "$LAB_IP" ]; then
  echo "Could not determine the WSL IP." >&2
  exit 1
fi
for cmd in python3 espeak-ng sox; do
  command -v "$cmd" >/dev/null || {
    echo "Missing $cmd. Install it in WSL first." >&2
    exit 1
  }
done

sed "s/__LAB_IP__/$LAB_IP/g" "$LAB_DIR/clinics.lab.yaml.in" > "$LAB_DIR/clinics.lab.yaml"
sed "s/__LAB_IP__/$LAB_IP/g" "$LAB_DIR/asterisk/pjsip.conf.in" > "$LAB_DIR/asterisk/pjsip.conf"
printf 'LAB_IP=%s\n' "$LAB_IP" > "$LAB_DIR/.env"

python3 "$REPO/generator/render.py" "$LAB_DIR/clinics.lab.yaml" --out "$LAB_DIR/build"
python3 "$LAB_DIR/generate_prompts.py" "$LAB_DIR/build/prompts.json" "$LAB_DIR/prompts"

install -d "$LAB_DIR/asterisk/sounds"
rm -f "$LAB_DIR/asterisk/sounds/staff-answer.wav"
# The lab desk's answer for each clinic's staff line (8 kHz for Asterisk).
python3 - "$LAB_DIR/build/staff-prompts.json" <<'PY'
import json, sys
names = ["Sunrise", "Lotus", "Greenfield", "Riverside", "Hilltop"]
json.dump({f"staff-clinic{i}": f"Transfer successful. {n} Clinic staff desk connected."
           for i, n in enumerate(names, 1)}, open(sys.argv[1], "w"))
PY
python3 "$LAB_DIR/generate_prompts.py" "$LAB_DIR/build/staff-prompts.json" "$LAB_DIR/asterisk/sounds" --rate 8000

install -d "$LAB_DIR/data/recordings" "$LAB_DIR/data/logs"
install -d -m 0777 "$LAB_DIR/data/lab-results"
install -d "$LAB_DIR/data/live"
rm -f "$LAB_DIR"/data/live/*.json
if [ "$(id -u)" = 0 ]; then
  chown -R 10001:10001 "$LAB_DIR/data"
  chown -R 10001:10001 "$LAB_DIR/prompts"
fi

echo
echo "Lab ready at $LAB_IP"
echo "Softphone:"
echo "  Server/domain: $LAB_IP:5062"
echo "  Patient:       1001, 1002 or 1003   Staff: staff"
echo "  Password:      (none: local-only, no-auth endpoint)"
echo "  Dial:          1204567891 .. 1204567895 (Sunrise .. Hilltop Clinic)"
echo
echo "Start:  bash $LAB_DIR/run.sh"
echo "Stop:   bash $LAB_DIR/run.sh down"

#!/usr/bin/env bash
# Render clinics.yaml, build the agent image and (re)start the stack.
#
#   sudo scripts/deploy.sh config/clinics.yaml            # render, build, restart changed services
#   sudo scripts/deploy.sh config/clinics.yaml --restart  # stop everything first (live calls drop)
#   sudo scripts/deploy.sh config/clinics.yaml --dry-run  # render and validate, change nothing
#
# The first run needs .env next to docker-compose.yml (copy .env.example).
set -euo pipefail

CONFIG="${1:?usage: deploy.sh config/clinics.yaml [--restart|--dry-run]}"
MODE="${2:-}"
case "$CONFIG" in
  /*) ;;
  *) CONFIG="$PWD/$CONFIG" ;;
esac
case "$MODE" in
  ""|--restart|--dry-run) ;;
  *) echo "usage: deploy.sh config/clinics.yaml [--restart|--dry-run]" >&2; exit 2 ;;
esac
REPO="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$REPO/build"
cd "$REPO"

[ "$(id -u)" = 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
[ -f "$REPO/.env" ] || { echo "No .env. Copy .env.example to .env and fill it in." >&2; exit 1; }
api_key="$(sed -n 's/^LIVEKIT_API_KEY=//p' "$REPO/.env" | tail -n 1 | tr -d "\r\"'")"
api_secret="$(sed -n 's/^LIVEKIT_API_SECRET=//p' "$REPO/.env" | tail -n 1 | tr -d "\r\"'")"
[ -n "$api_key" ] && [ "${#api_secret}" -ge 32 ] || {
  echo "Set LIVEKIT_API_KEY and a LIVEKIT_API_SECRET of at least 32 characters in .env." >&2
  exit 1
}
if [ "$api_key" = "change-me" ] || [ "${api_secret#change-me}" != "$api_secret" ]; then
  echo "The LiveKit key/secret in .env are still the example placeholders." >&2
  exit 1
fi
if docker compose version >/dev/null 2>&1; then
  DC=(docker compose)
elif command -v docker-compose >/dev/null; then
  DC=(docker-compose)
else
  echo "Docker Compose is not installed." >&2
  exit 1
fi

echo "== render"
python3 "$REPO/generator/render.py" "$CONFIG" --out "$BUILD" --secrets "$REPO/.env"
python3 - "$BUILD/clinic-ivr/clinics.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
print(f"   {len(data['clinics'])} clinics, common line: {'yes' if data.get('common_line') else 'no'}")
PY
api_port="$(python3 - "$CONFIG" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
print((cfg.get("site") or {}).get("api_port", 7880))
PY
)"
trunk_auth="$(python3 - "$CONFIG" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8")) or {}
print((cfg.get("trunk") or {}).get("auth", "ip"))
PY
)"
if [ "$trunk_auth" = register ]; then
  jio_password="$(sed -n 's/^JIO_SIP_PASSWORD=//p' "$REPO/.env" | tail -n 1 | tr -d "\r\"'")"
  [ -n "$jio_password" ] || {
    echo "trunk.auth is register but JIO_SIP_PASSWORD is empty in .env." >&2
    exit 1
  }
fi
export LIVEKIT_API_PORT="$api_port"

echo "== prompts"
missing=0
while read -r p; do
  [ -n "$p" ] || continue
  if [ ! -f "$REPO/prompts/$p.wav" ]; then
    missing=$((missing + 1))
    [ "$missing" -le 15 ] && echo "   missing: prompts/$p.wav"
  fi
done < "$BUILD/prompts.txt"
if [ "$missing" -gt 0 ]; then
  echo "   $missing prompt(s) missing: callers will hear silence there. See build/PROMPTS.md."
else
  echo "   all $(grep -c . "$BUILD/prompts.txt") prompts present"
fi

echo "== layout"
install -d -m 750 -o 10001 -g 10001 "$REPO/data/recordings" "$REPO/data/logs"
install -d -m 755 "$REPO/data"

if [ "$MODE" = --dry-run ]; then
  "${DC[@]}" config -q
  echo "dry run: rendered and validated; nothing started"
  exit 0
fi

echo "== compose"
"${DC[@]}" config -q
if [ "$MODE" = --restart ]; then
  echo "   stopping the old stack: live calls will drop"
  "${DC[@]}" down
fi
"${DC[@]}" build
"${DC[@]}" up -d --remove-orphans redis livekit sip
echo "== trunks"
"${DC[@]}" run --rm bootstrap
"${DC[@]}" up -d --remove-orphans

echo "== status"
"${DC[@]}" ps
echo
echo "Watch the agent:   ${DC[*]} logs -f agent"
echo "Apply firewall:    sudo scripts/apply-firewall.sh"

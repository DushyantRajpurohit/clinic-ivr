#!/usr/bin/env bash
set -euo pipefail

LAB_DIR="$(cd "$(dirname "$0")" && pwd)"
DC=(docker compose -f "$LAB_DIR/docker-compose.yml")

if [ "${1:-}" = down ]; then
  pkill -f "$LAB_DIR/console/server.py" 2>/dev/null || true
  "${DC[@]}" down
  exit 0
fi

bash "$LAB_DIR/setup.sh"
"${DC[@]}" up -d --build
"${DC[@]}" ps

# Lab console (browser phones + live call view) on http://localhost:8090
pkill -f "$LAB_DIR/console/server.py" 2>/dev/null || true
nohup python3 "$LAB_DIR/console/server.py" > "$LAB_DIR/data/console.log" 2>&1 &
echo
echo "Console: http://localhost:8090 (open it in Chrome on Windows)"
echo "Dial 1204567891..1204567895 (Sunrise..Hilltop Clinic) from the softphone."
echo "Automated Phase 1 test: python3 $LAB_DIR/phase1_test.py"
echo "Logs: docker compose -f $LAB_DIR/docker-compose.yml logs -f agent asterisk"

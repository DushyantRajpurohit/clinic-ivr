#!/usr/bin/env bash
# Load the generated nftables rules, with an automatic rollback.
#
#   sudo scripts/apply-firewall.sh [build/nftables/clinic-ivr.nft]
#
# After loading you have 60 seconds to confirm from a NEW SSH session. If the
# rules locked you out you can't confirm, and they are removed automatically.
set -euo pipefail

RULES="${1:-$(cd "$(dirname "$0")/.." && pwd)/build/nftables/clinic-ivr.nft}"
[ "$(id -u)" = 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
[ -f "$RULES" ] || { echo "No $RULES. Run scripts/deploy.sh first." >&2; exit 1; }

nft -c -f "$RULES"   # syntax check
nft list ruleset > /root/nft-before-clinic-ivr.conf

# Rollback timer, armed before the rules go in. Detach it so it survives an
# SSH/shell hangup; otherwise a dropped session would leave the rules in place.
rollback='sleep 60
if [ ! -f /run/clinic-ivr-fw-ok ]; then
  nft delete table inet clinic_ivr 2>/dev/null || true
  logger -t clinic-ivr "firewall not confirmed within 60s: rolled back"
fi'
if command -v setsid >/dev/null 2>&1; then
  setsid bash -c "$rollback" </dev/null >/dev/null 2>&1 &
else
  nohup bash -c "$rollback" </dev/null >/dev/null 2>&1 &
fi
rm -f /run/clinic-ivr-fw-ok
nft -f "$RULES"

echo "Rules loaded. Open a NEW SSH session to this server now."
echo "If it works, run in it:   sudo touch /run/clinic-ivr-fw-ok"
echo "Otherwise do nothing: the rules are removed in 60 seconds."
for _ in $(seq 1 60); do
  [ -f /run/clinic-ivr-fw-ok ] && break
  sleep 1
done
if [ -f /run/clinic-ivr-fw-ok ]; then
  install -m 644 "$RULES" /etc/nftables.d-clinic-ivr.nft
  grep -q 'nftables.d-clinic-ivr.nft' /etc/nftables.conf || echo 'include "/etc/nftables.d-clinic-ivr.nft"' >> /etc/nftables.conf
  systemctl enable nftables >/dev/null
  echo "Confirmed. Rules saved and loaded at boot."
else
  echo "Not confirmed: rolled back."
  exit 1
fi

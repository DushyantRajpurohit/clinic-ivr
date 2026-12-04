#!/usr/bin/env bash
# Build and install Asterisk from source, plus everything clinic-ivr needs.
# Tested target: Debian 12 or Ubuntu 24.04 LTS server, fresh install.
#
#   sudo ASTERISK_MAJOR=22 scripts/install-asterisk.sh
#
# Why source and not apt: Debian 12 has no Asterisk package and Ubuntu's is
# 20.6, which lacks chan_websocket (Phase 2's AI voice agent needs 22.5+).
# 22 is the mature LTS; 24 LTS exists (24.0.0) and is a one-variable switch
# once it has had a few point releases.
set -euo pipefail

ASTERISK_MAJOR="${ASTERISK_MAJOR:-22}"
BASE=https://downloads.asterisk.org/pub/telephony/asterisk
SRC=/usr/src

[ "$(id -u)" = 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
. /etc/os-release
case "$ID-$VERSION_ID" in
  debian-12|ubuntu-24.04) ;;
  *) echo "warning: untested OS ($PRETTY_NAME); continuing in 5s"; sleep 5 ;;
esac

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q build-essential wget ca-certificates pkg-config bzip2 patch \
  libedit-dev libjansson-dev libxml2-dev uuid-dev libsqlite3-dev libssl-dev libsrtp2-dev \
  libcurl4-openssl-dev libncurses-dev \
  python3 python3-yaml python3-jinja2 sox ffmpeg nftables chrony fail2ban logrotate

echo "== time zone (call logs, opening hours and recordings use local time)"
timedatectl set-timezone Asia/Kolkata

echo "== download Asterisk $ASTERISK_MAJOR"
cd "$SRC"
wget -q -O "asterisk-$ASTERISK_MAJOR-current.tar.gz" "$BASE/asterisk-$ASTERISK_MAJOR-current.tar.gz"
wget -q -O "asterisk-$ASTERISK_MAJOR-current.sha256" "$BASE/asterisk-$ASTERISK_MAJOR-current.sha256"
want="$(awk '{print $1; exit}' "asterisk-$ASTERISK_MAJOR-current.sha256")"
have="$(sha256sum "asterisk-$ASTERISK_MAJOR-current.tar.gz" | awk '{print $1}')"
[ -n "$want" ] && [ "$want" = "$have" ] || { echo "checksum mismatch: $have != $want" >&2; exit 1; }
dir="$(tar -tzf "asterisk-$ASTERISK_MAJOR-current.tar.gz" | head -1 | cut -d/ -f1)"
rm -rf "$dir"
tar -xzf "asterisk-$ASTERISK_MAJOR-current.tar.gz"
cd "$dir"
echo "   building $dir"

echo "== build"
./configure --with-jansson-bundled --with-pjproject-bundled >/tmp/asterisk-configure.log
make menuselect.makeopts
# Portable binary; English core sounds as WAV (beep, digits); music on hold.
menuselect/menuselect \
  --disable BUILD_NATIVE \
  --enable CORE-SOUNDS-EN-WAV --enable MOH-OPSOUND-WAV --enable EXTRA-SOUNDS-EN-WAV \
  --disable CORE-SOUNDS-EN-GSM --disable MOH-OPSOUND-GSM \
  menuselect.makeopts
# Unused channel drivers are switched off at runtime in modules.conf instead,
# so this script doesn't break when a release drops one of them.
make -j"$(nproc)" >/tmp/asterisk-make.log
make install >/tmp/asterisk-install.log
make samples >/dev/null      # stock defaults for files clinic-ivr doesn't generate
make config >/dev/null       # systemd unit
make install-logrotate >/dev/null
ldconfig

echo "== run as an unprivileged user"
id asterisk >/dev/null 2>&1 || useradd --system --home-dir /var/lib/asterisk --shell /usr/sbin/nologin asterisk
sed -i 's/^;*runuser *=.*/runuser = asterisk/; s/^;*rungroup *=.*/rungroup = asterisk/' /etc/asterisk/asterisk.conf
grep -q '^runuser' /etc/asterisk/asterisk.conf || printf '[options]\nrunuser = asterisk\nrungroup = asterisk\n' >> /etc/asterisk/asterisk.conf
# Always send audio (silence) while a caller waits or records voicemail, so
# Jio's SBC never sees a one-way-dead media stream and drops the call.
sed -i 's/^;*transmit_silence *=.*/transmit_silence = yes/' /etc/asterisk/asterisk.conf
grep -q '^transmit_silence' /etc/asterisk/asterisk.conf || sed -i 's/^\[options\]/[options]\ntransmit_silence = yes/' /etc/asterisk/asterisk.conf
chown -R asterisk:asterisk /var/lib/asterisk /var/log/asterisk /var/spool/asterisk /var/run/asterisk /etc/asterisk
mkdir -p /etc/clinic-ivr /var/log/clinic-ivr /var/lib/asterisk/sounds/custom
chown root:asterisk /etc/clinic-ivr && chmod 750 /etc/clinic-ivr
chown asterisk:asterisk /var/log/clinic-ivr /var/lib/asterisk/sounds/custom

if [ ! -f /etc/clinic-ivr/secrets.env ]; then
  cat > /etc/clinic-ivr/secrets.env <<'EOF'
# clinic-ivr secrets. root:asterisk 640. Never commit this file.
# Only if Jio gives you a SIP username/password (trunk.auth: register)
JIO_SIP_PASSWORD=
# SMTP password for missed-call / voicemail emails
SMTP_PASSWORD=
# Shared secret for signing webhook calls (X-IVR-Signature: sha256=...)
WEBHOOK_SECRET=
EOF
  chown root:asterisk /etc/clinic-ivr/secrets.env && chmod 640 /etc/clinic-ivr/secrets.env
fi

echo "== fail2ban for SIP scanners (belt and braces: the firewall already limits SIP to Jio)"
cat > /etc/fail2ban/jail.d/asterisk.local <<'EOF'
[asterisk]
enabled  = true
backend  = auto
logpath  = /var/log/asterisk/security.log
maxretry = 5
bantime  = 1d
EOF
systemctl restart fail2ban || true

systemctl enable asterisk >/dev/null
echo
echo "Installed $(/usr/sbin/asterisk -V). Next:"
echo "  1. fill in /etc/clinic-ivr/secrets.env"
echo "  2. sudo scripts/deploy.sh config/clinics.yaml"
echo "  3. sudo scripts/apply-firewall.sh"

# Shared by tests/e2e/run-e2e.sh and tests/lab/run-lab.sh (source it, don't run it).
# make_instance <dir>: a self-contained Asterisk tree under <dir>, using the
# system's modules and sounds but its own config, spool, logs and sockets.

ast_moddir() {
  local d
  d="$(sed -n 's/^astmoddir *=> *//p' /etc/asterisk/asterisk.conf 2>/dev/null || true)"
  echo "${d:-/usr/lib/asterisk/modules}"
}

make_instance() {
  local d="$1" data=/usr/share/asterisk f
  mkdir -p "$d"/{etc,spool/outgoing,log/cdr-csv,run,lib/keys,db,cache,data/sounds/custom}
  cp -r /etc/asterisk/. "$d/etc/"
  for f in "$data"/*; do [ "$(basename "$f")" = sounds ] || ln -sfn "$f" "$d/data/"; done
  for f in "$data"/sounds/*; do [ "$(basename "$f")" = custom ] || ln -sfn "$f" "$d/data/sounds/"; done
  cat > "$d/etc/asterisk.conf" <<EOF
[directories]
astetcdir => $d/etc
astmoddir => $(ast_moddir)
astvarlibdir => $d/lib
astdbdir => $d/db
astkeydir => $d/lib
astdatadir => $d/data
astagidir => $data/agi-bin
astspooldir => $d/spool
astrundir => $d/run
astlogdir => $d/log
astsbindir => /usr/sbin
astcachedir => $d/cache
[options]
verbose = 3
; Like a real phone/SBC: keep sending (silent) audio while waiting or recording.
transmit_silence = yes
EOF
}

wait_booted() {  # wait_booted <asterisk.conf>
  local conf="$1" run
  run="$(dirname "$(dirname "$conf")")/run/asterisk.ctl"
  for _ in $(seq 1 30); do [ -S "$run" ] && break; sleep 1; done
  timeout 30 asterisk -C "$conf" -rx "core waitfullybooted" >/dev/null
}

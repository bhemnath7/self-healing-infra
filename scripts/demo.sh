#!/usr/bin/env bash
# Simulates failures and measures recovery. Run without arguments for help.
set -euo pipefail
cd "$(dirname "$0")/.."

SITE=http://localhost:8080
PROM=http://localhost:9090

# Seconds since boot. Unlike the date, this cannot jump when the clock is corrected.
uptime_s() { cut -d' ' -f1 /proc/uptime; }
now()      { local t; t=$(uptime_s); echo "${t%.*}"; }

node()    { docker compose exec -T web-node "$@" </dev/null; }
site_up() { [ "$(curl -s -o /dev/null -m 2 -w '%{http_code}' "$SITE" || true)" = 200 ]; }
alerts()  { curl -s -m 5 "$PROM/api/v1/alerts" | python3 -c '
import json, sys
for a in json.load(sys.stdin)["data"]["alerts"]:
    print("  {}: {}".format(a["labels"]["alertname"], a["state"]))'; }

wait_for_site() { # timeout in seconds
  local end=$(($(now) + $1))
  until site_up; do
    [ "$(now)" -lt "$end" ] || return 1
    sleep 0.2
  done
}

wait_until_quiet() { # no active alerts, then let the cooldown pass
  local end=$(($(now) + 90))
  while [ -n "$(alerts)" ]; do
    [ "$(now)" -lt "$end" ] || { echo "Alerts are still active:" >&2; alerts >&2; return 1; }
    sleep 2
  done
  sleep 35
}

status() {
  if site_up; then echo "Website: UP"; else echo "Website: DOWN"; fi
  echo "Active alerts:"; local active; active=$(alerts); echo "${active:-  none}"
  echo "Latest recovery events:"; tail -n "${1:-8}" logs/recovery.log 2>/dev/null || echo "  none"
}

measure() {
  local runs=${1:-1} i start seconds
  mkdir -p logs
  for i in $(seq "$runs"); do
    [ "$i" -eq 1 ] || wait_until_quiet
    site_up || { echo "The website must be up before measuring." >&2; exit 1; }
    start=$(uptime_s)
    node service nginx stop >/dev/null
    if site_up; then echo "NGINX did not stop." >&2; exit 1; fi
    wait_for_site 120 || { echo "Run $i: not recovered within 120s" >&2; exit 1; }
    seconds=$(python3 -c "print(round($(uptime_s) - $start, 1))")
    echo "Run $i: website recovered in ${seconds}s"
    echo "$(date -Is),$seconds" >> logs/recovery_times.csv
  done
}

case "${1:-help}" in
  status)  status "${2:-8}" ;;
  stop)    node service nginx stop; echo "NGINX stopped. Recovery should start by itself." ;;
  hang)    node bash -c 'kill -STOP $(pgrep -x nginx)'; echo "NGINX frozen: running, but not answering." ;;
  break)   node bash -c 'echo "invalid_directive on;" > /etc/nginx/conf.d/broken.conf'
           node service nginx stop; echo "NGINX stopped with a broken configuration. Recovery will fail and escalate." ;;
  repair)  node rm -f /etc/nginx/conf.d/broken.conf
           node service nginx start; echo "Configuration repaired and NGINX started by hand." ;;
  cpu)     docker compose exec -d web-node bash -c 'for i in $(seq $(nproc)); do timeout 130 sh -c "while :; do :; done" & done; wait'
           echo "CPU load started for 130 seconds." ;;
  measure) measure "${2:-1}" ;;
  *) cat <<'H'
Usage: scripts/demo.sh <command>
  status [n]   Website state, active alerts and the last n log events
  stop         Stop NGINX (recovers automatically)
  hang         Freeze NGINX so it runs but does not answer (recovers automatically)
  break        Break the NGINX configuration (recovery fails and escalates)
  repair       Undo "break" by hand
  cpu          Create high CPU load (diagnostics only)
  measure [n]  Stop NGINX n times and time each recovery
H
  ;;
esac

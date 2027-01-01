#!/usr/bin/env bash
# Runs every automated check. The running project is not affected.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -s .env ] || { echo "Run scripts/setup.sh first." >&2; exit 1; }
. ./.env
logs=$(mktemp -d); trap 'rm -rf "$logs"' EXIT
prometheus=prom/prometheus:v3.17.0
alertmanager=prom/alertmanager:v0.35.1

unit_tests() {
  docker build -q --target test --build-arg HOST_UID="$HOST_UID" --build-arg HOST_GID="$HOST_GID" -t shi-webhook-test webhook &&
  docker run --rm shi-webhook-test
}
prometheus_config() { docker run --rm --entrypoint promtool -v ./prometheus:/etc/prometheus:ro "$prometheus" check config /etc/prometheus/prometheus.yml; }
alert_rules()       { docker run --rm --entrypoint promtool -v ./prometheus:/p:ro "$prometheus" test rules /p/tests/alerts_test.yml; }
alertmanager_config() {
  docker run --rm --entrypoint amtool -u "$HOST_UID" -v ./alertmanager:/a:ro \
    -v ./secrets/webhook_token:/run/secrets/webhook_token:ro "$alertmanager" check-config /a/alertmanager.yml
}
compose_config() { docker compose config -q; }
playbook_syntax() {
  docker compose run --rm --no-deps -T webhook ansible-playbook --syntax-check \
    /ansible/playbooks/recover_nginx.yml /ansible/playbooks/collect_diagnostics.yml </dev/null
}

checks=(unit_tests prometheus_config alert_rules alertmanager_config compose_config playbook_syntax)
declare -A pids
for check in "${checks[@]}"; do "$check" >"$logs/$check" 2>&1 & pids[$check]=$!; done
failed=0
for check in "${checks[@]}"; do
  if wait "${pids[$check]}"; then echo "PASS  $check"; else echo "FAIL  $check"; cat "$logs/$check"; failed=1; fi
done
exit "$failed"

#!/usr/bin/env bash
# Creates the local secrets and settings. Safe to run again: existing files are kept.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

for tool in docker openssl ssh-keygen; do
  command -v "$tool" >/dev/null || { echo "Missing required tool: $tool" >&2; exit 1; }
done
if [ "$(id -u)" -eq 0 ]; then
  echo "Run this as your normal user, not root." >&2; exit 1
fi

mkdir -p secrets logs
[ -s secrets/webhook_token ]     || openssl rand -hex 32 | tr -d '\n' > secrets/webhook_token
[ -s secrets/ansible_key ]       || ssh-keygen -q -t ed25519 -N '' -C ansible-healer -f secrets/ansible_key
[ -s secrets/web_node_host_key ] || ssh-keygen -q -t ed25519 -N '' -C web-node -f secrets/web_node_host_key
# Pin the server's identity so Ansible only connects to the real web-node.
printf 'web-node %s\n' "$(cut -d' ' -f1,2 secrets/web_node_host_key.pub)" > secrets/known_hosts
printf 'HOST_UID=%s\nHOST_GID=%s\n' "$(id -u)" "$(id -g)" > .env

echo "Setup complete. Start the project with: docker compose up -d --build"

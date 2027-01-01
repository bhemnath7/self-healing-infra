#!/bin/bash
# sshd is the container's main process, so stopping NGINX does not stop the
# container. That leaves Ansible a live server to repair.
set -euo pipefail

# Forced "restrict" disables port forwarding, agent forwarding and terminals.
install -d -o healer -g healer -m 0700 /home/healer/.ssh
{ printf 'restrict '; cat /run/secrets/ansible_public_key; } > /home/healer/.ssh/authorized_keys
chown healer:healer /home/healer/.ssh/authorized_keys
chmod 0600 /home/healer/.ssh/authorized_keys

# A broken NGINX config must not prevent SSH from starting.
service nginx start || echo "WARNING: NGINX failed to start" >&2

exec /usr/sbin/sshd -D -e

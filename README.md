# Automated Self-Healing Infrastructure

A small, local system that notices when a web server fails and repairs it without human help. Prometheus detects the failure, Alertmanager sends an alert, and a secured Python webhook runs an Ansible playbook that restores NGINX. Prometheus then confirms that the site is really back.

![Architecture](docs/architecture.svg)

## Results

| Test | Result |
|---|---|
| NGINX stopped (5 runs) | Recovered automatically every time. Median 39.5 s, range 38.8 to 50.0 s |
| NGINX frozen | Recovered on the first attempt after the playbook was improved |
| NGINX configuration broken | Three attempts failed, then escalated. Repeat alerts were ignored until a manual repair |
| High CPU usage | Alert fired and the busiest processes were recorded. Nothing was restarted |
| Blackbox Exporter stopped | MonitoringComponentDown fired, with no false NginxDown alert |
| Missing or wrong webhook token | Rejected with HTTP 401 |
| SSH as root, without a key, or to an unknown host | Refused |
| Automated checks | All passed: 25 webhook unit tests, alert rule tests and configuration checks |

Recovery time runs from the stop command until the website answers again. The five runs took 45.5, 50.0, 39.2, 38.8 and 39.5 seconds on an Intel i3 laptop. Most of that is detection, including the deliberate 15-second wait that avoids reacting to a brief glitch. Ansible takes about 10 to 15 seconds.

![Five outages and recoveries in Prometheus](docs/screenshots/05-nginx-recovery-graph.png)

More evidence: [screenshots](docs/screenshots), [sample recovery log](docs/sample-recovery-log.txt) and the [two-page report](docs/report.pdf).

## How it works

1. Blackbox Exporter requests the NGINX page every 5 seconds, as a visitor would.
2. If the page fails for 15 seconds, Prometheus fires the `NginxDown` alert.
3. Alertmanager groups the alert and posts it to the webhook with a secret token.
4. The webhook checks the token, the payload, and whether this alert is allowed to trigger anything.
5. Ansible connects to the server over SSH, checks the NGINX configuration, and starts NGINX. If NGINX is frozen, it clears the stuck processes first.
6. The webhook waits for a new successful check in Prometheus before it logs `RECOVERED`.

If three attempts fail, the webhook logs `ESCALATED` and stops trying. It starts again once the alert resolves, or after 30 minutes.

High CPU usage is handled differently. Restarting a service rarely fixes it, so the webhook only records what is using the CPU.

| Component | Purpose |
|---|---|
| `web-node` | Ubuntu container with NGINX and SSH; the server being repaired |
| Blackbox Exporter | Checks the web page |
| Node Exporter | Reports CPU usage |
| Prometheus | Stores metrics and evaluates alert rules |
| Alertmanager | Groups alerts and sends them to the webhook |
| `webhook` | Validates alerts, runs Ansible, verifies and logs recovery |

## Requirements

- Linux, or Windows 11 with WSL 2 and Docker Desktop
- Docker with Docker Compose, plus `openssl`, `ssh-keygen`, `curl` and `python3`
- 8 GB of RAM and about 5 GB of free disk space

On Windows, keep the project inside the Linux file system (for example, `~/self-healing-infra`). SSH rejects private keys stored in Windows folders.

## Quick start

```bash
git clone https://github.com/bhemnath7/self-healing-infra.git
cd self-healing-infra
./scripts/setup.sh              # creates SSH keys, the webhook token and .env
docker compose up -d --build
./scripts/demo.sh status
```

| Page | Address |
|---|---|
| Website | http://localhost:8080 |
| Prometheus | http://localhost:9090 |
| Alertmanager | http://localhost:9093 |

Stop everything with `docker compose down`. Add `-v` to delete the stored metrics as well.

## Demonstrations

| Command | What should happen |
|---|---|
| `./scripts/demo.sh stop` | NGINX stops and is restored automatically |
| `./scripts/demo.sh hang` | NGINX freezes and is restored automatically |
| `./scripts/demo.sh break` | Recovery fails three times and escalates |
| `./scripts/demo.sh repair` | Repairs the broken configuration by hand |
| `./scripts/demo.sh cpu` | High CPU alert; diagnostics are saved |
| `./scripts/demo.sh measure 5` | Stops NGINX five times and times each recovery |
| `./scripts/demo.sh status` | Shows the website state, alerts and recent events |

Watch events live with `tail -f logs/recovery.log`. The full Ansible output of every attempt is in `logs/ansible/`.

After a recovery, wait for the alert to resolve and the 30-second cooldown to pass before you start the next demonstration.

## Tests

```bash
./scripts/test.sh
```

This runs the webhook unit tests and the alert rule tests, and validates the Prometheus, Alertmanager, Compose and Ansible files.

## Security

- **Secrets:** generated locally, readable only by you, and ignored by Git.
- **Webhook access:** requires a bearer token, and its port is not published to the host.
- **Input:** the size and structure of each request are checked. Alert text never reaches Ansible or a shell; each permitted alert maps to one fixed playbook.
- **SSH:** keys only, no root login, no forwarding, and the server's identity is pinned.
- **Containers:** every container except `web-node` runs as a normal user with a read-only file system and no Linux capabilities. Nothing has access to the Docker socket.
- **Web pages:** ports are open on `localhost` only.

## Limitations

- Everything runs on one computer. If Docker stops, so does recovery.
- Nothing repairs the monitoring components. `MonitoringComponentDown` reports their failure, and Docker restarts containers that crash.
- Cooldown and escalation state is kept in memory and is lost when the webhook restarts.
- An escalation is written to the log and stays visible in Alertmanager. No email or chat message is sent.
- Traffic between containers uses HTTP. A multi-server deployment would need TLS.
- `web-node` runs its SSH server as root, as SSH servers do, and the Ansible user has full `sudo` rights there. Its Linux capabilities are reduced, and port 22 is not published to the host.
- On WSL, CPU usage covers the whole virtual machine.

## Troubleshooting

| Problem | Solution |
|---|---|
| `Run scripts/setup.sh first` | Run `./scripts/setup.sh`, then start the project again |
| Recovery does not start | Check `./scripts/demo.sh status` and `docker compose logs webhook alertmanager` |
| Log shows `IGNORED_COOLDOWN` | Wait; Alertmanager sends the alert again after about a minute |
| Log shows `IGNORED_ESCALATED` | Repair NGINX by hand (`./scripts/demo.sh repair`); the hold then clears |
| Prometheus logs `out-of-order samples` on Windows | The Windows clock is wrong. Use Settings > Time & language > Date & time > Sync now |

## Project structure

```text
├── docker-compose.yml
├── alertmanager/     alert routing
├── ansible/          inventory and playbooks
├── blackbox/         web page check
├── docs/             diagram, report and screenshots
├── prometheus/       scraping, alert rules and rule tests
├── scripts/          setup, demonstrations and tests
├── web-node/         NGINX and SSH server image
└── webhook/          Python receiver and unit tests
```

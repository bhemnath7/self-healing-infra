import sys

import pytest

from app import recovery
from app.recovery import AnsibleRunner, RecoveryManager
from app.server import create_app

TOKEN = "t" * 64
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NGINX = ("NginxDown", "http://web-node/")


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def make_manager(results=(True,), verified=True):
    """A manager whose playbook returns each result in turn, repeating the last."""
    calls = []

    def run(playbook, run_id):
        calls.append(playbook)
        result = results[min(len(calls), len(results)) - 1]
        if isinstance(result, Exception):
            raise result
        return result, "ok" if result else "failed"

    manager = RecoveryManager(run, lambda probe, since: verified, retry_delay=0, clock=Clock())
    manager.calls = calls
    return manager


def payload(name=NGINX[0], instance=NGINX[1], status="firing"):
    return {"version": "4", "alerts": [{"status": status, "labels": {"alertname": name, "instance": instance}}]}


@pytest.fixture
def manager():
    return make_manager()


@pytest.fixture
def client(manager):
    return create_app(TOKEN, manager).test_client()


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN},
                                     {"Authorization": "Bearer \u00e9"}])
def test_rejects_bad_credentials(client, manager, headers):
    assert client.post("/alerts", json=payload(), headers=headers).status_code == 401
    assert manager.jobs.empty()


def test_rejects_short_token():
    with pytest.raises(RuntimeError):
        create_app("short", make_manager())


def test_accepts_valid_alert(client, manager):
    response = client.post("/alerts", json=payload(), headers=AUTH)
    assert (response.status_code, response.json["decisions"]) == (202, ["ACCEPTED"])
    assert manager.jobs.get_nowait() == "NginxDown"


@pytest.mark.parametrize("body", [
    [], {}, {"version": "3", "alerts": []}, {"version": "4", "alerts": []},
    {"version": "4", "alerts": ["x"]},
    {"version": "4", "alerts": [{"status": "odd", "labels": {}}]},
    {"version": "4", "alerts": [{"status": "firing", "labels": None}]},
    {"version": "4", "alerts": [{"status": "firing", "labels": {"alertname": ["a"], "instance": "b"}}]},
    {"version": "4", "alerts": payload()["alerts"] * 21},
])
def test_rejects_malformed_payloads(client, manager, body):
    assert client.post("/alerts", json=body, headers=AUTH).status_code == 400
    assert manager.jobs.empty()


def test_rejects_wrong_type_bad_json_and_large_body(client):
    assert client.post("/alerts", data="x", headers=AUTH).status_code == 415
    assert client.post("/alerts", data="{", content_type="application/json", headers=AUTH).status_code == 400
    assert client.post("/alerts", data="x" * 70000, content_type="application/json", headers=AUTH).status_code == 413


@pytest.mark.parametrize("name,instance", [("Other", NGINX[1]), ("NginxDown", "http://evil/"), ("; rm -rf /", "x")])
def test_ignores_alerts_outside_allowlist(client, manager, name, instance):
    response = client.post("/alerts", json=payload(name, instance), headers=AUTH)
    assert response.json["decisions"] == ["IGNORED_NOT_ALLOWED"]
    assert manager.jobs.empty()


def test_duplicate_then_cooldown_then_accepted(manager):
    assert manager.firing(*NGINX) == "ACCEPTED"
    assert manager.firing(*NGINX) == "IGNORED_DUPLICATE"
    manager.process("NginxDown")
    assert manager.calls == ["recover_nginx.yml"]
    assert manager.firing(*NGINX) == "IGNORED_COOLDOWN"
    manager.clock.now += 31
    assert manager.firing(*NGINX) == "ACCEPTED"


def test_retries_until_success():
    manager = make_manager([False, RuntimeError("boom"), True])
    manager.firing(*NGINX)
    manager.process("NginxDown")
    assert len(manager.calls) == 3
    assert manager.states["NginxDown"].escalated_until == 0


@pytest.mark.parametrize("results,verified", [([False], True), ([True], False)])
def test_escalates_after_three_attempts_until_resolved(results, verified):
    manager = make_manager(results, verified)
    manager.firing(*NGINX)
    manager.process("NginxDown")
    assert len(manager.calls) == 3
    manager.clock.now += 600
    assert manager.firing(*NGINX) == "IGNORED_ESCALATED"
    manager.resolved(*NGINX)
    assert manager.firing(*NGINX) == "ACCEPTED"


def test_alert_resolving_during_failed_recovery_does_not_block_next_incident():
    manager = make_manager([False])
    manager.firing(*NGINX)
    manager.resolved(*NGINX)
    manager.process("NginxDown")
    manager.clock.now += 31
    assert manager.firing(*NGINX) == "ACCEPTED"


def test_ansible_runner_times_out(tmp_path, monkeypatch):
    real_popen = recovery.subprocess.Popen
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    monkeypatch.setattr(recovery.subprocess, "Popen", lambda command, **kw: real_popen(sleeper, **kw))
    succeeded, reason = AnsibleRunner(log_dir=tmp_path, timeout=0.5)("x.yml", "run")
    assert not succeeded and "timed out" in reason

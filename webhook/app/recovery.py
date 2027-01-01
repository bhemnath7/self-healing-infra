"""Decides whether an alert may trigger recovery, runs it and verifies it."""

import json
import logging
import os
import queue
import signal
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("recovery")


@dataclass(frozen=True)
class Action:
    playbook: str
    instance: str  # the only alert instance this action accepts
    success_event: str
    max_attempts: int = 3
    cooldown: float = 30
    probe: str | None = None  # Prometheus series that must return to 1


# The allowlist. Alerts choose one of these entries and nothing else: no text
# from an alert is ever passed to Ansible or to a shell.
ACTIONS = {
    "NginxDown": Action(
        playbook="recover_nginx.yml",
        instance="http://web-node/",
        success_event="RECOVERED",
        probe='probe_success{job="nginx-http",instance="http://web-node/"}',
    ),
    "HighCpuUsage": Action(
        playbook="collect_diagnostics.yml",
        instance="node-exporter:9100",
        success_event="DIAGNOSTICS_COLLECTED",
        max_attempts=1,
        cooldown=300,
    ),
}


def record(event, **fields):
    """Write one JSON line to the recovery log."""
    log.info(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}))


class AnsibleRunner:
    def __init__(self, playbook_dir="/ansible/playbooks", log_dir="/logs/ansible", timeout=60):
        self.playbook_dir = Path(playbook_dir)
        self.log_dir = Path(log_dir)
        self.timeout = timeout

    def __call__(self, playbook, run_id):
        """Return (succeeded, reason)."""
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with open(self.log_dir / f"{run_id}.log", "w", encoding="utf-8") as output:
            process = subprocess.Popen(
                ["ansible-playbook", str(self.playbook_dir / playbook)],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                code = process.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)  # includes Ansible's children
                process.wait()
                return False, f"playbook timed out after {self.timeout}s"
        return code == 0, "ok" if code == 0 else f"playbook exit code {code}"


class PrometheusVerifier:
    def __init__(self, url="http://prometheus:9090", timeout=20):
        self.url = url
        self.timeout = timeout

    def __call__(self, probe, since):
        """True once Prometheus has a successful probe taken after `since`."""
        # The timestamp condition stops an old result from counting as proof.
        query = f"({probe} == 1) and (timestamp({probe}) > {since:.3f})"
        url = f"{self.url}/api/v1/query?" + urllib.parse.urlencode({"query": query})
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=3) as response:
                    if json.load(response)["data"]["result"]:
                        return True
            except (OSError, ValueError, KeyError) as error:
                log.warning("Prometheus query failed: %s", error)
            time.sleep(1)
        return False


@dataclass
class State:
    active: bool = False
    resolved_while_active: bool = False
    cooldown_until: float = 0
    escalated_until: float = 0


class RecoveryManager:
    """Runs one recovery at a time and blocks duplicates, rapid repeats and endless retries."""

    def __init__(self, run_playbook, verify, retry_delay=10, escalation_hold=1800, clock=time.monotonic):
        self.run_playbook = run_playbook
        self.verify = verify
        self.retry_delay = retry_delay
        self.escalation_hold = escalation_hold
        self.clock = clock
        self.states = {name: State() for name in ACTIONS}
        self.lock = threading.Lock()
        self.jobs = queue.Queue()

    def start(self):
        threading.Thread(target=self._work, daemon=True, name="recovery").start()

    def firing(self, name, instance):
        """Handle a firing alert and return the decision."""
        action = ACTIONS.get(name)
        if action is None or action.instance != instance:
            decision = "IGNORED_NOT_ALLOWED"
        else:
            with self.lock:
                state, now = self.states[name], self.clock()
                if state.active:
                    decision = "IGNORED_DUPLICATE"
                elif now < state.escalated_until:
                    decision = "IGNORED_ESCALATED"
                elif now < state.cooldown_until:
                    decision = "IGNORED_COOLDOWN"
                else:
                    state.active, state.resolved_while_active = True, False
                    decision = "ACCEPTED"
        record("ALERT_FIRING", alert=name, instance=instance, decision=decision)
        if decision == "ACCEPTED":
            self.jobs.put(name)
        return decision

    def resolved(self, name, instance):
        action = ACTIONS.get(name)
        if action is None or action.instance != instance:
            return "IGNORED_NOT_ALLOWED"
        with self.lock:
            state = self.states[name]
            state.resolved_while_active = state.active
            state.escalated_until = 0
        record("ALERT_RESOLVED", alert=name, instance=instance)
        return "RESOLVED"

    def _work(self):
        while True:
            self.process(self.jobs.get())

    def process(self, name):
        action, incident = ACTIONS[name], uuid.uuid4().hex[:8]
        started, succeeded = self.clock(), False
        try:
            for attempt in range(1, action.max_attempts + 1):
                if attempt > 1:
                    time.sleep(self.retry_delay)
                record("RECOVERY_ATTEMPT", incident=incident, alert=name, playbook=action.playbook,
                       attempt=attempt, max_attempts=action.max_attempts)
                succeeded, reason = self._attempt(action, f"{incident}-{attempt}")
                if succeeded:
                    break
                record("ATTEMPT_FAILED", incident=incident, alert=name, attempt=attempt, reason=reason)
        finally:
            with self.lock:
                state, now = self.states[name], self.clock()
                state.active = False
                state.cooldown_until = now + action.cooldown
                # If the alert already resolved, no later message would clear the hold.
                if not succeeded and not state.resolved_while_active:
                    state.escalated_until = now + self.escalation_hold
        seconds = round(now - started, 1)
        if succeeded:
            record(action.success_event, incident=incident, alert=name, attempts=attempt, seconds=seconds)
        else:
            record("ESCALATED", incident=incident, alert=name, attempts=attempt, seconds=seconds,
                   message="Automatic recovery failed. Manual action is required.")

    def _attempt(self, action, run_id):
        try:
            succeeded, reason = self.run_playbook(action.playbook, run_id)
            if succeeded and action.probe and not self.verify(action.probe, time.time()):
                return False, "Prometheus did not confirm recovery"
            return succeeded, reason
        except Exception as error:  # the worker must survive any failure
            log.exception("Recovery attempt crashed")
            return False, f"internal error: {type(error).__name__}"

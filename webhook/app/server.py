"""HTTP endpoint that authenticates and validates Alertmanager notifications."""

import hmac
import logging
import logging.handlers
import os
from pathlib import Path

from flask import Flask, abort, jsonify, request

from .recovery import AnsibleRunner, PrometheusVerifier, RecoveryManager

MAX_BODY_BYTES = 64 * 1024
MAX_ALERTS = 20
MAX_LABEL_LENGTH = 200


def parse_alerts(payload):
    """Return [(status, alertname, instance)], or raise ValueError."""
    if not isinstance(payload, dict) or payload.get("version") != "4":
        raise ValueError("unsupported payload")
    alerts = payload.get("alerts")
    if not isinstance(alerts, list) or not 1 <= len(alerts) <= MAX_ALERTS:
        raise ValueError("invalid alerts list")
    parsed = []
    for alert in alerts:
        if not isinstance(alert, dict) or alert.get("status") not in ("firing", "resolved"):
            raise ValueError("invalid alert status")
        labels = alert.get("labels")
        if not isinstance(labels, dict):
            raise ValueError("invalid labels")
        name, instance = labels.get("alertname"), labels.get("instance")
        for value in (name, instance):
            if not isinstance(value, str) or not 1 <= len(value) <= MAX_LABEL_LENGTH:
                raise ValueError("invalid alertname or instance")
        parsed.append((alert["status"], name, instance))
    return parsed


def configure_logging(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.StreamHandler(),
        logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3),
    ]
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=handlers)


def create_app(token=None, manager=None):
    if token is None:
        token = Path(os.environ.get("TOKEN_FILE", "/run/secrets/webhook_token")).read_text().strip()
    if len(token) < 32:
        raise RuntimeError("The webhook token is missing or too short. Run scripts/setup.sh")
    if manager is None:
        configure_logging(Path(os.environ.get("RECOVERY_LOG", "/logs/recovery.log")))
        manager = RecoveryManager(AnsibleRunner(), PrometheusVerifier())
        manager.start()

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES
    expected = f"Bearer {token}".encode()

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok")

    @app.post("/alerts")
    def alerts():
        supplied = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(supplied, expected):
            logging.getLogger("recovery").warning("Rejected unauthenticated request from %s", request.remote_addr)
            abort(401)
        if not request.is_json:
            abort(415)
        try:
            parsed = parse_alerts(request.get_json())
        except ValueError as error:
            return jsonify(error=str(error)), 400
        decisions = [
            manager.firing(name, instance) if status == "firing" else manager.resolved(name, instance)
            for status, name, instance in parsed
        ]
        return jsonify(decisions=decisions), 202

    return app

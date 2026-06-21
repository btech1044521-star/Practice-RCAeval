"""Local production fault plane — all infra errors, no real cloud."""
from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("MOCK_INFRA_PORT", "4566"))
FLAG_DIR = "/tmp/mock-infra"
SCENARIO_STATE = "/tmp/mock-infra/scenario_state.json"

SECRETS = {
    "checkout/db": {
        "ARN": "arn:aws:secretsmanager:us-east-1:000000000000:secret:checkout/db",
        "SecretString": json.dumps({"username": "checkout", "password": "local-dev-secret"}),
    },
}

PAUSE_TARGETS = {
    "postgres_down": "rca_postgres",
    "redis_down": "rca_redis",
    "rabbitmq_down": "rca_rabbitmq",
    "network_partition": "rca_live_checkoutservice",
    "bad_deployment": "rca_live_cartservice",
}


def _flag(name: str, default: bool = False) -> bool:
    path = f"{FLAG_DIR}/{name}"
    if os.path.isfile(path):
        return open(path).read().strip() == "1"
    return default


def _set_flag(name: str, on: bool) -> None:
    os.makedirs(FLAG_DIR, exist_ok=True)
    open(f"{FLAG_DIR}/{name}", "w").write("1" if on else "0")


def _docker_pause(container: str, pause: bool) -> None:
    docker = os.environ.get("DOCKER", "docker")
    subprocess.run([docker, "pause" if pause else "unpause", container],
                   capture_output=True, timeout=15, check=False)


FLAG_ALIASES = {
    "rate_limit_429": ["rate_limit"],
    "circuit_breaker_open": ["circuit_open"],
    "connection_timeout": ["conn_timeout"],
    "s3_unreachable": ["s3_down"],
}


def _activate_fault(fault_id: str, duration_sec: int = 45) -> None:
    _set_flag(fault_id, True)
    for alias in FLAG_ALIASES.get(fault_id, []):
        _set_flag(alias, True)
    if fault_id == "secrets_misconfig":
        _set_flag("secrets_ok", False)
    if fault_id in PAUSE_TARGETS:
        _docker_pause(PAUSE_TARGETS[fault_id], True)

    def _restore():
        time.sleep(duration_sec)
        _set_flag(fault_id, False)
        for alias in FLAG_ALIASES.get(fault_id, []):
            _set_flag(alias, False)
        if fault_id == "secrets_misconfig":
            _set_flag("secrets_ok", True)
        if fault_id in PAUSE_TARGETS:
            _docker_pause(PAUSE_TARGETS[fault_id], False)

    threading.Thread(target=_restore, daemon=True).start()


def _flag_int(name: str, default: int = 0) -> int:
    path = f"{FLAG_DIR}/{name}"
    if os.path.isfile(path):
        try:
            return int(open(path).read().strip())
        except Exception:
            return default
    return default


def _inject_latency() -> None:
    ms = _flag_int("global_latency_ms", 0)
    if ms > 0:
        time.sleep(ms / 1000.0)


def _maybe_flake() -> bool:
    rate = _flag_int("error_rate_pct", 0)
    if rate <= 0:
        return False
    return random.randint(1, 100) <= rate


def _active_faults() -> list[str]:
    if not os.path.isdir(FLAG_DIR):
        return []
    return [f for f in os.listdir(FLAG_DIR) if _flag(f)]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(json.dumps({"level": "INFO", "msg": fmt % args}), flush=True)

    def _respond(self, code: int, payload: dict):
        _inject_latency()
        if _maybe_flake() and code == 200:
            return self._json(503, {"error": "intermittent upstream failure — degraded mode"})
        self._json(code, payload)

    def do_POST(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        if path == "/admin/fault":
            fault_id = (qs.get("name") or [""])[0]
            on = (qs.get("on") or ["1"])[0] == "1"
            duration = int((qs.get("duration") or ["45"])[0])
            if on and fault_id:
                _activate_fault(fault_id, duration)
                self._json(200, {"activated": fault_id, "duration_sec": duration})
            else:
                _set_flag(fault_id, False) if fault_id else None
                self._json(200, {"deactivated": fault_id})
            return
        if path == "/admin/aws-down":
            _set_flag("aws_down", (qs.get("on") or ["1"])[0] == "1")
            self._json(200, {})
        elif path == "/admin/secrets-ok":
            _set_flag("secrets_ok", (qs.get("on") or ["1"])[0] == "1")
            self._json(200, {})
        elif path == "/admin/degrade":
            latency = int((qs.get("latency_ms") or ["0"])[0])
            err_pct = int((qs.get("error_rate_pct") or ["0"])[0])
            open(f"{FLAG_DIR}/global_latency_ms", "w").write(str(latency))
            open(f"{FLAG_DIR}/error_rate_pct", "w").write(str(err_pct))
            self._json(200, {"latency_ms": latency, "error_rate_pct": err_pct})
        else:
            self._json(404, {"error": "not found"})

    def do_GET(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)

        if path in ("/health", "/"):
            self._json(200, {"status": "ok", "service": "mock-infra", "active": _active_faults()})
            return
        if path == "/status":
            self._json(200, {"active_faults": _active_faults()})
            return

        if "/postgres" in path:
            if _flag("postgres_down"):
                return self._json(503, {"error": "FATAL: connection to postgres:5432 refused"})
            if _flag("postgres_pool_exhausted"):
                return self._json(503, {"error": "FATAL: too many clients — connection pool exhausted"})
            if _flag("postgres_deadlock"):
                return self._json(503, {"error": "ERROR: deadlock detected (40P01)"})
            if _flag("postgres_slow_query"):
                return self._respond(503, {"error": "ERROR: canceling statement due to statement timeout"})
            return self._respond(200, {"status": "ok", "connections": 12})

        if "/rabbitmq" in path:
            if _flag("rabbitmq_down"):
                return self._json(503, {"error": "AMQP connection refused — broker unreachable"})
            if _flag("rabbitmq_queue_full"):
                return self._json(503, {"error": "RESOURCE_ALARM — queue full / backpressure"})
            return self._json(200, {"status": "running", "queues": 3})

        if "/dns" in path:
            if _flag("dns_failure"):
                return self._json(503, {"error": "NXDOMAIN — name resolution failed"})
            return self._json(200, {"host": (qs.get("name") or ["checkoutservice"])[0], "ip": "172.28.0.5"})

        if "/tls" in path:
            if _flag("tls_expired"):
                return self._json(503, {"error": "SSL CERTIFICATE_VERIFY_FAILED — certificate expired"})
            return self._json(200, {"valid": True})

        if "/s3" in path:
            if _flag("s3_down"):
                return self._json(503, {"error": "S3 connection reset"})
            return self._json(200, {"status": "ok"})

        if "/ratelimit" in path:
            if _flag("rate_limit") or _flag("rate_limit_429"):
                return self._json(429, {"error": "429 Too Many Requests"})
            return self._json(200, {"remaining": 100})

        if "/config" in path:
            if _flag("config_missing"):
                return self._json(503, {"error": "environment variable PAYMENT_API_KEY not set — config misconfigured"})
            return self._json(200, {"config_ok": True})

        if "/circuit" in path:
            if _flag("circuit_open") or _flag("circuit_breaker_open"):
                return self._json(503, {"error": "circuit breaker open — fail fast"})
            return self._json(200, {"state": "closed"})

        if "/network" in path:
            if _flag("conn_timeout") or _flag("connection_timeout"):
                return self._json(503, {"error": "connection timed out — i/o timeout / deadline exceeded"})
            return self._json(200, {"reachable": True})

        if _flag("aws_down") and ("/sts" in path or "get-caller-identity" in path or "/secret" in path):
            return self._json(503, {"__type": "ServiceUnavailable", "message": "AWS regional endpoint unreachable"})

        if "/sts" in path or "get-caller-identity" in path:
            if _flag("iam_denied"):
                return self._json(403, {"__type": "AccessDenied", "message": "not authorized"})
            return self._json(200, {"Account": "000000000000", "Arn": "arn:aws:iam::000000000000:role/checkout"})

        if "secretsmanager" in path or "/secret" in path:
            if not _flag("secrets_ok", True) or _flag("secrets_misconfig"):
                return self._json(404, {"__type": "ResourceNotFoundException",
                                        "message": "Secrets misconfigured: checkout/db not found"})
            return self._json(200, SECRETS["checkout/db"])

        if "/iam" in path:
            if _flag("iam_denied"):
                return self._json(403, {"__type": "AccessDenied"})
            return self._json(200, {"allowed": True})

        self._json(404, {"error": "not found"})

    def _json(self, code: int, payload: dict):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    os.makedirs(FLAG_DIR, exist_ok=True)
    _set_flag("secrets_ok", True)
    print(json.dumps({"level": "INFO", "msg": f"mock-infra :{PORT}"}))
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

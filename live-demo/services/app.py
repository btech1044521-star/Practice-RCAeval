"""Live microservices — emit production-realistic errors on dependency failure."""
from __future__ import annotations

import json
import os
import random
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import URLError
from urllib.request import Request, urlopen

SERVICE = os.environ.get("SERVICE_NAME", "unknown")
PORT = int(os.environ.get("PORT", "8080"))
DOWNSTREAM = [u.strip() for u in os.environ.get("DOWNSTREAM", "").split(",") if u.strip()]
SLOW_MS = float(os.environ.get("SLOW_THRESHOLD_MS", "800"))
REDIS_URL = os.environ.get("REDIS_URL", "")
INFRA_URL = os.environ.get("INFRA_URL", "http://mock-infra:4566").rstrip("/")
CHECKOUT_DB_SECRET = os.environ.get("CHECKOUT_DB_SECRET", "checkout/db")
REQUIRE_CONFIG = os.environ.get("REQUIRE_CONFIG", "PAYMENT_API_KEY")

_redis = None
if REDIS_URL:
    try:
        import redis as redis_lib
        _redis = redis_lib.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    except Exception as exc:
        print(json.dumps({"time": int(time.time()), "service": SERVICE, "level": "WARN",
                          "message": f"Redis init failed: {exc}"}), flush=True)


def log_event(level: str, message: str) -> None:
    print(json.dumps({"time": int(time.time()), "service": SERVICE, "level": level, "message": message}), flush=True)


def _get(path: str) -> tuple[bool, str]:
    try:
        with urlopen(Request(f"{INFRA_URL}{path}", method="GET"), timeout=3) as resp:
            body = resp.read().decode()
            return resp.status < 400, body
    except URLError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, str(exc)


def check_redis() -> bool:
    if not _redis:
        return True
    try:
        _redis.ping()
        return True
    except Exception as exc:
        log_event("ERROR", f"Redis connection refused: {REDIS_URL} — cache unavailable ({exc})")
        return False


def check_postgres() -> bool:
    if SERVICE not in ("checkoutservice", "paymentservice"):
        return True
    ok, body = _get("/postgres/health")
    if not ok:
        log_event("ERROR", f"PostgreSQL check failed: {body[:200]}")
        return False
    return True


def check_rabbitmq() -> bool:
    if SERVICE != "checkoutservice":
        return True
    ok, body = _get("/rabbitmq/health")
    if not ok:
        log_event("ERROR", f"RabbitMQ broker unreachable: {body[:200]}")
        return False
    return True


def check_secrets() -> bool:
    if SERVICE != "paymentservice":
        return True
    ok, body = _get(f"/secretsmanager/get?secret={CHECKOUT_DB_SECRET}")
    if not ok or "SecretString" not in body:
        log_event("ERROR", f"Secrets misconfigured: secret '{CHECKOUT_DB_SECRET}' not found — {body[:120]}")
        return False
    return True


def check_iam() -> bool:
    if SERVICE != "paymentservice":
        return True
    ok, body = _get("/iam/check")
    if not ok:
        log_event("ERROR", f"AWS AccessDenied: not authorized for secretsmanager:GetSecretValue — {body[:120]}")
        return False
    return True


def check_dns() -> bool:
    if SERVICE != "frontend":
        return True
    ok, body = _get("/dns/resolve?name=checkoutservice")
    if not ok:
        log_event("ERROR", f"DNS NXDOMAIN — name resolution failed for checkoutservice: {body[:120]}")
        return False
    return True


def check_tls() -> bool:
    if SERVICE != "frontend":
        return True
    ok, body = _get("/tls/check")
    if not ok:
        log_event("ERROR", f"SSL CERTIFICATE_VERIFY_FAILED — certificate has expired: {body[:120]}")
        return False
    return True


def check_rate_limit() -> bool:
    if SERVICE != "frontend":
        return True
    ok, body = _get("/ratelimit/check")
    if not ok:
        log_event("ERROR", f"429 Too Many Requests — rate limit exceeded: {body[:80]}")
        return False
    return True


def check_config() -> bool:
    if SERVICE != "paymentservice":
        return True
    ok, body = _get("/config/check")
    if not ok:
        log_event("ERROR", f"Config misconfigured: {body[:160]}")
        return False
    return True


def check_circuit() -> bool:
    if SERVICE != "checkoutservice":
        return True
    ok, body = _get("/circuit/status")
    if not ok:
        log_event("ERROR", f"Circuit breaker open — fail fast, downstream unhealthy: {body[:120]}")
        return False
    return True


def check_network_timeout() -> bool:
    if SERVICE != "checkoutservice":
        return True
    ok, body = _get("/network/health")
    if not ok:
        log_event("ERROR", f"Connection timed out calling downstream: {body[:120]}")
        return False
    return True


def check_s3() -> bool:
    if SERVICE != "paymentservice":
        return True
    ok, body = _get("/s3/health")
    if not ok:
        log_event("ERROR", f"S3 object store unreachable — receipt upload failed: {body[:120]}")
        return False
    return True


def check_aws() -> bool:
    if SERVICE != "paymentservice":
        return True
    ok, body = _get("/sts/get-caller-identity")
    if not ok:
        log_event("ERROR", f"AWS regional endpoint unreachable — {body[:120]}")
        return False
    return True


def run_health_checks() -> bool:
    checks = [check_dns, check_tls, check_rate_limit, check_redis, check_postgres,
              check_rabbitmq, check_secrets, check_iam, check_aws, check_s3,
              check_config, check_circuit, check_network_timeout]
    return all(fn() for fn in checks)


def call_downstream(path: str = "/health") -> list[dict]:
    results = []
    for url in DOWNSTREAM:
        target = url.rstrip("/") + path
        t0 = time.time()
        status = "200"
        try:
            with urlopen(Request(target, method="GET"), timeout=3) as resp:
                status = str(resp.status)
        except URLError as exc:
            status = "500"
            log_event("ERROR", f"downstream {target} failed: {exc}")
        dur_ms = (time.time() - t0) * 1000
        results.append({"target": target, "status": status, "duration_ms": round(dur_ms, 2)})
        if dur_ms > SLOW_MS:
            log_event("ERROR", f"high latency calling {target} ({dur_ms:.0f}ms) — connection timed out")
    return results


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log_event("INFO", f"access {fmt % args}")

    def do_GET(self):
        if self.path in ("/health", "/"):
            if not run_health_checks():
                self.send_error(503, "dependency health check failed")
                return
            self._ok({"service": SERVICE, "status": "ok"})
        elif self.path == "/checkout":
            if not run_health_checks():
                self.send_error(503, "checkout unavailable")
                return
            traces = call_downstream("/health")
            _ = sum(random.random() for _ in range(5000))
            self._ok({"service": SERVICE, "traces": traces})
        else:
            self.send_error(404)

    def _ok(self, payload: dict):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    log_event("INFO", f"start :{PORT} svc={SERVICE} infra={INFRA_URL}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

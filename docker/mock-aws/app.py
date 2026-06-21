"""Local mock AWS (STS + Secrets Manager) — no real cloud."""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("MOCK_AWS_PORT", "4566"))
FLAG_DIR = "/tmp/mock-aws"

SECRETS = {
    "checkout/db": {
        "ARN": "arn:aws:secretsmanager:us-east-1:000000000000:secret:checkout/db",
        "SecretString": json.dumps({"username": "checkout", "password": "local-dev-secret"}),
    },
}


def _flag(name: str, default: bool = False) -> bool:
    path = f"{FLAG_DIR}/{name}"
    if os.path.isfile(path):
        return open(path).read().strip() == "1"
    env_map = {
        "aws_down": os.environ.get("MOCK_AWS_DOWN", "0") == "1",
        "secrets_ok": os.environ.get("MOCK_SECRETS_OK", "1") == "1",
    }
    return env_map.get(name, default)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(json.dumps({"level": "INFO", "msg": fmt % args}), flush=True)

    def do_POST(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        os.makedirs(FLAG_DIR, exist_ok=True)
        if path == "/admin/aws-down":
            on = (qs.get("on") or ["1"])[0]
            open(f"{FLAG_DIR}/aws_down", "w").write("1" if on == "1" else "0")
            self._json(200, {"aws_down": on == "1"})
        elif path == "/admin/secrets-ok":
            on = (qs.get("on") or ["0"])[0]
            open(f"{FLAG_DIR}/secrets_ok", "w").write("1" if on == "1" else "0")
            self._json(200, {"secrets_ok": on == "1"})
        else:
            self._json(404, {"error": "not found"})

    def do_GET(self):
        if _flag("aws_down"):
            self._json(503, {"__type": "ServiceUnavailable", "message": "AWS regional endpoint unreachable"})
            return

        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)

        if path.endswith("/health"):
            self._json(200, {"status": "ok", "service": "mock-aws", "aws_down": _flag("aws_down"), "secrets_ok": _flag("secrets_ok", True)})
        elif "get-caller-identity" in path or path.endswith("/sts"):
            self._json(200, {
                "UserId": "AIDACKCEVSQ6C2EXAMPLE",
                "Account": "000000000000",
                "Arn": "arn:aws:iam::000000000000:user/local-demo",
            })
        elif "secretsmanager" in path or "secret" in path:
            secret_id = (qs.get("secret") or ["checkout/db"])[0]
            if not _flag("secrets_ok", True):
                self._json(404, {
                    "__type": "ResourceNotFoundException",
                    "message": f"Secrets misconfigured: secret '{secret_id}' not found",
                })
                return
            if secret_id not in SECRETS:
                self._json(404, {"__type": "ResourceNotFoundException", "message": f"Secret {secret_id} not found"})
                return
            self._json(200, SECRETS[secret_id])
        else:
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
    print(json.dumps({"level": "INFO", "msg": f"mock-aws listening :{PORT}"}))
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

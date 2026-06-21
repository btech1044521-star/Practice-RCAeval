"""Execute read-only probes against local Docker stack."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any
from urllib.request import Request, urlopen

from rca.config import settings
from rca.probes.catalog import PROBES, ProbeDef


def _resolve_url(url: str) -> str:
    base = settings.mock_infra_url.rstrip("/")
    for host in ("mock-infra:4566", "mock-aws:4566"):
        if host in url:
            return url.replace(f"http://{host}", base)
    return url


def _docker() -> str:
    for path in (
        os.environ.get("DOCKER", ""),
        "docker",
        "/var/run/docker.sock",  # inside investigator container
    ):
        if path == "docker" or (path and os.path.isfile(path) and "docker.sock" in path):
            return "docker"
    for path in ("docker", "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if path == "docker" or os.path.isfile(path):
            return path
    return "docker"


def _run(cmd: list[str], timeout: float = 20.0) -> tuple[int, str]:
    docker_bin = _docker()
    if cmd and cmd[0] == "docker":
        cmd = [docker_bin, *cmd[1:]]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, out.strip()
    except Exception as exc:
        return 1, str(exc)


def _http_get(url: str, timeout: float = 8.0) -> tuple[int, str]:
    try:
        with urlopen(Request(url, method="GET"), timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, body
    except Exception as exc:
        return 0, str(exc)


def _evaluate(probe: ProbeDef, output: str, exit_code: int) -> dict[str, Any]:
    low = output.lower()
    failed = exit_code != 0
    matched_fail = [p for p in probe.fail_patterns if p.lower() in low]
    matched_ok = probe.success_pattern and probe.success_pattern.lower() in low

    if probe.kind == "docker_logs_grep":
        # For log grep, finding error patterns means probe FAILED (component unhealthy).
        status = "fail" if matched_fail or (probe.grep and not output.strip()) else "pass"
        if matched_fail:
            status = "fail"
        elif output.strip():
            status = "warn" if matched_fail else "pass"
    elif matched_fail:
        status = "fail"
        failed = True
    elif matched_ok or exit_code == 0:
        status = "pass"
    else:
        status = "fail" if failed else "warn"

    return {
        "status": status,
        "exit_code": exit_code,
        "output": output[:4000],
        "matched_fail": matched_fail,
        "passed": status == "pass",
    }


def run_probe(probe_id: str) -> dict[str, Any]:
    """Run one probe and return structured result."""
    probe = PROBES.get(probe_id)
    if not probe:
        return {"probe_id": probe_id, "error": "unknown probe", "status": "error", "passed": False}

    t0 = time.time()
    exit_code, output = 0, ""

    if probe.kind == "docker_exec":
        exit_code, output = _run(["docker", "exec", probe.target, *probe.command])
    elif probe.kind == "docker_logs_grep":
        exit_code, raw = _run(["docker", "logs", "--tail", "80", probe.target], timeout=25)
        if probe.grep:
            pat = re.compile(probe.grep, re.I)
            lines = [ln for ln in raw.splitlines() if pat.search(ln)]
            output = "\n".join(lines[-20:])
        else:
            output = raw
    elif probe.kind == "docker_inspect":
        exit_code, output = _run([
            "docker", "inspect", "--format",
            "{{.State.Status}} {{if .State.Paused}}paused{{end}}",
            probe.target,
        ])
    elif probe.kind == "http":
        code, output = _http_get(_resolve_url(probe.target))
        exit_code = 0 if code and code < 400 else 1
        if code == 0:
            exit_code = 1
    else:
        exit_code, output = _run(probe.command)

    ev = _evaluate(probe, output, exit_code)
    return {
        "probe_id": probe_id,
        "label": probe.label,
        "component": probe.component,
        "kind": probe.kind,
        "target": probe.target,
        "latency_ms": round((time.time() - t0) * 1000, 1),
        **ev,
    }


def run_probes(probe_ids: list[str]) -> list[dict[str, Any]]:
    return [run_probe(pid) for pid in probe_ids]

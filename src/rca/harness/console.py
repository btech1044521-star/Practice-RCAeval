"""Operator console — allowlisted commands, probes, and self-healing."""
from __future__ import annotations

import re
import subprocess
from typing import Any

from rca.harness.fixes import FIX_CATALOG, apply_fix, suggest_fixes
from rca.probes.catalog import PROBES
from rca.probes.executor import run_probe

# Safe prefix allowlist for ad-hoc operator commands
ALLOWED_PREFIXES = (
    "docker ps",
    "docker inspect",
    "docker logs",
    "docker exec",
    "docker unpause",
    "docker restart",
    "docker start",
    "curl ",
    "grep ",
    "ping ",
    "nc ",
    "dig ",
    "nslookup ",
    "python -m py_compile",
    "python -c ",
)

BLOCKED_PATTERNS = (
    r";\s*rm\s",
    r"\|\s*sh",
    r">\s*/etc/",
    r"sudo\s",
    r"mkfs",
    r"dd\s+if=",
)


def validate_command(command: str) -> tuple[bool, str]:
    cmd = (command or "").strip()
    if not cmd:
        return False, "Empty command"
    lower = cmd.lower()
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, lower):
            return False, f"Blocked pattern: {pat}"
    if not any(lower.startswith(p) for p in ALLOWED_PREFIXES):
        return False, f"Command must start with one of: {', '.join(ALLOWED_PREFIXES[:6])}…"
    return True, ""


def run_console_command(command: str, *, timeout: int = 45) -> dict[str, Any]:
    ok, reason = validate_command(command)
    if not ok:
        return {"ok": False, "error": reason, "command": command}
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "command": command,
            "output": out[:4000],
            "category": _categorize(out, proc.returncode),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout", "command": command, "category": "timeout"}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "command": command, "category": "error"}


def _categorize(output: str, code: int) -> str:
    low = output.lower()
    if code != 0:
        if "syntaxerror" in low or "syntax error" in low:
            return "syntax"
        if "connection refused" in low or "could not resolve" in low or "timeout" in low:
            return "network"
        if "docker" in low or "container" in low or "no such container" in low:
            return "docker"
        return "error"
    return "ok"


def run_probe_by_id(probe_id: str) -> dict[str, Any]:
    if probe_id not in PROBES:
        return {"ok": False, "error": f"Unknown probe: {probe_id}"}
    result = run_probe(probe_id)
    return {
        "ok": result.get("passed") is not False,
        "probe_id": probe_id,
        "status": result.get("status"),
        "passed": result.get("passed"),
        "output": (result.get("output") or "")[:4000],
        "latency_ms": result.get("latency_ms"),
        "category": "network" if result.get("passed") is False else "ok",
    }


def self_heal(
    *,
    component: str | None = None,
    fault_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Try auto_safe fixes in order; re-probe infra health after each."""
    fixes = suggest_fixes(component, fault_id)
    safe = [f for f in fixes if f.get("auto_safe")]
    if not safe:
        return {
            "healed": False,
            "message": "No auto-safe fixes for this component/fault",
            "fixes_available": fixes,
        }

    attempts: list[dict[str, Any]] = []
    for fx in safe[:4]:
        result = apply_fix(fx["action"], dry_run=dry_run)
        attempts.append({**result, "label": fx.get("label"), "component": fx.get("component")})
        if not dry_run and result.get("applied"):
            verify = _verify_component(fx.get("component") or component)
            attempts[-1]["verify"] = verify
            if verify.get("ok"):
                return {
                    "healed": True,
                    "action": fx["action"],
                    "attempts": attempts,
                    "message": f"Self-healed via {fx['label']}",
                }

    return {
        "healed": False,
        "dry_run": dry_run,
        "attempts": attempts,
        "message": "Self-heal did not restore health — try manual console commands",
    }


def _verify_component(component: str | None) -> dict[str, Any]:
    probes = {
        "redis": "redis_ping",
        "postgres": "postgres_ping",
        "rabbitmq": "rabbitmq_ping",
        "dns": "dns_resolve_check",
    }
    pid = probes.get(component or "")
    if not pid:
        return {"ok": None, "message": "no verify probe"}
    r = run_probe(pid)
    return {"ok": r.get("passed") is True, "probe_id": pid, "output": (r.get("output") or "")[:500]}

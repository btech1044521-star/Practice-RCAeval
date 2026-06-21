"""Live Docker container health for harness orbital UI."""
from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from rca.harness.discovery import container_for_service, discover_stack

ORBIT_CONTAINERS = {
    "frontend": "rca_live_frontend",
    "checkoutservice": "rca_live_checkoutservice",
    "cartservice": "rca_live_cartservice",
    "paymentservice": "rca_live_paymentservice",
    "postgres": "rca_postgres",
    "redis": "rca_redis",
    "rabbitmq": "rca_rabbitmq",
    "mock-infra": "rca_mock_infra",
    "docker-grep": "rca_live_checkoutservice",
    "docker-cli": "rca_redis",
    "network": "rca_live_frontend",
    "dns": "rca_live_frontend",
    "tls": "rca_live_frontend",
    "aws": "rca_mock_infra",
    "secrets": "rca_mock_infra",
    "s3": "rca_mock_infra",
}


def _docker() -> str:
    for path in (os.environ.get("DOCKER", ""), "docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if path and (path == "docker" or os.path.isfile(path)):
            return path
    return "docker"


def _inspect_container(name: str) -> dict[str, Any]:
    docker = _docker()
    try:
        proc = subprocess.run(
            [docker, "inspect", "--format",
             "{{json .State}}",
             name],
            capture_output=True, text=True, timeout=8,
        )
        if proc.returncode != 0:
            return {"status": "missing", "running": False, "paused": False}
        state = json.loads(proc.stdout.strip() or "{}")
        status = state.get("Status", "unknown")
        return {
            "status": status,
            "running": status == "running",
            "paused": bool(state.get("Paused")),
            "health": (state.get("Health") or {}).get("Status"),
            "oom_killed": state.get("OOMKilled", False),
        }
    except Exception as exc:
        return {"status": "error", "running": False, "error": str(exc)}


def get_container_health() -> dict[str, Any]:
    nodes: dict[str, Any] = {}
    seen: set[str] = set()
    for orbit_id, container in ORBIT_CONTAINERS.items():
        if container in seen:
            continue
        seen.add(container)
        info = _inspect_container(container)
        nodes[orbit_id] = {"container": container, **info}

    for svc in discover_stack().get("microservices", []):
        c = container_for_service(svc)
        if c and c not in seen:
            seen.add(c)
            nodes[svc] = {"container": c, **_inspect_container(c)}

    overall = "healthy"
    if any(n.get("paused") for n in nodes.values()):
        overall = "degraded"
    if any(n.get("status") == "missing" for n in nodes.values()):
        overall = "partial"
    if not any(n.get("running") for n in nodes.values()):
        overall = "down"

    return {"overall": overall, "nodes": nodes, "timestamp": __import__("time").time()}

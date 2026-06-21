"""Discover services and infra from repo + Docker compose."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from rca.config import REPO_ROOT

CONTAINER_PREFIX = "rca_"
COMPOSE_FILES = [
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "docker-compose.live.yml",
    REPO_ROOT / "docker-compose.investigate.yml",
]


def _parse_compose_services(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except Exception:
        return {}
    services = data.get("services") or {}
    out: dict[str, dict] = {}
    for name, spec in services.items():
        if not isinstance(spec, dict):
            continue
        container = spec.get("container_name") or f"{CONTAINER_PREFIX}{name}"
        out[name] = {
            "name": name,
            "container": container,
            "image": spec.get("image", "build"),
            "ports": spec.get("ports", []),
            "depends_on": list((spec.get("depends_on") or {}).keys())
            if isinstance(spec.get("depends_on"), dict)
            else spec.get("depends_on") or [],
            "source": path.name,
            "type": _infer_type(name),
        }
    return out


def _infer_type(name: str) -> str:
    if name in ("frontend", "checkoutservice", "paymentservice", "cartservice"):
        return "microservice"
    if name in ("redis", "postgres", "rabbitmq"):
        return "datastore"
    if name in ("mock-infra", "mock-aws", "neo4j"):
        return "platform"
    if "agent" in name:
        return "agent"
    return "infra"


def discover_stack() -> dict[str, Any]:
    """Merge services from all compose files + live-demo."""
    merged: dict[str, dict] = {}
    for path in COMPOSE_FILES:
        for name, spec in _parse_compose_services(path).items():
            merged[name] = spec

    live_dir = REPO_ROOT / "live-demo" / "services"
    if live_dir.is_dir():
        merged.setdefault("live_microservices", {
            "name": "live_microservices",
            "container": "rca_live_*",
            "type": "microservice",
            "source": "live-demo/services",
            "services": ["frontend", "checkoutservice", "paymentservice", "cartservice"],
        })

    return {
        "services": merged,
        "service_names": sorted(merged.keys()),
        "microservices": [n for n, s in merged.items() if s.get("type") == "microservice"],
        "datastores": [n for n, s in merged.items() if s.get("type") == "datastore"],
    }


def service_health_urls() -> dict[str, str]:
    """HTTP health endpoints for live microservices."""
    return {
        "frontend": "http://frontend:8080/health",
        "checkoutservice": "http://checkoutservice:8080/health",
        "paymentservice": "http://paymentservice:8080/health",
        "cartservice": "http://cartservice:8080/health",
    }


def container_for_service(service: str) -> str | None:
    mapping = {
        "frontend": "rca_live_frontend",
        "checkoutservice": "rca_live_checkoutservice",
        "paymentservice": "rca_live_paymentservice",
        "cartservice": "rca_live_cartservice",
        "redis": "rca_redis",
        "postgres": "rca_postgres",
        "rabbitmq": "rca_rabbitmq",
        "mock-infra": "rca_mock_infra",
    }
    return mapping.get(service)

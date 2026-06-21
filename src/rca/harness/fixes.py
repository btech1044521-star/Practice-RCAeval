"""Fix suggestions and optional remediation actions per fault/component."""
from __future__ import annotations

from typing import Any

from rca.kg.graph import build_fault_graph, node_info

FIX_CATALOG: dict[str, list[dict[str, Any]]] = {
    "redis": [
        {"action": "check_redis_container", "label": "Unpause / restart Redis container",
         "command": "docker unpause rca_redis && docker restart rca_redis", "auto_safe": True},
        {"action": "check_maxmemory", "label": "Inspect Redis maxmemory policy",
         "command": "docker exec rca_redis redis-cli CONFIG GET maxmemory", "auto_safe": True},
    ],
    "postgres": [
        {"action": "restart_postgres", "label": "Restart Postgres if connection refused",
         "command": "docker unpause rca_postgres && docker restart rca_postgres", "auto_safe": False},
        {"action": "pool_check", "label": "Check active connections",
         "command": "docker exec rca_postgres psql -U rca -c 'SELECT count(*) FROM pg_stat_activity;'", "auto_safe": True},
    ],
    "dns": [
        {"action": "clear_dns_fault", "label": "Clear mock DNS fault flag",
         "command": "curl -X POST 'http://localhost:4566/admin/fault?name=dns_failure&on=0'", "auto_safe": True},
    ],
    "secrets": [
        {"action": "restore_secrets", "label": "Restore secrets_ok flag in mock-infra",
         "command": "curl -X POST 'http://localhost:4566/admin/secrets-ok?on=1'", "auto_safe": True},
    ],
    "aws": [
        {"action": "clear_aws_down", "label": "Clear AWS regional down simulation",
         "command": "curl -X POST 'http://localhost:4566/admin/fault?name=aws_down&on=0'", "auto_safe": True},
    ],
    "circuit": [
        {"action": "reset_circuit", "label": "Reset circuit breaker flag",
         "command": "curl -X POST 'http://localhost:4566/admin/fault?name=circuit_breaker_open&on=0'", "auto_safe": True},
    ],
    "config": [
        {"action": "set_config", "label": "Ensure PAYMENT_API_KEY is set in payment.env",
         "command": "grep PAYMENT_API_KEY live-demo/payment.env", "auto_safe": True},
    ],
    "network": [
        {"action": "unpause_checkout", "label": "Unpause checkout if network partition injected",
         "command": "docker unpause rca_live_checkoutservice", "auto_safe": True},
    ],
    "rabbitmq": [
        {"action": "restart_rabbitmq", "label": "Restart RabbitMQ broker",
         "command": "docker unpause rca_rabbitmq && docker restart rca_rabbitmq", "auto_safe": False},
    ],
    "memory": [
        {"action": "restart_cart", "label": "Restart cartservice after OOM",
         "command": "docker restart rca_live_cartservice", "auto_safe": False},
    ],
}


SERVICE_TO_INFRA: dict[str, list[str]] = {
    "frontend": ["dns", "network"],
    "checkoutservice": ["rabbitmq", "network"],
    "cartservice": ["redis", "memory", "network"],
    "paymentservice": ["postgres", "secrets", "aws", "network"],
}


def _infra_for_component(component: str | None) -> list[str]:
    if not component:
        return []
    if component in FIX_CATALOG:
        return [component]
    mapped = SERVICE_TO_INFRA.get(component, [])
    if mapped:
        return mapped
    try:
        g = build_fault_graph()
        nid = f"service:{component}" if not component.startswith(("service:", "infra:")) else component
        if nid not in g:
            for n in g.nodes:
                if g.nodes[n].get("component") == component:
                    nid = n
                    break
        out = []
        for nbr in g.successors(nid) if nid in g else []:
            comp = node_info(g, nbr).get("component")
            if comp and comp in FIX_CATALOG and comp not in out:
                out.append(comp)
        return out or mapped
    except Exception:
        return mapped


def suggest_fixes(component: str | None, fault_id: str | None = None) -> list[dict[str, Any]]:
    fixes: list[dict[str, Any]] = []
    for comp in _infra_for_component(component):
        fixes.extend({**f, "component": comp} for f in FIX_CATALOG.get(comp, []))
    if fault_id:
        from rca.production_faults import get_fault
        fdef = get_fault(fault_id)
        if fdef:
            for comp in _infra_for_component(fdef.component):
                fixes.extend({**f, "component": comp} for f in FIX_CATALOG.get(comp, []))
    # Dedupe by action
    seen = set()
    out = []
    for fx in fixes:
        if fx["action"] in seen:
            continue
        seen.add(fx["action"])
        out.append(fx)
    return out


def apply_fix(action: str, *, dry_run: bool = True) -> dict[str, Any]:
    """Run a fix command if auto_safe and not dry_run."""
    import subprocess
    for comp_fixes in FIX_CATALOG.values():
        for fx in comp_fixes:
            if fx["action"] == action:
                if dry_run or not fx.get("auto_safe"):
                    return {
                        "action": action,
                        "dry_run": dry_run,
                        "command": fx["command"],
                        "applied": False,
                        "message": "Dry run — set dry_run=false for auto_safe fixes only",
                    }
                try:
                    proc = subprocess.run(fx["command"], shell=True, capture_output=True, text=True, timeout=30)
                    return {
                        "action": action,
                        "applied": proc.returncode == 0,
                        "stdout": proc.stdout[:500],
                        "stderr": proc.stderr[:500],
                    }
                except Exception as exc:
                    return {"action": action, "applied": False, "error": str(exc)}
    return {"error": f"Unknown fix action: {action}"}

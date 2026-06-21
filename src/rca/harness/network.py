"""Network hop diagram for checkout path."""
from __future__ import annotations

import time
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

HOPS = [
    {"id": "client", "label": "Loadgen", "type": "client"},
    {"id": "frontend", "label": "frontend", "type": "service", "url": "http://frontend:8080/health"},
    {"id": "checkoutservice", "label": "checkout", "type": "service", "url": "http://checkoutservice:8080/health"},
    {"id": "cartservice", "label": "cart", "type": "service", "url": "http://cartservice:8080/health"},
    {"id": "paymentservice", "label": "payment", "type": "service", "url": "http://paymentservice:8080/health"},
    {"id": "postgres", "label": "postgres", "type": "datastore", "url": None},
    {"id": "redis", "label": "redis", "type": "datastore", "url": None},
]


def _probe_url(url: str, timeout: float = 3.0) -> dict[str, Any]:
    t0 = time.time()
    try:
        with urlopen(Request(url, method="GET"), timeout=timeout) as resp:
            ms = round((time.time() - t0) * 1000, 1)
            return {"ok": resp.status < 400, "status": resp.status, "latency_ms": ms}
    except URLError as exc:
        return {"ok": False, "status": 0, "latency_ms": round((time.time() - t0) * 1000, 1), "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)}


def network_hop_diagram() -> dict[str, Any]:
    hops: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    prev_id = None
    for hop in HOPS:
        entry = {**hop}
        if hop.get("url"):
            entry["probe"] = _probe_url(hop["url"])
            entry["state"] = "up" if entry["probe"].get("ok") else "down"
        else:
            entry["state"] = "unknown"
        hops.append(entry)
        if prev_id:
            edges.append({"from": prev_id, "to": hop["id"], "type": "http" if hop.get("url") else "depends"})
        prev_id = hop["id"]

    # Branch: checkout → cart + payment
    edges.extend([
        {"from": "checkoutservice", "to": "cartservice", "type": "http"},
        {"from": "checkoutservice", "to": "paymentservice", "type": "http"},
        {"from": "cartservice", "to": "redis", "type": "tcp"},
        {"from": "paymentservice", "to": "postgres", "type": "tcp"},
    ])

    broken = [h for h in hops if h.get("state") == "down"]
    return {
        "hops": hops,
        "edges": edges,
        "broken_hop": broken[0]["id"] if broken else None,
        "path_healthy": len(broken) == 0,
    }

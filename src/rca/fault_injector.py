"""Inject production-grade faults into local Docker stack."""
from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable

from rca.config import settings
from rca.production_faults import PRODUCTION_FAULTS, ProductionFault, get_fault
from rca.store import get_redis

CONTAINER_MAP = {
    "frontend": "rca_live_frontend",
    "checkoutservice": "rca_live_checkoutservice",
    "paymentservice": "rca_live_paymentservice",
    "cartservice": "rca_live_cartservice",
}

SERVICES = list(CONTAINER_MAP.keys())
INFRA_FAULTS = list(PRODUCTION_FAULTS.keys())
FAULT_TYPES = INFRA_FAULTS + ["cpu", "mem", "disk", "io", "socket", "delay", "fork"]

FAULT_META = {f.id: {"label": f.label, "icon": f.icon, "color": "#ef4444", "category": f.category}
              for f in PRODUCTION_FAULTS.values()}
FAULT_META.update({
    "cpu": {"label": "CPU Hog", "icon": "🔥", "color": "#ef4444", "category": "resources"},
    "mem": {"label": "Memory Leak", "icon": "💾", "color": "#a855f7", "category": "resources"},
})


def _docker() -> str:
    for path in (os.environ.get("DOCKER", ""), "docker",
                 "/Applications/Docker.app/Contents/Resources/bin/docker"):
        if path and (path == "docker" or os.path.isfile(path)):
            return path
    return "docker"


def _log_fault(service: str, fault: str, duration_sec: int, detail: str = "") -> None:
    try:
        r = get_redis()
        fdef = get_fault(fault)
        entry = json.dumps({
            "ts": time.time(), "service": service, "fault": fault,
            "duration_sec": duration_sec, "detail": detail,
            "label": fdef.label if fdef else fault,
            "category": fdef.category if fdef else "unknown",
        })
        r.lpush("fault_feed", entry)
        r.ltrim("fault_feed", 0, 199)
        from rca.events import publish_event
        publish_event({
            "type": "fault_injected",
            "fault_id": fault,
            "service": service,
            "label": fdef.label if fdef else fault,
            "message": detail or (fdef.description if fdef else ""),
            "duration_sec": duration_sec,
        })
    except Exception:
        pass


def _mock_infra_admin(path: str) -> None:
    url = f"{settings.mock_infra_url.rstrip('/')}{path}"
    try:
        urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=8)
    except Exception as exc:
        print(f"  [infra] mock-infra admin failed: {exc}")


def _exec_stress(container: str, args: list[str], duration_sec: int) -> None:
    subprocess.run([_docker(), "exec", "-d", container, "stress-ng", *args,
                    "--timeout", f"{duration_sec}s"], check=False, timeout=15)


def inject_production_fault(fault_id: str, duration_sec: int = 45) -> dict:
    """Inject any catalogued production fault."""
    fault = get_fault(fault_id)
    if not fault:
        raise ValueError(f"Unknown fault '{fault_id}'")

    docker = _docker()
    detail = fault.description

    if fault.inject == "flag":
        _mock_infra_admin(f"/admin/fault?name={fault_id}&on=1&duration={duration_sec}")
    elif fault.inject == "docker_pause" and fault.inject_target:
        subprocess.run([docker, "pause", fault.inject_target], check=False, timeout=10)
        detail = f"docker pause {fault.inject_target}"

        def _unpause():
            time.sleep(duration_sec)
            subprocess.run([docker, "unpause", fault.inject_target], check=False, timeout=10)

        threading.Thread(target=_unpause, daemon=True).start()
    elif fault.inject == "redis_oom":
        subprocess.run([docker, "exec", fault.inject_target, "redis-cli", "CONFIG", "SET", "maxmemory", "1mb"],
                       check=False, timeout=10)
        subprocess.run([docker, "exec", fault.inject_target, "redis-cli", "DEBUG", "POPULATE", "800", "50"],
                       check=False, timeout=15)
        detail = "Redis maxmemory pressure"
    elif fault.inject == "stress" and fault.inject_target:
        kind = "mem" if "oom" in fault_id else "cpu" if "cpu" in fault_id else "disk"
        args = {"mem": ["--vm", "2", "--vm-bytes", "180M"],
                "cpu": ["--cpu", "2"], "disk": ["--hdd", "2"]}[kind]
        _exec_stress(fault.inject_target, args, duration_sec)
        detail = f"stress-ng {kind} on {fault.inject_target}"
    else:
        _mock_infra_admin(f"/admin/fault?name={fault_id}&on=1&duration={duration_sec}")

    print(f"  [fault] {fault.label} ({fault_id}) → {fault.owner_service}")
    _log_fault(fault.owner_service, fault_id, duration_sec, detail)
    return {"service": fault.owner_service, "fault": fault_id, "category": fault.category,
            "duration_sec": duration_sec, "infra": True, "detail": detail}


def inject_infra_fault(fault: str, duration_sec: int = 45) -> dict:
    return inject_production_fault(fault, duration_sec)


def inject_fault(service: str, fault: str, duration_sec: int = 45) -> dict:
    if fault in PRODUCTION_FAULTS:
        return inject_production_fault(fault, duration_sec)
    container = CONTAINER_MAP.get(service)
    if not container:
        raise ValueError(f"Unknown service '{service}'")
    args_map = {
        "cpu": ["--cpu", "2"], "mem": ["--vm", "2", "--vm-bytes", "200M"],
        "disk": ["--hdd", "2"], "io": ["--io", "4"], "socket": ["--sock", "4"],
        "delay": ["--sock", "8"], "fork": ["--fork", "8"],
    }
    if fault not in args_map:
        raise ValueError(f"Unknown fault '{fault}'")
    _exec_stress(container, args_map[fault], duration_sec)
    _log_fault(service, fault, duration_sec, f"stress-ng on {container}")
    return {"service": service, "fault": fault, "duration_sec": duration_sec, "container": container}


def inject_random(duration_sec: int = 40) -> dict:
    fault_id = random.choice(list(PRODUCTION_FAULTS.keys()))
    return inject_production_fault(fault_id, duration_sec)


def make_injector(fault: str, service: str, duration_sec: int = 60) -> Callable[[], None]:
    if fault in PRODUCTION_FAULTS:
        return lambda: inject_production_fault(fault, duration_sec)
    return lambda: inject_fault(service, fault, duration_sec)


@dataclass
class ChaosState:
    running: bool = False
    thread: threading.Thread | None = None
    interval_sec: float = 25.0
    fault_duration_sec: int = 35
    injections: int = 0


_chaos = ChaosState()


def _chaos_loop(interval: float, duration: int) -> None:
    while _chaos.running:
        try:
            inject_random(duration)
            _chaos.injections += 1
        except Exception as exc:
            print(f"  [chaos] {exc}")
        time.sleep(interval)


def start_chaos(interval_sec: float = 25.0, fault_duration_sec: int = 35) -> dict:
    if _chaos.running:
        return {"status": "already_running", "injections": _chaos.injections}
    _chaos.running = True
    _chaos.thread = threading.Thread(target=_chaos_loop, args=(interval_sec, fault_duration_sec), daemon=True)
    _chaos.thread.start()
    return {"status": "started", "interval_sec": interval_sec}


def stop_chaos() -> dict:
    _chaos.running = False
    return {"status": "stopped", "total_injections": _chaos.injections}


def chaos_status() -> dict:
    return {"running": _chaos.running, "injections": _chaos.injections, "interval_sec": _chaos.interval_sec}


def get_fault_feed(limit: int = 50) -> list[dict]:
    try:
        r = get_redis()
        return [json.loads(x) for x in r.lrange("fault_feed", 0, limit - 1)]
    except Exception:
        return []

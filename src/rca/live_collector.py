"""Live telemetry collector.

Replaces the Replay Engine for real Docker incidents. Scrapes container CPU/mem
via ``docker stats``, tails service logs, and reads loadgen trace lines. Publishes
the same RabbitMQ envelopes the agents already consume.

Typical flow (orchestrated by ``pipeline --live``):
  1. Baseline window — normal traffic, no fault
  2. Inject CPU hog into target service
  3. Anomaly window — continue collecting while fault is active
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Any

from rca.bus import channel, publish
from rca.config import settings

# Live demo containers (must match docker-compose.live.yml).
LIVE_SERVICES = {
    "rca_live_frontend": "frontend",
    "rca_live_checkoutservice": "checkoutservice",
    "rca_live_paymentservice": "paymentservice",
    "rca_live_cartservice": "cartservice",
}

LOG_RE = re.compile(
    r'"service":"([^"]+)".*"level":"([^"]+)".*"message":"([^"]*)"'
)
TRACE_RE = re.compile(
    r"trace request target=(\S+) status=(\S+) duration_ms=([\d.]+)"
)


def _docker_cmd() -> str:
    if os.environ.get("DOCKER"):
        return os.environ["DOCKER"]
    for path in (
        "docker",
        "/Applications/Docker.app/Contents/Resources/bin/docker",
    ):
        if path == "docker" or os.path.isfile(path):
            try:
                subprocess.run([path, "version"], capture_output=True, check=True, timeout=5)
                return path
            except Exception:
                continue
    return "docker"


def _run(cmd: list[str], timeout: float = 10.0) -> str:
    docker = _docker_cmd()
    if cmd[0] == "docker":
        cmd[0] = docker
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=True)
        # docker logs writes to stderr — must merge both streams.
        return (out.stdout or "") + (out.stderr or "")
    except Exception:
        return ""


def _parse_log_line(line: str) -> tuple[str, str, str] | None:
    """Parse a JSON log line from our microservices. Returns (service, level, message)."""
    line = line.strip()
    if not line:
        return None
    # Docker may prefix with timestamp — find JSON object.
    start = line.find("{")
    if start >= 0:
        try:
            obj = json.loads(line[start:])
            return (
                str(obj.get("service", "unknown")),
                str(obj.get("level", "INFO")).upper(),
                str(obj.get("message", "")),
            )
        except Exception:
            pass
    m = LOG_RE.search(line)
    if m:
        return m.group(1), m.group(2).upper(), m.group(3)
    return None


def scrape_metrics() -> dict[str, float]:
    """Return {service_cpu, service_mem, service_latency} from docker stats."""
    names = ",".join(LIVE_SERVICES.keys())
    raw = _run([
        "docker", "stats", "--no-stream", "--format",
        "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}",
        *LIVE_SERVICES.keys(),
    ])
    metrics: dict[str, float] = {}
    for line in raw.splitlines():
        if "|" not in line:
            continue
        name, cpu_s, mem_s = line.split("|", 2)
        svc = LIVE_SERVICES.get(name.strip())
        if not svc:
            continue
        cpu = float(cpu_s.strip().replace("%", "") or 0)
        # MemUsage looks like "12MiB / 7.6GiB" — take used MiB.
        mem_part = mem_s.split("/")[0].strip() if "/" in mem_s else mem_s
        mem = 0.0
        for unit, mult in (("GiB", 1024), ("MiB", 1), ("KiB", 0.001)):
            if unit in mem_part:
                mem = float(mem_part.replace(unit, "").strip()) * mult
                break
        metrics[f"{svc}_cpu"] = round(cpu, 3)
        metrics[f"{svc}_mem"] = round(mem, 3)
    return metrics


def scrape_logs(since_sec: int = 15) -> dict[str, Any]:
    by_service: dict[str, dict[str, int]] = {}
    samples: list[str] = []
    for container, svc in LIVE_SERVICES.items():
        raw = _run(["docker", "logs", "--since", f"{since_sec}s", container], timeout=15)
        for line in raw.splitlines():
            parsed = _parse_log_line(line)
            if parsed:
                s, lvl, msg = parsed
                by_service.setdefault(s, {})
                by_service[s][lvl] = by_service[s].get(lvl, 0) + 1
                if lvl in ("ERROR", "WARN", "WARNING"):
                    samples.append(f"{s}: {msg}")
            elif "ERROR" in line.upper() or "WARN" in line.upper():
                by_service.setdefault(svc, {})
                lvl = "ERROR" if "ERROR" in line.upper() else "WARN"
                by_service[svc][lvl] = by_service[svc].get(lvl, 0) + 1
                samples.append(line[:200])
    total = sum(sum(v.values()) for v in by_service.values())
    return {"total": total, "by_service": by_service, "samples": samples[:8]}


def scrape_traces(since_sec: int = 15) -> dict[str, Any]:
    """Parse loadgen request traces + latency errors from service logs."""
    raw = _run(["docker", "logs", "--since", f"{since_sec}s", "rca_live_loadgen"], timeout=15)
    by_service: dict[str, dict] = {}

    def _bump(svc: str, dur: float, is_error: bool) -> None:
        rec = by_service.setdefault(svc, {"count": 0, "errors": 0, "durations": []})
        rec["count"] += 1
        if is_error:
            rec["errors"] += 1
        rec["durations"].append(dur)

    for line in raw.splitlines():
        # Trace lines live inside JSON message field from loadgen.
        parsed = _parse_log_line(line)
        text = parsed[2] if parsed else line
        m = TRACE_RE.search(text)
        if not m:
            continue
        target, status, dur = m.group(1), m.group(2), float(m.group(3))
        svc = "frontend"
        for name in ("checkoutservice", "paymentservice", "cartservice", "frontend"):
            if name in target:
                svc = name
                break
        _bump(svc, dur, status.startswith(("4", "5")))

    # Also pick up high-latency ERROR lines from service logs as trace evidence.
    for container, svc in LIVE_SERVICES.items():
        raw2 = _run(["docker", "logs", "--since", f"{since_sec}s", container], timeout=15)
        for line in raw2.splitlines():
            parsed = _parse_log_line(line)
            if not parsed:
                continue
            s, lvl, msg = parsed
            if lvl == "ERROR" and "latency" in msg.lower():
                # Synthetic duration from message if present, else default spike.
                dm = re.search(r"(\d+)ms", msg)
                dur = float(dm.group(1)) if dm else 900.0
                _bump(s, dur, True)

    out: dict[str, dict] = {}
    for svc, rec in by_service.items():
        durs = rec["durations"]
        out[svc] = {
            "count": rec["count"],
            "errors": rec["errors"],
            "error_rate": round(rec["errors"] / max(1, rec["count"]), 4),
            "mean_ms": round(sum(durs) / len(durs), 2) if durs else 0.0,
            "p95_ms": round(sorted(durs)[int(len(durs) * 0.95)] if durs else 0, 2),
        }
    return out


def collect_window(window_seconds: int) -> tuple[dict, dict, dict]:
    metrics = scrape_metrics()
    logs = scrape_logs(since_sec=window_seconds)
    traces_raw = scrape_traces(since_sec=window_seconds)
    return metrics, logs, traces_raw


def publish_window(
    ch, run_id: str, case_id: str, sim_time: int,
    window_seconds: int, metrics: dict, logs: dict, traces_raw: dict,
) -> int:
    ws, we = sim_time, sim_time + window_seconds
    n = 0
    # Always publish all three modalities so every agent receives windows.
    publish(ch, "metrics", {"window_start": ws, "window_end": we, "metrics": metrics or {}},
            run_id=run_id, case_id=case_id, sim_time=ws)
    n += 1
    publish(ch, "logs", {
        "window_start": ws, "window_end": we,
        "total": logs.get("total", 0),
        "by_service": logs.get("by_service", {}),
        "samples": logs.get("samples", []),
    }, run_id=run_id, case_id=case_id, sim_time=ws)
    n += 1
    publish(ch, "traces", {"window_start": ws, "window_end": we, "by_service": traces_raw or {}},
            run_id=run_id, case_id=case_id, sim_time=ws)
    n += 1
    return n


def run_live_collection(
    run_id: str,
    case_id: str,
    *,
    baseline_sec: int = 30,
    anomaly_sec: int = 45,
    window_seconds: int | None = None,
    inject_fn=None,
) -> int:
    """Collect baseline -> inject fault -> collect anomaly. Returns event count."""
    window_seconds = window_seconds or settings.replay_window_seconds
    total_events = 0
    t0 = int(time.time())

    with channel() as ch:
        n_windows = (baseline_sec + anomaly_sec) // window_seconds
        for modality in ("metrics", "logs", "traces"):
            publish(ch, modality, {"n_windows": n_windows, "window_seconds": window_seconds},
                    run_id=run_id, case_id=case_id, event_type="start", sim_time=t0)

        # Phase 1: baseline
        print(f"  [live] baseline collection ({baseline_sec}s)...")
        baseline_end = time.time() + baseline_sec
        while time.time() < baseline_end:
            sim = int(time.time())
            m, lg, tr = collect_window(window_seconds)
            total_events += publish_window(ch, run_id, case_id, sim, window_seconds, m, lg, tr)
            time.sleep(window_seconds)

        # Phase 2: inject fault
        if inject_fn:
            print(f"  [live] injecting fault...")
            inject_fn()

        # Phase 3: anomaly window
        print(f"  [live] anomaly collection ({anomaly_sec}s)...")
        anomaly_end = time.time() + anomaly_sec
        while time.time() < anomaly_end:
            sim = int(time.time())
            m, lg, tr = collect_window(window_seconds)
            total_events += publish_window(ch, run_id, case_id, sim, window_seconds, m, lg, tr)
            time.sleep(window_seconds)

        for modality in ("metrics", "logs", "traces"):
            publish(ch, modality, {"emitted": total_events},
                    run_id=run_id, case_id=case_id, event_type="end", sim_time=int(time.time()))

    return total_events

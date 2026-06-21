"""Fetch / prepare the RCAEval RE2-OB dataset under DATA_DIR.

Modes:
  (default)      Download RE2-OB via the official RCAEval library (large, multi-GB).
  --synthetic    Generate a small synthetic case folder so the whole pipeline can be
                 exercised offline without the multi-GB download.
  --list         List case folders currently available under the data dir.

Usage:
  python scripts/download_data.py                       # real download
  python scripts/download_data.py --synthetic           # offline sample
  python scripts/download_data.py --synthetic --service checkoutservice --fault cpu
  python scripts/download_data.py --list
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Make `rca` importable when run directly (python scripts/download_data.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np
import pandas as pd

from rca.config import settings

# Online Boutique services (RE2-OB) + their typical CPU/mem/latency baselines.
OB_SERVICES = [
    "adservice",
    "cartservice",
    "checkoutservice",
    "currencyservice",
    "emailservice",
    "frontend",
    "paymentservice",
    "productcatalogservice",
    "recommendationservice",
    "shippingservice",
]

# A plausible call graph used only to make synthetic traces/propagation realistic.
OB_EDGES = [
    ("frontend", "adservice"),
    ("frontend", "cartservice"),
    ("frontend", "checkoutservice"),
    ("frontend", "currencyservice"),
    ("frontend", "productcatalogservice"),
    ("frontend", "recommendationservice"),
    ("frontend", "shippingservice"),
    ("checkoutservice", "cartservice"),
    ("checkoutservice", "paymentservice"),
    ("checkoutservice", "shippingservice"),
    ("checkoutservice", "emailservice"),
    ("checkoutservice", "currencyservice"),
    ("checkoutservice", "productcatalogservice"),
    ("recommendationservice", "productcatalogservice"),
]


def _real_download() -> None:
    try:
        from RCAEval.utility import download_re2_dataset  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on optional pkg
        print(
            "Could not import RCAEval. Install it first:\n"
            "  pip install RCAEval[default]\n"
            "or download RE2 manually from https://zenodo.org/records/14590730 "
            f"into {settings.data_path}.\n\nUnderlying error: {exc}"
        )
        sys.exit(1)
    print(f"Downloading RE2 dataset into ./data (this can take a while)...")
    download_re2_dataset()
    print("Done. Look under ./data for the RE2-OB case folders.")


def _affected_services(root_cause: str) -> list[str]:
    """Root cause plus its immediate upstream callers (fault tends to propagate up)."""
    affected = {root_cause}
    for src, dst in OB_EDGES:
        if dst == root_cause:
            affected.add(src)
    return sorted(affected)


def generate_synthetic_case(
    data_root: Path,
    service: str = "checkoutservice",
    fault: str = "cpu",
    rep: int = 1,
    duration_min: int = 10,
    seed: int = 7,
) -> Path:
    """Create data/re2-ob/{service}_{fault}/{rep}/ with normal+anomaly telemetry."""
    rng = np.random.default_rng(seed)
    case_dir = data_root / "re2-ob" / f"{service}_{fault}" / str(rep)
    case_dir.mkdir(parents=True, exist_ok=True)

    now = int(time.time())
    total_s = duration_min * 60
    start = now - total_s
    inject = start + total_s // 2  # fault injected at the midpoint
    times = list(range(start, start + total_s))
    affected = _affected_services(service)

    # ---- metrics.json: one row per second, columns "<service>_<metric>" ----
    metric_rows = []
    for t in times:
        post = t >= inject
        row = {"time": t}
        for svc in OB_SERVICES:
            base_cpu = 12.0 + rng.normal(0, 1.5)
            base_mem = 180.0 + rng.normal(0, 8)
            base_lat = 25.0 + rng.normal(0, 3)
            if post and svc in affected:
                escalation = 1.0 + 0.6 * (svc == service)  # root cause hit hardest
                if fault == "cpu":
                    base_cpu += rng.normal(70, 8) * escalation
                    base_lat += rng.normal(40, 6) * escalation
                elif fault == "mem":
                    base_mem += rng.normal(400, 40) * escalation
                    base_lat += rng.normal(30, 5) * escalation
                else:  # delay/loss/socket/disk: latency-dominant
                    base_lat += rng.normal(60, 8) * escalation
            row[f"{svc}_cpu"] = round(max(0.0, base_cpu), 3)
            row[f"{svc}_mem"] = round(max(0.0, base_mem), 3)
            row[f"{svc}_latency"] = round(max(0.0, base_lat), 3)
        metric_rows.append(row)
    metrics_df = pd.DataFrame(metric_rows)
    metrics_df.to_json(case_dir / "metrics.json", orient="records")

    # ---- logs.csv ----
    log_rows = []
    for t in times:
        post = t >= inject
        for svc in OB_SERVICES:
            # Steady trickle of INFO logs.
            if rng.random() < 0.25:
                log_rows.append((t, svc, "INFO", f"{svc} handled request ok"))
            if post and svc in affected and rng.random() < (0.5 if svc == service else 0.2):
                level = "ERROR" if svc == service else "WARN"
                if fault == "redis":
                    msg = {
                        service: "Redis connection refused: rca_redis:6379 — cache unavailable",
                        "checkoutservice": "downstream cartservice failed: cart cache unavailable",
                        "frontend": "checkout request failed: upstream cartservice error",
                    }.get(svc, f"{svc}: redis dependency degraded")
                elif fault == "redis_mem":
                    msg = {
                        service: "Redis OOM: maxmemory reached, keys evicted — cache miss storm",
                        "checkoutservice": "cart read timeout waiting on redis-backed cache",
                    }.get(svc, f"{svc}: cache latency elevated")
                else:
                    msg = {
                        "cpu": "high cpu utilisation, request throttled",
                        "mem": "OutOfMemory: heap exhausted — pod memory pressure",
                        "delay": "downstream timeout exceeded",
                        "loss": "connection reset by peer",
                        "socket": "too many open sockets",
                        "disk": "disk write latency high",
                    }.get(fault, "degraded performance detected")
                log_rows.append((t, svc, level, f"{svc}: {msg}"))
    logs_df = pd.DataFrame(log_rows, columns=["time", "service", "level", "message"])
    logs_df.to_csv(case_dir / "logs.csv", index=False)

    # ---- traces.csv ----
    trace_rows = []
    for t in times:
        post = t >= inject
        for src, dst in OB_EDGES:
            if rng.random() < 0.4:
                dur = 20.0 + rng.normal(0, 4)
                status = "200"
                if post and dst in affected:
                    dur += rng.normal(80, 12) * (1.5 if dst == service else 1.0)
                    if rng.random() < (0.3 if dst == service else 0.1):
                        status = "500"
                trace_rows.append((t, dst, f"{src}->{dst}", round(max(1.0, dur), 2), status))
    traces_df = pd.DataFrame(
        trace_rows, columns=["time", "service", "operation", "duration_ms", "status"]
    )
    traces_df.to_csv(case_dir / "traces.csv", index=False)

    # ---- inject_time.txt ----
    (case_dir / "inject_time.txt").write_text(str(inject))

    print(f"Synthetic case written to: {case_dir}")
    print(f"  root cause service: {service} | fault: {fault} | inject_time: {inject}")
    return case_dir


def list_cases(data_root: Path) -> None:
    if not data_root.exists():
        print(f"No data directory yet at {data_root}")
        return
    found = sorted(p.parent for p in data_root.rglob("inject_time.txt"))
    if not found:
        print(f"No case folders found under {data_root}")
        return
    print(f"Available cases under {data_root}:")
    for case in found:
        rel = case.relative_to(data_root)
        print(f"  {rel}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare the RCAEval RE2-OB dataset")
    parser.add_argument("--synthetic", action="store_true", help="generate a synthetic case")
    parser.add_argument("--list", action="store_true", help="list available case folders")
    parser.add_argument("--service", default="checkoutservice")
    parser.add_argument(
        "--fault", default="cpu",
        choices=["cpu", "mem", "disk", "delay", "loss", "socket", "redis", "redis_mem"],
    )
    parser.add_argument("--rep", type=int, default=1)
    args = parser.parse_args()

    data_root = settings.data_path
    data_root.mkdir(parents=True, exist_ok=True)

    if args.list:
        list_cases(data_root)
    elif args.synthetic:
        generate_synthetic_case(data_root, service=args.service, fault=args.fault, rep=args.rep)
    else:
        _real_download()


if __name__ == "__main__":
    main()

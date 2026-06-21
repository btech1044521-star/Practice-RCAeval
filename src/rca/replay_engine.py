"""Replay Engine.

Streams an incident snapshot to RabbitMQ as if the failure were unfolding live.
Telemetry is chunked into fixed-width time windows; for each window we publish one
aggregated event per modality (metrics / logs / traces). Agents never see the
injection time, so the first windows naturally act as the "static training" baseline
and later windows are the live anomaly to diagnose.

Run standalone:
    python -m rca.replay_engine --case checkoutservice_cpu/1
"""
from __future__ import annotations

import argparse
import math
import time
import uuid

import numpy as np
import pandas as pd

from rca.bus import channel, publish
from rca.config import settings
from rca.snapshot import IncidentSnapshot, load_snapshot


def _f(x) -> float:
    try:
        v = float(x)
        return 0.0 if (math.isnan(v) or math.isinf(v)) else round(v, 4)
    except Exception:
        return 0.0


def _metrics_payload(df: pd.DataFrame, start: int, end: int) -> dict | None:
    win = df[(df["time"] >= start) & (df["time"] < end)]
    if win.empty:
        return None
    cols = [c for c in win.columns if c != "time"]
    means = {c: _f(win[c].mean()) for c in cols}
    return {"window_start": start, "window_end": end, "metrics": means}


def _logs_payload(df: pd.DataFrame, start: int, end: int) -> dict | None:
    win = df[(df["time"] >= start) & (df["time"] < end)]
    if win.empty:
        return None
    by_service: dict[str, dict[str, int]] = {}
    for (svc, lvl), n in win.groupby(["service", "level"]).size().items():
        by_service.setdefault(str(svc), {})[str(lvl)] = int(n)
    samples = (
        win[win["level"].isin(["ERROR", "WARN", "FATAL"])]["message"].head(8).tolist()
    )
    return {
        "window_start": start,
        "window_end": end,
        "total": int(len(win)),
        "by_service": by_service,
        "samples": samples,
    }


def _traces_payload(df: pd.DataFrame, start: int, end: int) -> dict | None:
    win = df[(df["time"] >= start) & (df["time"] < end)]
    if win.empty:
        return None
    by_service: dict[str, dict[str, float]] = {}
    for svc, grp in win.groupby("service"):
        durations = pd.to_numeric(grp["duration_ms"], errors="coerce").dropna()
        errors = grp["status"].astype(str).str.startswith(("4", "5")).sum()
        by_service[str(svc)] = {
            "count": int(len(grp)),
            "errors": int(errors),
            "error_rate": _f(errors / max(1, len(grp))),
            "mean_ms": _f(durations.mean()) if len(durations) else 0.0,
            "p95_ms": _f(np.percentile(durations, 95)) if len(durations) else 0.0,
        }
    return {"window_start": start, "window_end": end, "by_service": by_service}


def replay(snapshot: IncidentSnapshot, run_id: str, ch,
           speedup: float | None = None, window_seconds: int | None = None) -> int:
    speedup = settings.replay_speedup if speedup is None else speedup
    window_seconds = settings.replay_window_seconds if window_seconds is None else window_seconds

    start_t, end_t = snapshot.time_bounds()
    case_id = snapshot.case_id
    n_windows = max(1, math.ceil((end_t - start_t) / window_seconds))

    # Tell agents a new incident is starting so they reset per-run state.
    for modality in ("metrics", "logs", "traces"):
        publish(ch, modality, {"n_windows": n_windows, "window_seconds": window_seconds},
                run_id=run_id, case_id=case_id, event_type="start", sim_time=start_t)

    sleep_per_window = 0.0 if speedup <= 0 else window_seconds / speedup
    emitted = 0
    for i in range(n_windows):
        ws = start_t + i * window_seconds
        we = ws + window_seconds
        m = _metrics_payload(snapshot.metrics_df, ws, we)
        if m:
            publish(ch, "metrics", m, run_id=run_id, case_id=case_id, sim_time=ws)
            emitted += 1
        lg = _logs_payload(snapshot.logs_df, ws, we)
        if lg:
            publish(ch, "logs", lg, run_id=run_id, case_id=case_id, sim_time=ws)
            emitted += 1
        tr = _traces_payload(snapshot.traces_df, ws, we)
        if tr:
            publish(ch, "traces", tr, run_id=run_id, case_id=case_id, sim_time=ws)
            emitted += 1
        if sleep_per_window:
            time.sleep(sleep_per_window)

    # End-of-incident signal closes each agent's stream.
    for modality in ("metrics", "logs", "traces"):
        publish(ch, modality, {"emitted": emitted}, run_id=run_id, case_id=case_id,
                event_type="end", sim_time=end_t)
    return emitted


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay an incident snapshot to RabbitMQ")
    parser.add_argument("--case", required=True, help="case folder, e.g. checkoutservice_cpu/1")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--speedup", type=float, default=None)
    parser.add_argument("--window", type=int, default=None)
    args = parser.parse_args()

    case_path = settings.data_path / settings.dataset / args.case
    snapshot = load_snapshot(case_path)
    run_id = args.run_id or f"run-{uuid.uuid4().hex[:8]}"
    print(f"Replaying {snapshot.case_id} as run {run_id} "
          f"(speedup={args.speedup or settings.replay_speedup})")
    with channel() as ch:
        emitted = replay(snapshot, run_id, ch, speedup=args.speedup, window_seconds=args.window)
    print(f"Replay complete: {emitted} events published for run {run_id}")


if __name__ == "__main__":
    main()

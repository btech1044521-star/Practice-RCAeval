"""Incident snapshot loading.

A "snapshot" is one RCAEval case folder: `{service}_{fault}/{rep}/` containing
metrics, logs, traces and an `inject_time.txt`. RCAEval files come in a few shapes
(metrics.json vs simple_metrics.csv vs data.csv; varying column names), so the loader
normalizes everything into a single `IncidentSnapshot` with tidy DataFrames:

    metrics_df: columns = ["time", <numeric metric columns...>]
    logs_df:    columns = ["time", "service", "level", "message"]
    traces_df:  columns = ["time", "service", "operation", "duration_ms", "status"]

Each metric column is conventionally named "<service>_<metric>" (RCAEval convention).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd

# Fault types present in RE2 (+ synthetic infra scenarios).
FAULT_TYPES = ["cpu", "mem", "disk", "delay", "loss", "socket", "redis", "redis_mem"]


@dataclass
class IncidentSnapshot:
    case_id: str  # e.g. "checkoutservice_cpu/1"
    path: Path
    inject_time: int
    root_cause_service: Optional[str]
    fault_type: Optional[str]
    metrics_df: pd.DataFrame
    logs_df: pd.DataFrame
    traces_df: pd.DataFrame
    services: list[str] = field(default_factory=list)

    @property
    def has_metrics(self) -> bool:
        return not self.metrics_df.empty

    @property
    def has_logs(self) -> bool:
        return not self.logs_df.empty

    @property
    def has_traces(self) -> bool:
        return not self.traces_df.empty

    def window(self, df: pd.DataFrame, start: int, end: int) -> pd.DataFrame:
        if df.empty or "time" not in df.columns:
            return df
        return df[(df["time"] >= start) & (df["time"] < end)]

    def time_bounds(self) -> tuple[int, int]:
        times = []
        for df in (self.metrics_df, self.logs_df, self.traces_df):
            if not df.empty and "time" in df.columns and len(df):
                times.append(int(df["time"].min()))
                times.append(int(df["time"].max()))
        if not times:
            return self.inject_time - 300, self.inject_time + 300
        return min(times), max(times)


# --------------------------------------------------------------------------- #
# Helpers for normalizing heterogeneous column names.
# --------------------------------------------------------------------------- #
_TIME_CANDIDATES = ["time", "timestamp", "ts", "startTime", "start_time", "@timestamp"]
_SERVICE_CANDIDATES = ["service", "serviceName", "service_name", "container", "cmdb_id", "pod"]
_MESSAGE_CANDIDATES = ["message", "msg", "log", "body", "content"]
_LEVEL_CANDIDATES = ["level", "severity", "log_level", "loglevel"]
_OPERATION_CANDIDATES = ["operation", "operationName", "operation_name", "endpoint", "span_name"]
_DURATION_CANDIDATES = ["duration", "duration_ms", "latency", "elapsed", "duration_micros"]
_STATUS_CANDIDATES = ["status", "statusCode", "status_code", "http_status", "code"]


def _first_present(columns, candidates) -> Optional[str]:
    lower = {c.lower(): c for c in columns}
    for cand in candidates:
        if cand.lower() in lower:
            return lower[cand.lower()]
    return None


def _coerce_time_to_seconds(series: pd.Series) -> pd.Series:
    """Normalize a time column to integer unix seconds.

    Handles unix seconds, milliseconds, microseconds and datetime strings.
    """
    if pd.api.types.is_numeric_dtype(series):
        s = series.astype("float64")
        median = s.dropna().median() if len(s.dropna()) else 0
        # Heuristics on magnitude: ms ~1e12, us ~1e15, seconds ~1e9.
        if median > 1e17:  # nanoseconds
            s = s / 1e9
        elif median > 1e14:  # microseconds
            s = s / 1e6
        elif median > 1e11:  # milliseconds
            s = s / 1e3
        return s.round().astype("int64")
    # Datetime-like strings.
    dt = pd.to_datetime(series, errors="coerce", utc=True)
    # Use numpy to avoid version-specific tz-aware .view/.astype pitfalls.
    ns = dt.to_numpy(dtype="datetime64[ns]").astype("int64")
    return pd.Series(ns // 1_000_000_000, index=series.index).astype("int64")


def _read_table(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    try:
        if path.suffix == ".json":
            return _read_json_df(path)
        return pd.read_csv(path)
    except Exception:
        try:
            return pd.read_csv(path, on_bad_lines="skip")
        except Exception:
            return pd.DataFrame()


def _read_json_df(path: Path) -> pd.DataFrame:
    text = path.read_text()
    # Try the common pandas orientations, then line-delimited JSON.
    for kwargs in ({}, {"orient": "split"}, {"orient": "records"}, {"lines": True}):
        try:
            df = pd.read_json(path, **kwargs)
            if isinstance(df, pd.DataFrame) and not df.empty:
                return df
        except Exception:
            continue
    # Last resort: parse raw object/array.
    try:
        obj = json.loads(text)
        return pd.json_normalize(obj)
    except Exception:
        return pd.DataFrame()


# --------------------------------------------------------------------------- #
# Per-modality normalizers.
# --------------------------------------------------------------------------- #
def normalize_metrics(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["time"])
    time_col = _first_present(df.columns, _TIME_CANDIDATES)
    if time_col is None:
        # Treat the index as a synthetic per-second clock.
        df = df.reset_index().rename(columns={"index": "time"})
        time_col = "time"
    out = df.copy()
    out["time"] = _coerce_time_to_seconds(out[time_col])
    if time_col != "time":
        out = out.drop(columns=[time_col], errors="ignore")
    # Keep only numeric metric columns alongside time.
    numeric = out.select_dtypes(include="number").columns.tolist()
    keep = ["time"] + [c for c in numeric if c != "time"]
    out = out[keep].dropna(axis=1, how="all")
    return out.sort_values("time").reset_index(drop=True)


def normalize_logs(df: pd.DataFrame) -> pd.DataFrame:
    cols = ["time", "service", "level", "message"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    time_col = _first_present(df.columns, _TIME_CANDIDATES)
    svc_col = _first_present(df.columns, _SERVICE_CANDIDATES)
    msg_col = _first_present(df.columns, _MESSAGE_CANDIDATES)
    lvl_col = _first_present(df.columns, _LEVEL_CANDIDATES)
    out = pd.DataFrame()
    out["time"] = _coerce_time_to_seconds(df[time_col]) if time_col else range(len(df))
    out["service"] = df[svc_col].astype(str) if svc_col else "unknown"
    out["level"] = df[lvl_col].astype(str).str.upper() if lvl_col else "INFO"
    out["message"] = df[msg_col].astype(str) if msg_col else df.astype(str).agg(" ".join, axis=1)
    return out.sort_values("time").reset_index(drop=True)


def normalize_traces(df: pd.DataFrame) -> pd.DataFrame:
    cols = ["time", "service", "operation", "duration_ms", "status"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    time_col = _first_present(df.columns, _TIME_CANDIDATES)
    svc_col = _first_present(df.columns, _SERVICE_CANDIDATES)
    op_col = _first_present(df.columns, _OPERATION_CANDIDATES)
    dur_col = _first_present(df.columns, _DURATION_CANDIDATES)
    st_col = _first_present(df.columns, _STATUS_CANDIDATES)
    out = pd.DataFrame()
    out["time"] = _coerce_time_to_seconds(df[time_col]) if time_col else range(len(df))
    out["service"] = df[svc_col].astype(str) if svc_col else "unknown"
    out["operation"] = df[op_col].astype(str) if op_col else ""
    if dur_col:
        dur = pd.to_numeric(df[dur_col], errors="coerce")
        # Convert microseconds to ms when values look like micros.
        if dur.dropna().median() > 1e5:
            dur = dur / 1000.0
        out["duration_ms"] = dur.fillna(0.0)
    else:
        out["duration_ms"] = 0.0
    out["status"] = df[st_col].astype(str) if st_col else "200"
    return out.sort_values("time").reset_index(drop=True)


def _infer_services(metrics_df, logs_df, traces_df) -> list[str]:
    services: set[str] = set()
    for col in metrics_df.columns:
        if col == "time":
            continue
        # Metric columns look like "<service>_<metric>".
        m = re.match(r"([a-zA-Z][a-zA-Z0-9\-]*?)_", col)
        if m:
            services.add(m.group(1))
    for df in (logs_df, traces_df):
        if "service" in df.columns:
            services.update(str(s) for s in df["service"].unique() if s and s != "unknown")
    return sorted(services)


def parse_case_id(case_path: Path, data_root: Path) -> tuple[str, Optional[str], Optional[str]]:
    """Return (case_id, root_cause_service, fault_type) from a case folder path."""
    try:
        rel = case_path.relative_to(data_root)
    except ValueError:
        rel = case_path
    parts = rel.parts
    case_id = "/".join(parts[-2:]) if len(parts) >= 2 else rel.name
    # Folder name like "checkoutservice_cpu".
    folder = case_path.parent.name if case_path.name.isdigit() else case_path.name
    root_cause, fault = None, None
    for ft in sorted(FAULT_TYPES, key=len, reverse=True):
        if folder.endswith(f"_{ft}"):
            fault = ft
            root_cause = folder[: -(len(ft) + 1)]
            break
    return case_id, root_cause, fault


def load_snapshot(case_path: str | Path, data_root: str | Path | None = None) -> IncidentSnapshot:
    case_path = Path(case_path).resolve()
    if not case_path.exists():
        raise FileNotFoundError(f"Case folder not found: {case_path}")
    data_root = Path(data_root).resolve() if data_root else case_path.parents[2]

    inject_file = case_path / "inject_time.txt"
    if inject_file.exists():
        inject_time = int(float(inject_file.read_text().strip().split()[0]))
    else:
        inject_time = 0

    # Metrics: try the known filenames in priority order.
    metrics_raw = pd.DataFrame()
    for name in ("metrics.json", "simple_metrics.csv", "metrics.csv", "data.csv"):
        metrics_raw = _read_table(case_path / name)
        if not metrics_raw.empty:
            break

    logs_raw = _read_table(case_path / "logs.csv")
    if logs_raw.empty:
        logs_raw = _read_table(case_path / "log.csv")
    traces_raw = _read_table(case_path / "traces.csv")

    metrics_df = normalize_metrics(metrics_raw)
    logs_df = normalize_logs(logs_raw)
    traces_df = normalize_traces(traces_raw)

    case_id, root_cause, fault = parse_case_id(case_path, data_root)
    if inject_time == 0 and not metrics_df.empty:
        # Default the injection point to the midpoint of the series.
        inject_time = int(metrics_df["time"].median())

    services = _infer_services(metrics_df, logs_df, traces_df)

    return IncidentSnapshot(
        case_id=case_id,
        path=case_path,
        inject_time=inject_time,
        root_cause_service=root_cause,
        fault_type=fault,
        metrics_df=metrics_df,
        logs_df=logs_df,
        traces_df=traces_df,
        services=services,
    )

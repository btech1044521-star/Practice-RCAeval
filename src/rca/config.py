"""Central, environment-driven configuration for the RCA Eval Agent.

All services (replay engine, agents, merge, dashboard) import `settings` from
here so connection details live in exactly one place.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root = two levels up from this file (src/rca/config.py -> repo root).
REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # RabbitMQ
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "rca"
    rabbitmq_password: str = "rca"
    rabbitmq_exchange: str = "rca.telemetry"

    # Redis
    redis_host: str = "localhost"
    redis_port: int = 6380
    redis_db: int = 0

    # Postgres
    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_user: str = "rca"
    postgres_password: str = "rca"
    postgres_db: str = "rca"

    # Ollama (legacy summaries — disabled when SLM planner is used)
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    ollama_enabled: bool = True

    # SLM planner (small model for KG next-node routing)
    slm_model: str = "qwen2.5:1.5b"
    slm_enabled: bool = True

    # Investigation engine: graph (Neo4j hypothesis tree) | linear (legacy walk)
    investigation_engine: str = "graph"

    # Mock infra plane (local Docker — AWS, Postgres, DNS, TLS, etc.)
    mock_infra_url: str = "http://localhost:4566"

    # Neo4j knowledge graph (primary when enabled)
    neo4j_enabled: bool = True
    neo4j_uri: str = ""
    neo4j_host: str = "localhost"
    neo4j_http_url: str = "http://localhost:7474"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "rca-local-graph"

    # Observability pipeline — Datadog alerts → SQS → RCA agent (no fault injection)
    observability_mode: bool = True
    failure_pipeline: str = "sqs"  # sqs | direct

    # AWS SQS (LocalStack locally)
    sqs_enabled: bool = True
    sqs_endpoint_url: str = "http://localhost:4567"
    sqs_region: str = "us-east-1"
    sqs_failure_queue: str = "rca-failure-events"
    aws_access_key_id: str = "test"
    aws_secret_access_key: str = "test"

    # Datadog (optional — paid; use builtin or Prometheus for free)
    datadog_api_key: str = ""
    datadog_app_key: str = ""
    datadog_site: str = "datadoghq.com"
    datadog_webhook_secret: str = "rca-local-dd"

    # Free built-in monitor (default — health + logs → SQS)
    builtin_monitor_enabled: bool = True
    builtin_health_poll_sec: int = 15

    @property
    def mock_aws_url(self) -> str:
        return self.mock_infra_url

    # Dataset
    data_dir: str = "data"
    dataset: str = "re2-ob"

    # Replay engine
    replay_speedup: float = 60.0
    replay_window_seconds: int = 15

    # Live demo (real Docker CPU hog)
    live_baseline_sec: int = 30
    live_anomaly_sec: int = 45
    live_fault_duration_sec: int = 60

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        return p if p.is_absolute() else REPO_ROOT / p

    @property
    def postgres_url(self) -> str:
        return (
            f"postgresql+pg8000://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

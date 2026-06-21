"""RabbitMQ messaging layer.

Topology: a single topic exchange (default ``rca.telemetry``). The Replay Engine
publishes telemetry events with one of three routing keys:

    metrics | logs | traces

Each agent declares its own durable queue bound to its routing key and consumes from
it. Control signals (e.g. end-of-incident) are sent on the same routing key with
``event_type == "end"`` so every agent sees the end of the stream it cares about.

Message envelope (JSON):
    {
      "run_id": "...",
      "case_id": "checkoutservice_cpu/1",
      "modality": "metrics" | "logs" | "traces",
      "event_type": "data" | "start" | "end",
      "sim_time": <int unix seconds>,
      "payload": {...},
    }
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Callable, Iterable

import pika

from rca.config import settings

ROUTING_KEYS = {"metrics": "metrics", "logs": "logs", "traces": "traces"}
QUEUE_NAMES = {"metrics": "agent.metrics", "logs": "agent.log", "traces": "agent.trace"}


def _params() -> pika.ConnectionParameters:
    credentials = pika.PlainCredentials(settings.rabbitmq_user, settings.rabbitmq_password)
    return pika.ConnectionParameters(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port,
        credentials=credentials,
        heartbeat=600,
        blocked_connection_timeout=300,
        connection_attempts=3,
        retry_delay=2,
    )


def connect() -> pika.BlockingConnection:
    return pika.BlockingConnection(_params())


def declare_topology(channel) -> None:
    """Idempotently declare the exchange and the three agent queues."""
    channel.exchange_declare(
        exchange=settings.rabbitmq_exchange, exchange_type="topic", durable=True
    )
    for modality, queue in QUEUE_NAMES.items():
        channel.queue_declare(queue=queue, durable=True)
        channel.queue_bind(
            queue=queue, exchange=settings.rabbitmq_exchange, routing_key=ROUTING_KEYS[modality]
        )


@contextmanager
def channel():
    """Context manager yielding a ready-to-use channel with topology declared."""
    conn = connect()
    try:
        ch = conn.channel()
        declare_topology(ch)
        yield ch
    finally:
        try:
            conn.close()
        except Exception:
            pass


def publish(ch, modality: str, payload: dict, run_id: str, case_id: str,
            event_type: str = "data", sim_time: int | None = None) -> None:
    envelope = {
        "run_id": run_id,
        "case_id": case_id,
        "modality": modality,
        "event_type": event_type,
        "sim_time": int(sim_time if sim_time is not None else time.time()),
        "payload": payload,
    }
    ch.basic_publish(
        exchange=settings.rabbitmq_exchange,
        routing_key=ROUTING_KEYS[modality],
        body=json.dumps(envelope).encode("utf-8"),
        properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
    )


def consume(modality: str, on_message: Callable[[dict], None],
            stop_on_end: bool = True) -> None:
    """Block-consume one modality's queue, invoking ``on_message`` per envelope.

    When ``stop_on_end`` is set, the consumer returns after receiving an
    ``event_type == "end"`` message (the Replay Engine's end-of-incident signal).
    """
    conn = connect()
    ch = conn.channel()
    declare_topology(ch)
    queue = QUEUE_NAMES[modality]
    ch.basic_qos(prefetch_count=50)

    def _callback(channel, method, properties, body):
        try:
            envelope = json.loads(body)
        except Exception:
            channel.basic_ack(delivery_tag=method.delivery_tag)
            return
        try:
            on_message(envelope)
        finally:
            channel.basic_ack(delivery_tag=method.delivery_tag)
        if stop_on_end and envelope.get("event_type") == "end":
            channel.stop_consuming()

    ch.basic_consume(queue=queue, on_message_callback=_callback)
    try:
        ch.start_consuming()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def purge_queues(modalities: Iterable[str] | None = None) -> None:
    """Clear stale messages from agent queues (used at the start of a run)."""
    mods = list(modalities) if modalities else list(QUEUE_NAMES)
    with channel() as ch:
        for m in mods:
            try:
                ch.queue_purge(QUEUE_NAMES[m])
            except Exception:
                pass

"""AWS SQS failure event bus (LocalStack in local dev)."""
from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Callable, Optional

from rca.config import settings

log = logging.getLogger(__name__)

FAILURE_EVENT_SCHEMA = {
    "event_id": "uuid",
    "source": "datadog|logs|manual",
    "alert_id": "optional",
    "monitor_name": "optional",
    "service": "checkoutservice",
    "severity": "critical|warning|info",
    "message": "human readable",
    "tags": [],
    "fault_hint": "optional fault id for KG entry",
    "ts": "unix float",
}


def _client():
    import boto3
    return boto3.client(
        "sqs",
        region_name=settings.sqs_region,
        endpoint_url=settings.sqs_endpoint_url or None,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
    )


def available() -> bool:
    if not settings.sqs_enabled:
        return False
    try:
        _client().list_queues(MaxResults=1)
        return True
    except Exception as exc:
        log.debug("SQS unavailable: %s", exc)
        return False


def ensure_queue() -> str:
    """Create failure queue if missing; return queue URL."""
    qname = settings.sqs_failure_queue
    sqs = _client()
    try:
        resp = sqs.get_queue_url(QueueName=qname)
        return resp["QueueUrl"]
    except Exception:
        resp = sqs.create_queue(
            QueueName=qname,
            Attributes={
                "VisibilityTimeout": "60",
                "MessageRetentionPeriod": "86400",
            },
        )
        log.info("Created SQS queue %s", qname)
        return resp["QueueUrl"]


def publish_failure_event(event: dict[str, Any]) -> dict[str, Any]:
    """Enqueue a failure event. Returns envelope with message_id."""
    payload = {
        "event_id": event.get("event_id") or f"evt-{uuid.uuid4().hex[:12]}",
        "source": event.get("source", "manual"),
        "alert_id": event.get("alert_id"),
        "monitor_name": event.get("monitor_name"),
        "service": event.get("service", ""),
        "severity": event.get("severity", "warning"),
        "message": event.get("message", ""),
        "tags": event.get("tags") or [],
        "fault_hint": event.get("fault_hint"),
        "ts": event.get("ts", time.time()),
    }
    if not settings.sqs_enabled:
        return {"queued": False, "event": payload, "reason": "sqs_disabled"}

    url = ensure_queue()
    body = json.dumps(payload)
    resp = _client().send_message(QueueUrl=url, MessageBody=body)
    return {"queued": True, "message_id": resp.get("MessageId"), "event": payload}


def receive_failure_events(max_messages: int = 5, wait_sec: int = 2) -> list[dict[str, Any]]:
    if not available():
        return []
    url = ensure_queue()
    resp = _client().receive_message(
        QueueUrl=url,
        MaxNumberOfMessages=min(max_messages, 10),
        WaitTimeSeconds=min(wait_sec, 20),
        MessageAttributeNames=["All"],
    )
    out: list[dict[str, Any]] = []
    for msg in resp.get("Messages", []):
        try:
            event = json.loads(msg["Body"])
            event["_receipt_handle"] = msg["ReceiptHandle"]
            event["_message_id"] = msg["MessageId"]
            out.append(event)
        except Exception:
            pass
    return out


def ack_event(event: dict[str, Any]) -> None:
    handle = event.get("_receipt_handle")
    if not handle or not available():
        return
    url = ensure_queue()
    _client().delete_message(QueueUrl=url, ReceiptHandle=handle)


def poll_loop(handler: Callable[[dict[str, Any]], None], *, stop_flag: Callable[[], bool]) -> None:
    """Long-poll SQS and dispatch failure events."""
    while not stop_flag():
        try:
            for event in receive_failure_events(max_messages=5, wait_sec=5):
                if stop_flag():
                    break
                try:
                    handler(event)
                    ack_event(event)
                except Exception as exc:
                    log.warning("SQS handler error: %s", exc)
        except Exception as exc:
            log.debug("SQS poll error: %s", exc)
            time.sleep(3)

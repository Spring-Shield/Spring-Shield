"""The sole RabbitMQ adapter for the two-agent workflow."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4
from contract import ContractError, parse_message
from investigation import ModelError
from storage import MissingRecord
from .graph import run_case
from .logging_utils import log_event, resolve_correlation_id
ADMIN_QUEUE = "shield.admin.review.v1"
QUEUE = "shield.investigator.v2"
FAILED_QUEUE = QUEUE + ".failed"
RETRY_QUEUE = QUEUE + ".retry"
RETRY_MS = 15000
RETRY_NOT_BEFORE = "x-shield-retry-not-before-ms"
DISPATCH = "x-shield-dispatch"
MAX_RETRIES = 5
DEFAULT_CASE_TIMEOUT_S = 300
DEFAULT_BROKER = "amqp://investigator:local-demo@127.0.0.1:5673/%2F"


@dataclass(frozen=True)
class Queues:
    main: str
    retry: str
    failed: str
    admin: str

    @classmethod
    def evaluation(cls):
        prefix = "shield.eval." + uuid4().hex
        return cls(prefix, prefix + ".retry", prefix + ".failed", prefix + ".admin")


@contextmanager
def broker(url, queues=None):
    try:
        import pika
    except ModuleNotFoundError as error:
        raise RuntimeError("Install the RabbitMQ client from requirements.txt first.") from error
    parameters = pika.URLParameters(url)
    parameters.heartbeat = 1200
    parameters.connection_attempts = 4
    parameters.retry_delay = 2
    parameters.blocked_connection_timeout = 30
    try:
        connection = pika.BlockingConnection(parameters)
        try:
            channel = connection.channel()
            # Evaluation queues belong to this connection and disappear when it closes.
            isolated = queues is not None
            names = queues or Queues(QUEUE, RETRY_QUEUE, FAILED_QUEUE, ADMIN_QUEUE)
            options = {"durable": not isolated, "exclusive": isolated}
            channel.queue_declare(names.admin, **options)
            channel.queue_declare(names.failed, **options)
            channel.queue_declare(names.main, **options, arguments={
                "x-dead-letter-exchange": "", "x-dead-letter-routing-key": names.failed,
            })
            channel.queue_declare(names.retry, **options, arguments={
                "x-message-ttl": RETRY_MS, "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": names.main,
            })
            channel.queue_declare(names.retry + ".rate-limit", **options, arguments={
                "x-dead-letter-exchange": "", "x-dead-letter-routing-key": names.main,
            })
            channel.confirm_delivery()
            yield channel, pika
        finally:
            if connection.is_open:
                connection.close()
    except pika.exceptions.AMQPError as error:
        raise RuntimeError("RabbitMQ could not complete the queue operation.") from error

def is_retryable_error(error):
    if isinstance(error, ModelError):
        return error.retryable
    return isinstance(error, (MissingRecord, sqlite3.OperationalError, OSError))
def send(channel, pika, target, body, headers=None, correlation_id=None, message_id=None, expiration=None):
    channel.basic_publish(
        exchange="",
        routing_key=target,
        body=body,
        mandatory=True,
        properties=pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            headers=headers,
            correlation_id=correlation_id,
            message_id=message_id or uuid4().hex,
            expiration=expiration,
        ),
    )
def publish(url, messages):
    bodies = [json.dumps(message, ensure_ascii=False).encode("utf-8") for message in messages]
    parsed = [parse_message(body) for body in bodies]
    with broker(url) as (channel, pika):
        for body, message in zip(bodies, parsed):
            cid = resolve_correlation_id(None, message)
            send(channel, pika, QUEUE, body, correlation_id=cid)
def notify_admin(channel, pika, store, report, queues=None, correlation_id=None, resend=False):
    # Consumers deduplicate by investigation_id if we crash between confirm and mark_sent.
    key = report["investigation_id"]
    if resend or store.pending(key):
        envelope = {"type": "admin_review", "investigation_id": key, "report": report}
        if correlation_id is not None:
            envelope["correlation_id"] = correlation_id
        send(
            channel,
            pika,
            queues.admin if queues else ADMIN_QUEUE,
            json.dumps(envelope, ensure_ascii=False).encode(),
            correlation_id=correlation_id,
        )
        store.mark_sent(key)
def send_status(channel, pika, message, headers, correlation_id, status, **details):
    envelope = {
        "type": "investigation_failed" if status == "failed" and DISPATCH not in headers else "investigation_status",
        "incident_id": message["incident_id"],
        "scope": message["scope"], "revision": message["revision"],
        "dispatch": headers.get(DISPATCH, 0), "status": status, **details,
    }
    try:
        send(channel, pika, ADMIN_QUEUE, json.dumps(envelope).encode(), correlation_id=correlation_id)
    except Exception as error:
        # The durable alert remains authoritative. Shield also has a response deadline.
        log_event("status_notice_unavailable", level="ERROR", correlation_id=correlation_id,
                  error_type=type(error).__name__)


def dead_letter(channel, pika, tag, body, queues, headers, *, correlation_id, stage,
                error_type, reason, attempt, provider_status=None, retry_delay_ms=None):
    failed_queue = queues.failed if queues else FAILED_QUEUE
    dlq_headers = {
        **headers,
        "x-correlation-id": correlation_id,
        "x-failed-stage": stage,
        "x-error-type": error_type,
        "x-error-reason": str(reason)[:300],
        "x-attempts": attempt,
    }
    try:
        # Publisher confirmation happens before the original delivery is acknowledged.
        send(channel, pika, failed_queue, body, headers=dlq_headers, correlation_id=correlation_id)
    except Exception as dlq_error:
        log_event(
            "dlq_publish_failed",
            correlation_id=correlation_id,
            level="ERROR",
            stage=stage,
            error_type=type(dlq_error).__name__,
            error_reason=str(dlq_error),
        )
        channel.basic_nack(tag, requeue=False)
        return
    if queues is None and stage in ("investigate_and_review", "notify_admin"):
        retry_at = (time.time_ns() // 1_000_000 + retry_delay_ms
                    if provider_status == 429 and retry_delay_ms is not None else None)
        send_status(channel, pika, parse_message(body), headers, correlation_id, "failed",
                    kind=error_type, provider_status=provider_status, retry_at=retry_at)
    channel.basic_ack(tag)
    log_event(
        "message_dead_lettered",
        correlation_id=correlation_id,
        level="ERROR",
        stage=stage,
        error_type=error_type,
        error_reason=str(reason),
        attempt=attempt,
    )
def handle_delivery(channel, pika, tag, properties, body, store, chat, reviewer, queues=None,
                    case_timeout_s=DEFAULT_CASE_TIMEOUT_S):
    headers = dict(properties.headers or {}) if properties is not None and isinstance(getattr(properties, "headers", None), dict) else {}
    attempt = headers.get("investigator_attempt", 0)
    if type(attempt) is not int or attempt < 0:
        attempt = 0
    correlation_id = resolve_correlation_id(properties, None)
    started = time.monotonic()
    stage = "validate"
    ready_at = headers.get(RETRY_NOT_BEFORE)
    now_ms = time.time_ns() // 1_000_000
    if isinstance(ready_at, int) and not isinstance(ready_at, bool) and ready_at > now_ms:
        # Broker expiry can be delayed, and operators can move messages between queues.
        # Always enforce the persisted provider deadline before running the graph.
        send(channel, pika, (queues.retry if queues else RETRY_QUEUE) + ".rate-limit", body,
             headers=headers, correlation_id=correlation_id, expiration=str(ready_at - now_ms))
        channel.basic_ack(tag)
        log_event("delivery_deferred_until_retry_deadline", correlation_id=correlation_id,
                  attempt=attempt, retry_delay_ms=ready_at - now_ms)
        return None
    headers.pop(RETRY_NOT_BEFORE, None)
    log_event(
        "delivery_received",
        correlation_id=correlation_id,
        stage=stage,
        attempt=attempt,
        bytes=len(body) if hasattr(body, "__len__") else 0,
    )
    try:
        message = parse_message(body)
        correlation_id = resolve_correlation_id(properties, message)
        msg_type = message["type"]
        if msg_type == "alert":
            stage = "investigate_and_review"
            if queues is None and DISPATCH in headers:
                send_status(channel, pika, message, headers, correlation_id, "working")
            report = run_case(
                store,
                message["scope"],
                message["incident_id"],
                message["revision"],
                chat,
                reviewer,
                correlation_id=correlation_id,
                timeout_s=case_timeout_s,
            )
            stage = "notify_admin"
            notify_admin(channel, pika, store, report, queues, correlation_id=correlation_id,
                         resend=bool(headers.get(DISPATCH)))
        elif msg_type in ("rule", "case"):
            stage = "store_input"
            store.put(message)
            report = None
        else:
            raise ContractError("Unsupported message type.")
    except ContractError as error:
        dead_letter(
            channel, pika, tag, body, queues, headers,
            correlation_id=correlation_id, stage=stage,
            error_type="ContractError", reason=error, attempt=attempt,
        )
        return None
    except Exception as error:
        if is_retryable_error(error) and attempt < MAX_RETRIES:
            retry_headers = {
                **headers,
                "investigator_attempt": attempt + 1,
                "x-correlation-id": correlation_id,
                "x-last-error": str(error)[:300],
            }
            target = queues.retry if queues else RETRY_QUEUE
            delay = getattr(error, "retry_delay_ms", None)
            options = {}
            if delay is not None:
                target += ".rate-limit"
                delay = max(1, delay)
                options["expiration"] = str(delay)
                retry_headers[RETRY_NOT_BEFORE] = time.time_ns() // 1_000_000 + delay
            try:
                # Publisher confirmation happens before the original delivery is acknowledged.
                send(
                    channel, pika,
                    target,
                    body,
                    headers=retry_headers,
                    correlation_id=correlation_id,
                    **options,
                )
            except Exception as publish_error:
                log_event(
                    "retry_publish_failed",
                    correlation_id=correlation_id,
                    level="ERROR",
                    stage=stage,
                    error_type=type(publish_error).__name__,
                    error_reason=str(publish_error),
                    attempt=attempt + 1,
                )
                raise
            if queues is None and msg_type == "alert" and DISPATCH in headers:
                send_status(channel, pika, message, headers, correlation_id, "waiting_retry",
                            retry_at=retry_headers.get(RETRY_NOT_BEFORE,
                                                      time.time_ns() // 1_000_000 + RETRY_MS),
                            provider_status=getattr(error, "status", None))
            channel.basic_ack(tag)
            log_event(
                "delivery_retry_scheduled",
                correlation_id=correlation_id,
                level="WARNING",
                stage=stage,
                attempt=attempt + 1,
                error_type=type(error).__name__,
                error_reason=str(error),
                retry_delay_ms=RETRY_MS if delay is None else delay,
            )
            return None
        dead_letter(
            channel, pika, tag, body, queues, headers,
            correlation_id=correlation_id, stage=stage,
            error_type=type(error).__name__, reason=error, attempt=attempt,
            provider_status=getattr(error, "status", None),
            retry_delay_ms=getattr(error, "retry_delay_ms", None),
        )
        return None
    channel.basic_ack(tag)
    extra = {"message_type": msg_type, "duration_ms": int((time.monotonic() - started) * 1000)}
    if report is not None:
        extra.update(
            incident_id=report["incident_id"],
            revision=report["revision"],
            status=report["status"],
        )
    log_event("delivery_completed", correlation_id=correlation_id, stage=stage, **extra)
    return report
def receive_one(channel, pika, store, chat, reviewer, queues=None, case_timeout_s=DEFAULT_CASE_TIMEOUT_S):
    method, properties, body = channel.basic_get(queues.main if queues else QUEUE, auto_ack=False)
    if method is None:
        return False, None
    return True, handle_delivery(
        channel, pika, method.delivery_tag, properties, body,
        store, chat, reviewer, queues, case_timeout_s=case_timeout_s,
    )
def worker(url, store, chat, reviewer, once, idle_timeout=120, case_timeout_s=None):
    if case_timeout_s is None:
        case_timeout_s = float(os.environ.get("SHIELD_CASE_TIMEOUT_S", DEFAULT_CASE_TIMEOUT_S))
    heartbeat_file = os.environ.get("SHIELD_WORKER_HEARTBEAT")
    heartbeat = Path(heartbeat_file) if heartbeat_file else None
    if heartbeat:
        heartbeat.write_text("0")
    with broker(url) as (channel, pika):
        last_heartbeat = 0.0
        log_event("worker_connected", correlation_id=resolve_correlation_id(None, None), queue=QUEUE)
        idle_deadline = time.monotonic() + idle_timeout
        while True:
            if heartbeat and time.monotonic() - last_heartbeat >= 1:
                heartbeat.write_text(str(time.time()))
                last_heartbeat = time.monotonic()
            received, report = receive_one(
                channel, pika, store, chat, reviewer, case_timeout_s=case_timeout_s
            )
            if not received:
                if once and time.monotonic() >= idle_deadline:
                    raise RuntimeError("No completed investigation arrived before the wait limit.")
                channel.connection.sleep(0.25)
                continue
            idle_deadline = time.monotonic() + idle_timeout
            if report is not None:
                print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
                if once:
                    return report

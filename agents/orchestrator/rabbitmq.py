"""The sole RabbitMQ adapter for the two-agent workflow."""
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4
import json
import sqlite3
import sys
import time

from contract import ContractError, parse_message
from investigation import ModelError
from storage import MissingRecord
from .graph import run_case

ADMIN_QUEUE = "shield.admin.review.v1"
QUEUE = "shield.investigator.v2"
FAILED_QUEUE = QUEUE + ".failed"
RETRY_QUEUE = QUEUE + ".retry"
RETRY_MS = 15000
MAX_RETRIES = 5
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
            channel.confirm_delivery()
            yield channel, pika
        finally:
            if connection.is_open:
                connection.close()
    except pika.exceptions.AMQPError as error:
        raise RuntimeError("RabbitMQ could not complete the queue operation.") from error


def send(channel, pika, target, body, headers=None):
    channel.basic_publish(
        exchange="", routing_key=target, body=body, mandatory=True,
        properties=pika.BasicProperties(content_type="application/json", delivery_mode=2, headers=headers),
    )


def publish(url, messages):
    bodies = [json.dumps(message, ensure_ascii=False).encode("utf-8") for message in messages]
    for body in bodies:
        parse_message(body)
    with broker(url) as (channel, pika):
        for body in bodies:
            send(channel, pika, QUEUE, body)


def notify_admin(channel, pika, store, report, queues=None):
    # Consumers deduplicate by investigation_id if we crash between confirm and mark_sent.
    key = report["investigation_id"]
    if store.pending(key):
        envelope = {"type": "admin_review", "investigation_id": key, "report": report}
        send(channel, pika, queues.admin if queues else ADMIN_QUEUE, json.dumps(envelope, ensure_ascii=False).encode())
        store.mark_sent(key)


def handle_delivery(channel, pika, tag, properties, body, store, chat, reviewer, queues=None):
    headers = (properties.headers or {}) if properties is not None else {}
    try:
        message = parse_message(body)
        if message["type"] == "alert":
            report = run_case(store, message["scope"], message["incident_id"], message["revision"],
                              chat, reviewer)
            notify_admin(channel, pika, store, report, queues)
        else:
            store.put(message)
            report = None
    except ContractError as error:
        channel.basic_nack(tag, requeue=False)
        print(f"Rejected message: {error}", file=sys.stderr)
        return None
    except (MissingRecord, ModelError, sqlite3.OperationalError, OSError) as error:
        attempt = headers.get("investigator_attempt", 0)
        if type(attempt) is not int or attempt < 0:
            attempt = 0
        if attempt >= MAX_RETRIES:
            channel.basic_nack(tag, requeue=False)
            print(f"Retry limit reached: {error}", file=sys.stderr)
        else:
            # Publisher confirmation happens before the original delivery is acknowledged.
            send(channel, pika, queues.retry if queues else RETRY_QUEUE, body, {"investigator_attempt": attempt + 1})
            channel.basic_ack(tag)
            print(f"Retry {attempt + 1} scheduled: {error}", file=sys.stderr)
        return None
    channel.basic_ack(tag)
    return report


def receive_one(channel, pika, store, chat, reviewer, queues=None):
    method, properties, body = channel.basic_get(queues.main if queues else QUEUE, auto_ack=False)
    if method is None:
        return False, None
    return True, handle_delivery(channel, pika, method.delivery_tag, properties, body,
                                 store, chat, reviewer, queues)


def worker(url, store, chat, reviewer, once, idle_timeout=120):
    with broker(url) as (channel, pika):
        idle_deadline = time.monotonic() + idle_timeout
        while True:
            received, report = receive_one(channel, pika, store, chat, reviewer)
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

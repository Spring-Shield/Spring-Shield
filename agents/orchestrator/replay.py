"""Exercise the normal worker on connection-private RabbitMQ queues."""
import json
import time
from contextlib import contextmanager

from contract import alert_message, parse_message
from investigation import ModelError
from . import rabbitmq as mq


@contextmanager
def replay(url, store, messages, investigator, reviewer):
    names = mq.Queues.evaluation()
    with mq.broker(url, names) as (channel, pika):
        def publish(record):
            body = json.dumps(record, ensure_ascii=False).encode()
            parse_message(body)
            mq.send(channel, pika, names.main, body)

        for record in messages:
            publish(record)
        for record in messages:
            received, _ = mq.receive_one(channel, pika, store, investigator, reviewer, names)
            if not received:
                raise RuntimeError("Missing fixture message.")
            kind = record["type"]
            item = record[kind]
            revision = item["version" if kind == "rule" else "revision"]
            if store.record(kind, record["scope"], item["id"], revision) != item:
                raise RuntimeError("Stored fixture differs from RabbitMQ input.")

        def process(scope, key):
            alert = alert_message(scope, key, 1)
            publish(alert)
            deadline = time.monotonic() + 120
            while True:
                received, report = mq.receive_one(channel, pika, store, investigator, reviewer, names)
                if report is not None:
                    break
                failed, _, body = channel.basic_get(names.failed, auto_ack=False)
                if failed:
                    if parse_message(body) != alert:
                        raise RuntimeError("Unexpected failed message.")
                    channel.basic_ack(failed.delivery_tag)
                    raise ModelError("Alert reached the failed queue after retries.")
                if received:
                    deadline = time.monotonic() + 120
                elif time.monotonic() >= deadline:
                    raise RuntimeError("No worker or retry result for the current alert.")
                else:
                    channel.connection.sleep(0.2)

            method, _, body = channel.basic_get(names.admin, auto_ack=False)
            saved = store.reviewed(scope, key, 1)
            delivered = json.loads(body) if method else None
            if (
                not delivered
                or delivered.get("type") != "admin_review"
                or delivered.get("investigation_id") != report["investigation_id"]
                or delivered.get("report") != report
                or not set(delivered) <= {"type", "investigation_id", "report", "correlation_id"}
                or saved != report
                or store.report(scope, key, 1) != report
            ):
                raise RuntimeError("Admin delivery, worker result and SQLite do not match.")
            channel.basic_ack(method.delivery_tag)
            return saved

        yield process
        for name in (names.main, names.failed, names.retry, names.admin):
            if channel.basic_get(name, auto_ack=False)[0]:
                raise RuntimeError("Unexpected pending message after evaluation.")

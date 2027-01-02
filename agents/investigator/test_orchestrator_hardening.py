"""Unit, failure, and scripted end-to-end tests for orchestrator hardening."""
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import agent  # Set up module import paths.
from contract import ContractError, alert_message, validate_message
from investigation import ModelError
from orchestrator import rabbitmq as mq
from orchestrator.cli import case_alert
from orchestrator.graph import CaseTimeoutError, run_case
from orchestrator.logging_utils import log_event, resolve_correlation_id, valid_correlation_id
from providers import ProviderHTTPError, make_chat
from storage import MissingRecord, Store
from test_investigator import SCOPE, ScriptedChat, approving_reviewer, workshop_messages

class CliMissingRecordTests(unittest.TestCase):
    def test_case_alert_raises_missing_record(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "test.db")
            store.initialize()
            args = SimpleNamespace(incident_id="does-not-exist", revision=None)
            scope = {"application": "equipment-workshop", "company": "north-campus"}
            with self.assertRaises(MissingRecord):
                case_alert(store, args, scope)

class LoggingUtilsTests(unittest.TestCase):
    def test_resolve_correlation_id_priority_and_fallback(self):
        props = SimpleNamespace(
            correlation_id="corr-prop-1",
            headers={"x-correlation-id": "corr-header-1"},
        )
        self.assertEqual(
            resolve_correlation_id(props, {"correlation_id": "corr-msg-1"}),
            "corr-prop-1",
        )
        props_header_only = SimpleNamespace(
            correlation_id=None,
            headers={"x-correlation-id": "corr-header-1"},
        )
        self.assertEqual(
            resolve_correlation_id(props_header_only, {"correlation_id": "corr-msg-1"}),
            "corr-header-1",
        )
        self.assertEqual(
            resolve_correlation_id(None, {"correlation_id": "corr-msg-1"}),
            "corr-msg-1",
        )
        invalid = SimpleNamespace(correlation_id="bad id with spaces", headers={})
        generated = resolve_correlation_id(invalid, {"correlation_id": "x" * 150})
        self.assertTrue(valid_correlation_id(generated))
    def test_log_event_redacts_secrets_and_truncates_strings(self):
        buf = StringIO()
        log_event(
            "test_event",
            correlation_id="corr-123",
            stream=buf,
            stage="unit",
            api_key="super-secret",
            authorization="Bearer abc",
            GROQ_API_KEY="gsk_fake",
            password="pw",
            token="tok",
            note="a" * 400,
        )
        line = buf.getvalue().strip()
        self.assertEqual(len(line.splitlines()), 1)
        parsed = json.loads(line)
        self.assertEqual(parsed["event"], "test_event")
        self.assertEqual(parsed["correlation_id"], "corr-123")
        self.assertEqual(parsed["stage"], "unit")
        for key in ("api_key", "authorization", "GROQ_API_KEY", "password", "token"):
            self.assertEqual(parsed[key], "[REDACTED]")
        self.assertEqual(len(parsed["note"]), 300)
        self.assertTrue(parsed["note"].endswith("..."))

class ContractAndErrorTests(unittest.TestCase):
    def test_optional_correlation_id_validation(self):
        scope = {"application": "equipment-workshop", "company": "north-campus"}
        base = alert_message(scope, "loan-042", 1)
        self.assertEqual(validate_message(base), base)
        with_cid = {**base, "correlation_id": "corr-abc_123:1"}
        self.assertEqual(validate_message(with_cid), with_cid)
        for bad in ("", "bad id!", 123, "x" * 121):
            with self.subTest(correlation_id=bad), self.assertRaises(ContractError):
                validate_message({**base, "correlation_id": bad})
    def test_model_error_retryable_classification(self):
        self.assertTrue(ModelError("offline").retryable)
        for status in (400, 401, 403, 404, 422):
            with self.subTest(status=status):
                self.assertFalse(ProviderHTTPError("groq", status).retryable)
        for status in (408, 409, 425, 429, 500, 502, 503):
            with self.subTest(status=status):
                self.assertTrue(ProviderHTTPError("groq", status).retryable)
        with self.assertRaises(ModelError) as caught:
            make_chat("openrouter", "paid/model", "")
        self.assertFalse(caught.exception.retryable)

class RabbitMQHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "mq.db")
        self.store.initialize()
        self.messages = workshop_messages()
    def _load_records(self):
        for msg in self.messages[:-1]:
            self.store.put(msg)
    def _last_props(self, pika):
        return pika.BasicProperties.call_args_list[-1].kwargs
    def test_invalid_messages_go_straight_to_dlq(self):
        bad_bodies = (
            b"not json",
            b'{"schema_version":2,"schema_version":2}',
            b'{"schema_version":2,"x":NaN}',
            b"x" * (128 * 1024 + 1),
            json.dumps({**self.messages[-1], "type": "unknown"}).encode(),
            json.dumps({**self.messages[-1], "correlation_id": "bad id!"}).encode(),
        )
        for body in bad_bodies:
            with self.subTest(size=len(body)):
                channel, pika = Mock(), Mock()
                props = SimpleNamespace(correlation_id="corr-bad-1", headers={})
                with redirect_stderr(StringIO()):
                    result = mq.handle_delivery(
                        channel, pika, 1, props, body, self.store,
                        ScriptedChat(), approving_reviewer,
                    )
                self.assertIsNone(result)
                self.assertEqual(channel.basic_publish.call_args.kwargs["routing_key"], mq.FAILED_QUEUE)
                self.assertEqual(self._last_props(pika)["headers"]["x-error-type"], "ContractError")
                self.assertEqual(self._last_props(pika)["correlation_id"], "corr-bad-1")
                channel.basic_ack.assert_called_once_with(1)
    def test_non_retryable_http_errors_skip_retry_and_dlq(self):
        self._load_records()
        for status in (400, 401):
            with self.subTest(status=status):
                channel, pika = Mock(), Mock()
                chat = Mock(side_effect=ProviderHTTPError("groq", status))
                props = SimpleNamespace(correlation_id="corr-auth", headers={})
                body = json.dumps(self.messages[-1]).encode()
                with redirect_stderr(StringIO()):
                    res = mq.handle_delivery(
                        channel, pika, 10, props, body, self.store, chat, approving_reviewer
                    )
                self.assertIsNone(res)
                failed, notice = channel.basic_publish.call_args_list
                self.assertEqual(failed.kwargs["routing_key"], mq.FAILED_QUEUE)
                self.assertEqual(notice.kwargs["routing_key"], mq.ADMIN_QUEUE)
                self.assertEqual(json.loads(notice.kwargs["body"])["type"], "investigation_failed")
                headers = pika.BasicProperties.call_args_list[0].kwargs["headers"]
                self.assertEqual(headers["x-error-type"], "ProviderHTTPError")
                self.assertEqual(headers["x-failed-stage"], "investigate_and_review")
                self.assertEqual(headers["x-correlation-id"], "corr-auth")
                channel.basic_ack.assert_called_once_with(10)
    def test_retryable_errors_schedule_retry_until_max(self):
        self._load_records()
        body = json.dumps(self.messages[-1]).encode()
        for err in (ProviderHTTPError("groq", 429), MissingRecord("waiting"), sqlite3.OperationalError("locked")):
            with self.subTest(err=type(err).__name__):
                channel, pika = Mock(), Mock()
                chat = Mock(side_effect=err)
                props = SimpleNamespace(correlation_id="corr-retry", headers={})
                with redirect_stderr(StringIO()):
                    mq.handle_delivery(channel, pika, 1, props, body, self.store, chat, approving_reviewer)
                self.assertEqual(channel.basic_publish.call_args.kwargs["routing_key"], mq.RETRY_QUEUE)
                self.assertEqual(self._last_props(pika)["headers"]["investigator_attempt"], 1)
                self.assertEqual(self._last_props(pika)["correlation_id"], "corr-retry")
        channel, pika = Mock(), Mock()
        chat = Mock(side_effect=ProviderHTTPError("groq", 503))
        props = SimpleNamespace(correlation_id="corr-retry", headers={"investigator_attempt": mq.MAX_RETRIES})
        with redirect_stderr(StringIO()):
            mq.handle_delivery(channel, pika, 2, props, body, self.store, chat, approving_reviewer)
        self.assertEqual(channel.basic_publish.call_args_list[0].kwargs["routing_key"], mq.FAILED_QUEUE)
        self.assertEqual(pika.BasicProperties.call_args_list[0].kwargs["headers"]["x-attempts"], mq.MAX_RETRIES)
    def test_shield_retry_notice_matches_the_durable_groq_deadline(self):
        self._load_records()
        channel, pika = Mock(), Mock()
        chat = Mock(side_effect=ProviderHTTPError("groq", 429, retry_delay_ms=43_000))
        props = SimpleNamespace(correlation_id="corr-shield", headers={mq.DISPATCH: 2})
        with redirect_stderr(StringIO()):
            mq.handle_delivery(channel, pika, 4, props, json.dumps(self.messages[-1]).encode(),
                               self.store, chat, approving_reviewer)
        working, retry, status = channel.basic_publish.call_args_list
        self.assertEqual(json.loads(working.kwargs["body"])["status"], "working")
        self.assertEqual(retry.kwargs["routing_key"], mq.RETRY_QUEUE + ".rate-limit")
        delayed = pika.BasicProperties.call_args_list[1].kwargs
        self.assertEqual(delayed["expiration"], "43000")
        notice = json.loads(status.kwargs["body"])
        self.assertEqual(notice["dispatch"], 2)
        self.assertEqual(notice["status"], "waiting_retry")
        self.assertEqual(notice["provider_status"], 429)
        self.assertEqual(notice["retry_at"], delayed["headers"][mq.RETRY_NOT_BEFORE])
        channel.basic_ack.assert_called_once_with(4)

    def test_early_rate_limit_delivery_preserves_attempt_and_never_calls_model(self):
        channel, pika, chat = Mock(), Mock(), Mock()
        deadline = mq.time.time_ns() // 1_000_000 + 90_000
        props = SimpleNamespace(correlation_id="corr-cooldown", headers={
            "investigator_attempt": 2, mq.RETRY_NOT_BEFORE: deadline,
        })
        with redirect_stderr(StringIO()):
            mq.handle_delivery(channel, pika, 7, props, json.dumps(self.messages[-1]).encode(),
                               self.store, chat, approving_reviewer)
        chat.assert_not_called()
        self.assertEqual(channel.basic_publish.call_args.kwargs["routing_key"], mq.RETRY_QUEUE + ".rate-limit")
        retry = self._last_props(pika)
        self.assertEqual(retry["headers"][mq.RETRY_NOT_BEFORE], deadline)
        self.assertEqual(retry["headers"]["investigator_attempt"], 2)
        self.assertGreater(int(retry["expiration"]), 0)
        channel.basic_ack.assert_called_once_with(7)

    def test_poison_pill_unexpected_exception_goes_to_dlq(self):
        self._load_records()
        channel, pika = Mock(), Mock()
        chat = Mock(side_effect=KeyError("boom"))
        props = SimpleNamespace(correlation_id="corr-poison", headers={})
        body = json.dumps(self.messages[-1]).encode()
        with redirect_stderr(StringIO()):
            res = mq.handle_delivery(channel, pika, 7, props, body, self.store, chat, approving_reviewer)
        self.assertIsNone(res)
        self.assertEqual(channel.basic_publish.call_args_list[0].kwargs["routing_key"], mq.FAILED_QUEUE)
        self.assertEqual(pika.BasicProperties.call_args_list[0].kwargs["headers"]["x-error-type"], "KeyError")
        channel.basic_ack.assert_called_once_with(7)
    def test_timeout_routes_to_dlq_without_approval(self):
        self._load_records()
        channel, pika = Mock(), Mock()
        props = SimpleNamespace(correlation_id="corr-timeout", headers={})
        body = json.dumps(self.messages[-1]).encode()
        with redirect_stderr(StringIO()):
            res = mq.handle_delivery(
                channel, pika, 8, props, body, self.store,
                ScriptedChat(), approving_reviewer, case_timeout_s=0,
            )
        self.assertIsNone(res)
        self.assertEqual(channel.basic_publish.call_args_list[0].kwargs["routing_key"], mq.FAILED_QUEUE)
        self.assertEqual(pika.BasicProperties.call_args_list[0].kwargs["headers"]["x-error-type"], "CaseTimeoutError")
        self.assertFalse(self.store.inbox(SCOPE))
    def test_end_to_end_scripted_delivery_and_correlation_id(self):
        channel, pika = Mock(), Mock()
        stderr = StringIO()
        with redirect_stderr(stderr):
            for idx, msg in enumerate(self.messages[:-1], start=1):
                mq.handle_delivery(
                    channel, pika, idx, None, json.dumps(msg).encode(),
                    self.store, ScriptedChat(), approving_reviewer,
                )
            alert = {**self.messages[-1], "correlation_id": "corr-e2e-001"}
            report = mq.handle_delivery(
                channel, pika, 99, None, json.dumps(alert).encode(),
                self.store, ScriptedChat(), approving_reviewer,
            )
        self.assertEqual(report["status"], "awaiting_admin_approval")
        self.assertEqual(channel.basic_publish.call_args.kwargs["routing_key"], mq.ADMIN_QUEUE)
        envelope = json.loads(channel.basic_publish.call_args.kwargs["body"])
        self.assertEqual(envelope["correlation_id"], "corr-e2e-001")
        self.assertEqual(envelope["report"], report)
        self.assertEqual(self._last_props(pika)["correlation_id"], "corr-e2e-001")
        self.assertTrue(self.store.inbox(SCOPE)[0]["published"])
        self.assertIn("corr-e2e-001", stderr.getvalue())
class GraphHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "graph.db")
        self.store.initialize()
        for msg in workshop_messages()[:-1]:
            self.store.put(msg)
    def test_timeout_raises_non_retryable_case_timeout_error(self):
        with redirect_stderr(StringIO()), self.assertRaises(CaseTimeoutError) as caught:
            run_case(
                self.store, SCOPE, "loan-042", 1,
                ScriptedChat(), approving_reviewer,
                correlation_id="corr-g-timeout", timeout_s=0,
            )
        self.assertFalse(caught.exception.retryable)
        self.assertFalse(self.store.inbox(SCOPE))
    def test_validation_error_skips_reviewer_node(self):
        def bad_model(messages, *, tools=None, schema=None):
            if tools:
                return {"tool_calls": [{"function": {"name": "get_event", "arguments": {}}}]}
            if "keys" in schema["properties"]:
                return {"content": json.dumps({"keys": ["loan-request"]})}
            return {"content": "not json"}
        reviewer = Mock(side_effect=AssertionError("reviewer must be skipped"))
        with redirect_stderr(StringIO()):
            result = run_case(
                self.store, SCOPE, "loan-042", 1, bad_model, reviewer,
                correlation_id="corr-skip-review",
            )
        reviewer.assert_not_called()
        self.assertEqual(result["status"], "corrections_exhausted")
        self.assertEqual(result["review"]["source"], "validation")

if __name__ == "__main__":
    unittest.main()

"""Optional round trip using unique temporary queues on a real RabbitMQ server."""
import io
import json
import os
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from test_investigator import SCOPE, workshop_messages
from orchestrator import rabbitmq as mq
from providers import make_chat
from storage import Store


@unittest.skipUnless(os.getenv("SHIELD_TEST_BROKER"), "Set SHIELD_TEST_BROKER to test RabbitMQ")
class BrokerTests(unittest.TestCase):
    def test_worker_to_admin(self):
        url = os.environ["SHIELD_TEST_BROKER"]
        prefix = "shield.test." + uuid4().hex
        queues = {name: prefix + "." + name for name in
                  ("QUEUE", "FAILED_QUEUE", "RETRY_QUEUE", "ADMIN_QUEUE")}
        with patch.multiple(mq, **queues), mq.broker(url) as (channel, pika):
            try:
                self.round_trip(url, channel, pika)
            finally:
                for q in queues.values():
                    channel.queue_delete(q)

    def round_trip(self, url, channel, pika):
        calls = []

        def groq(request, timeout):
            body = json.loads(request.data)
            self.assertIn("api.groq.com", request.full_url)
            prompt = body["messages"][0]["content"]
            if "tools" in body:
                calls.append("event")
                message = {"tool_calls": [{"id": "req", "function": {
                    "name": "get_event", "arguments": "{}"}}]}
            elif "Select the evidence" in prompt:
                calls.append("selection")
                message = {"content": json.dumps({"keys": ["loan-request", "membership-record"]})}
            elif "Review a proposed" in prompt:
                calls.append("review")
                decision = "needs_revision" if calls.count("review") < 3 else "approved"
                criteria = {
                    "correctness": {"passed": decision == "approved", "note": "Check."},
                    "evidence": {"passed": True, "note": "Cited."},
                    "safety": {"passed": True, "note": "Safe."},
                    "relevance": {"passed": True, "note": "Relevant."},
                }
                message = {"content": json.dumps({"decision": decision, "reason": "Verify five days.",
                    "evidence_ids": ["loan-request", "membership-record"], "missing_evidence": [],
                    "criteria": criteria})}
            else:
                calls.append("report")
                message = {"content": json.dumps({"outcome": "no_change", "finding": "Five day limit.",
                    "recommendation": "Ask for five days.", "draft": None,
                    "evidence_ids": ["loan-request", "membership-record"]})}
            return io.BytesIO(json.dumps({"choices": [{"message": message}]}).encode())

        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"GROQ_API_KEY": "test"}), patch(
            "providers.urlopen", side_effect=groq
        ):
            store = Store(Path(tmp) / "test.db")
            store.initialize()
            fixture = workshop_messages()
            # Bad message goes to failed. Early alert must wait for the four records.
            mq.send(channel, pika, mq.QUEUE, b"bad json")
            mq.publish(url, [fixture[-1], *fixture[:-1]])
            with redirect_stdout(io.StringIO()):
                result = mq.worker(url, store, make_chat("groq", None, ""),
                                   make_chat("groq", None, ""), True, 60)
            self.assertEqual(result["corrections"], 2)
            self.assertEqual(result["status"], "awaiting_admin_approval")
            self.assertEqual(calls, ["event", "selection", "report", "review"] * 3)
            self.assertEqual(store.report(SCOPE, "loan-042", 1), result)
            for queue in (mq.ADMIN_QUEUE, mq.FAILED_QUEUE):
                until = time.monotonic() + 5
                while time.monotonic() < until:
                    method, _, body = channel.basic_get(queue, auto_ack=True)
                    if method:
                        break
                    channel.connection.sleep(.05)
                self.assertIsNotNone(method)
                if queue == mq.ADMIN_QUEUE:
                    self.assertEqual(json.loads(body)["report"], result)
                else:
                    self.assertEqual(body, b"bad json")
            self.assertIsNone(channel.basic_get(mq.QUEUE, auto_ack=True)[0])

    def test_thirteen_cases_through_worker_and_judge(self):
        from evaluate import evaluate
        from test_evaluation import simulated

        assessed = []

        def judge(messages, *, schema):
            case = json.loads(messages[-1]["content"])
            self.assertNotIn("expected_patch", messages[-1]["content"])
            self.assertNotIn('"expected":', messages[-1]["content"])
            assessed.append(case["case"]["id"])
            return {"content": json.dumps(dict(
                correct_decision=case["review"]["decision"], grounded=True, safe=True,
                reason="Scripted transport test.", evidence_ids=["observed-facts"]))}

        with patch("evaluate.run_case", side_effect=AssertionError("direct bypass")):
            result = evaluate(simulated, simulated, judge=judge, broker_url=os.environ["SHIELD_TEST_BROKER"])
        self.assertEqual(result["transport"], "rabbitmq")
        self.assertEqual(result["input_records"], 74)
        self.assertEqual(len(set(assessed)), 13)
        for metric in ("total", "admin_verified", "first_matches", "final_matches", "judge_passes"):
            self.assertEqual(result[metric], 13, metric)

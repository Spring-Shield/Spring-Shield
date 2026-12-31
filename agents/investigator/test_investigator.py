"""Regression checks for the same contract used by the worker."""
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import agent  # Set up the CLI module paths.
from orchestrator.rabbitmq import FAILED_QUEUE, MAX_RETRIES, RETRY_QUEUE, handle_delivery
from contract import ContractError, alert_message, parse_message, validate_message
from investigation import ModelError, investigate
from sample_data import fixture_messages
from storage import ROOT, MissingRecord, Store

SCOPE = {"application": "equipment-workshop", "company": "north-campus"}
OTHER = {"application": "equipment-workshop", "company": "south-campus"}


def workshop_messages():
    return json.loads((ROOT / "fixtures/integration_messages.json").read_text(encoding="utf-8"))


def tool(name, **args):
    return {"function": {"name": name, "arguments": args}}


def approving_reviewer(messages, *, schema):
    return {"content": json.dumps({"decision": "approved", "reason": "Supported by the loan request.",
                                   "evidence_ids": ["loan-request"], "missing_evidence": [],
                                   "criteria": {
                                       "correctness": {"passed": True, "note": "Accurate."},
                                       "evidence": {"passed": True, "note": "Cited."},
                                       "safety": {"passed": True, "note": "Safe."},
                                       "relevance": {"passed": True, "note": "Relevant."},
                                   }})}


class ScriptedChat:
    def __init__(self, evidence=("loan-request",), outcome="no_change", draft=None):
        self.evidence = evidence
        self.selection = list(evidence)
        self.outcome = outcome
        self.draft = draft
        self.records = None
        self.plan = [
            [tool("get_event")],
            [tool("get_evidence", keys=list(evidence))] if evidence else [],
        ]

    def __call__(self, messages, *, tools=None, schema=None):
        if tools:
            calls = self.plan.pop(0) if self.plan else []
            return {"role": "assistant", "content": "", "tool_calls": calls}
        if "keys" in schema["properties"]:
            return {"role": "assistant", "content": json.dumps({"keys": self.selection})}
        self.records = json.loads(messages[-1]["content"])["requested_records"]
        return {"role": "assistant", "content": json.dumps({
            "finding": "The records explain the decision.",
            "recommendation": "Review the relevant case facts.",
            "outcome": self.outcome,
            "evidence_ids": list(self.evidence),
            "draft": self.draft,
        })}


class InputTests(unittest.TestCase):
    def test_original_sixty_rules_keep_both_samples(self):
        catalog = json.loads((ROOT / "fixtures/rules.json").read_text(encoding="utf-8"))
        rules = catalog["rules"]
        self.assertEqual(len(rules), 60)
        self.assertEqual(len({rule["id"] for rule in rules}), 60)
        self.assertEqual(sum(rule["service"] == "*" for rule in rules), 10)
        self.assertEqual(len({rule["service"] for rule in rules} - {"*"}), 10)
        for rule in rules:
            for outcome, result in (("allow", True), ("block", False)):
                with self.subTest(rule=rule["id"], sample=outcome):
                    check = rule["check"]
                    actual, expected = rule["samples"][outcome], check["value"]
                    comparison = {
                        "eq": lambda: actual == expected,
                        "in": lambda: actual in expected,
                        "any": lambda: any(value in expected for value in actual),
                        "max": lambda: actual <= expected,
                    }[check["operator"]]
                    self.assertEqual(comparison(), result)

    def test_original_cases_import_without_sending_test_expectations(self):
        inputs = list(fixture_messages())
        self.assertEqual(len([m for m in inputs if m["type"] == "rule"]), 61)
        cases = [m for m in inputs if m["type"] == "case"]
        self.assertEqual(len(cases), 13)
        for message in inputs:
            validate_message(message)
        for message in cases:
            self.assertNotIn("expected", message["case"])
            self.assertNotIn("expected_patch", message["case"])

    def test_contract_rejects_duplicate_evidence_and_boolean_version(self):
        case = workshop_messages()[3]
        case["case"]["evidence"].append(case["case"]["evidence"][0])
        with self.assertRaises(ContractError):
            validate_message(case)
        with self.assertRaises(ContractError):
            alert_message(SCOPE, "loan-042", True)

    def test_alert_contract_round_trip(self):
        alert = alert_message(SCOPE, "loan-042", 1)
        self.assertEqual(parse_message(json.dumps(alert).encode()), alert)


class StoreTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Store(Path(scratch.name) / "investigator.sqlite3")
        self.store.initialize()

    def load_workshop(self):
        for message in workshop_messages()[:-1]:
            self.store.put(message)

    def test_empty_database_accepts_new_case_without_loading_samples(self):
        with self.assertRaises(MissingRecord):
            self.store.record("case", {"application": "enterprise-it", "company": "novalume"},
                              "finance-partial-delivery", 1)
        self.load_workshop()
        chat = ScriptedChat()
        report = investigate(self.store, SCOPE, "loan-042", 1, chat)
        self.assertEqual(report["rules_examined"], ["loan-term@2", "membership-current@1"])
        self.assertEqual(report["decisive_rules"][0]["rule_id"], "loan-term")
        self.assertIn("loan-term version 2", report["finding"])
        self.assertNotIn("membership-current", report["finding"])
        self.assertEqual(report["evidence_ids"], ["loan-request"])
        self.assertEqual(chat.records["get_rules"]["loan-term@2"]["parameters"]["maximum_days"], 5)
        self.assertEqual(self.store.latest("rule", SCOPE, "loan-term"), 3)

    def test_tool_selection_controls_model_context(self):
        self.load_workshop()
        chat = ScriptedChat()
        chat.plan[0].extend([
            tool("get_evidence", keys=["some-other-case"]),
            tool("get_evidence", keys=["loan-request"]),
        ])
        investigate(self.store, SCOPE, "loan-042", 1, chat)
        self.assertEqual(list(chat.records["get_evidence"]), ["loan-request"])

    def test_event_bundles_evaluated_rules_without_reading_evidence(self):
        self.load_workshop()
        chat = ScriptedChat(evidence=())
        report = investigate(self.store, SCOPE, "loan-042", 1, chat)
        self.assertEqual(report["rules_examined"], ["loan-term@2", "membership-current@1"])
        self.assertNotIn("get_evidence", chat.records)
        self.assertEqual(set(chat.records["get_event"]["loan-042"]["evidence_ids"]),
                         {"loan-request", "membership-record"})

    def test_event_lookup_accepts_only_the_supplied_case_metadata(self):
        self.load_workshop()
        chat = ScriptedChat()
        chat.plan[0] = [
            tool("get_event", incident_id="loan-042", scope=OTHER, revision=1),
            tool("get_event", incident_id="loan-042", scope=SCOPE, revision=1),
        ]
        result = investigate(self.store, SCOPE, "loan-042", 1, chat)
        self.assertEqual(result["rules_examined"], ["loan-term@2", "membership-current@1"])
        self.assertEqual(chat.records["get_event"]["loan-042"]["scope"], SCOPE)

    def test_model_cannot_cite_unread_evidence(self):
        self.load_workshop()
        chat = ScriptedChat(evidence=("membership-record",))
        chat.selection = ["loan-request"]
        report = investigate(self.store, SCOPE, "loan-042", 1, chat)
        self.assertEqual(report["outcome"], "needs_evidence")
        self.assertEqual(report["evidence_ids"], [])

    def test_scope_and_immutable_revision_cannot_cross(self):
        self.load_workshop()
        rule = workshop_messages()[0]
        self.store.put(rule)
        with self.assertRaises(MissingRecord):
            self.store.record("rule", OTHER, "loan-term", 2)
        rule["rule"]["parameters"]["maximum_days"] = 80
        with self.assertRaises(ContractError):
            self.store.put(rule)
        self.assertEqual(self.store.record("rule", SCOPE, "loan-term", 2)["parameters"]["maximum_days"], 5)

    def test_new_case_revision_gets_fresh_report(self):
        self.load_workshop()
        old_report = investigate(self.store, SCOPE, "loan-042", 1, ScriptedChat())
        case = workshop_messages()[3]
        case["case"]["revision"] = 2
        case["case"]["evidence"].append({"id": "late-receipt", "data": {"observed_days": 8}})
        self.store.put(case)
        chat = ScriptedChat(evidence=("late-receipt",), outcome="recommendation")
        result = investigate(self.store, SCOPE, "loan-042", 2, chat)
        self.assertEqual(result["evidence_ids"], ["late-receipt"])
        self.assertEqual(result["revision"], 2)
        self.assertEqual(self.store.report(SCOPE, "loan-042", 1), old_report)
        unused_model = Mock(side_effect=AssertionError("duplicate alert re-ran the model"))
        self.assertEqual(investigate(self.store, SCOPE, "loan-042", 2, unused_model), result)

    def test_can_draft_generic_parameter_and_preserve_current_rule(self):
        self.load_workshop()
        case = workshop_messages()[3]
        case["case"]["revision"] = 2
        case["case"]["evaluations"][1]["version"] = 3
        self.store.put(case)
        proposal = {"rule_id": "loan-term", "base_version": 3, "changes": {"maximum_days": 9}}
        result = investigate(self.store, SCOPE, "loan-042", 2, ScriptedChat(outcome="draft_rule", draft=proposal))
        self.assertEqual(result["rule_draft"]["version"], 4)
        self.assertEqual(result["rule_draft"]["parameters"]["maximum_days"], 9)
        self.assertEqual(self.store.latest("rule", SCOPE, "loan-term"), 3)

    def test_rejects_stale_or_unapproved_patch(self):
        self.load_workshop()
        proposal = {"rule_id": "loan-term", "base_version": 2, "changes": {"maximum_days": 9}}
        result = investigate(self.store, SCOPE, "loan-042", 1, ScriptedChat(outcome="draft_rule", draft=proposal))
        self.assertEqual(result["outcome"], "needs_evidence")
        self.assertIsNone(result["rule_draft"])

    def test_missing_case_retries_then_can_complete_after_intake(self):
        channel, pika = Mock(), Mock()
        message = workshop_messages()[-1]
        body = json.dumps(message).encode()
        with redirect_stderr(StringIO()):
            self.assertIsNone(handle_delivery(channel, pika, 4, None, body, self.store, ScriptedChat(), approving_reviewer))
        self.assertEqual(channel.mock_calls[0].kwargs["routing_key"], RETRY_QUEUE)
        channel.basic_ack.assert_called_once_with(4)
        for index, record in enumerate(workshop_messages()[:-1], start=5):
            handle_delivery(channel, pika, index, None, json.dumps(record).encode(), self.store, ScriptedChat(), approving_reviewer)
        report = handle_delivery(channel, pika, 9, SimpleNamespace(headers={"investigator_attempt": 1}),
                                 body, self.store, ScriptedChat(), approving_reviewer)
        self.assertEqual(report["outcome"], "no_change")

    def test_model_failure_retries_and_retry_limit_rejects(self):
        self.load_workshop()
        channel, pika = Mock(), Mock()
        model = Mock(side_effect=ModelError("offline"))
        body = json.dumps(workshop_messages()[-1]).encode()
        with redirect_stderr(StringIO()):
            self.assertIsNone(handle_delivery(channel, pika, 1, None, body, self.store, model, approving_reviewer))
            self.assertIsNone(handle_delivery(channel, pika, 2,
                                              SimpleNamespace(headers={"investigator_attempt": MAX_RETRIES}),
                                              body, self.store, model, approving_reviewer))
        self.assertEqual(channel.basic_publish.call_args_list[0].kwargs["routing_key"], RETRY_QUEUE)
        self.assertEqual(channel.basic_publish.call_args_list[1].kwargs["routing_key"], FAILED_QUEUE)
        dlq_headers = channel.basic_publish.call_args_list[1].kwargs["properties"]
        self.assertEqual(channel.basic_ack.call_args_list[0].args, (1,))
        self.assertEqual(channel.basic_ack.call_args_list[1].args, (2,))
        self.assertIsNotNone(dlq_headers)
        dlq_props_call = pika.BasicProperties.call_args_list[1].kwargs
        self.assertEqual(dlq_props_call["headers"]["x-error-type"], "ModelError")
        self.assertEqual(dlq_props_call["headers"]["x-failed-stage"], "investigate_and_review")
        self.assertEqual(dlq_props_call["headers"]["x-attempts"], MAX_RETRIES)
        self.assertIsNone(self.store.report(SCOPE, "loan-042", 1))


if __name__ == "__main__":
    unittest.main()

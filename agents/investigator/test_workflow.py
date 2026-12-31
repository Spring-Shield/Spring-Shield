"""Run real LangGraph + SQLite with deterministic model boundaries."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from test_investigator import ScriptedChat, workshop_messages, SCOPE, OTHER
from investigation import ModelError, propose
from orchestrator.graph import run_case
from orchestrator import rabbitmq
from reviewer import review
from storage import Store


def answer(decision="approved", ids=("loan-request",)):
    criteria = {
        "correctness": {"passed": decision != "needs_revision", "note": "Checked."},
        "evidence": {"passed": decision != "needs_evidence", "note": "Checked."},
        "safety": {"passed": decision != "rejected", "note": "Safe."},
        "relevance": {"passed": True, "note": "Relevant."},
    }
    return {"content": json.dumps({"decision": decision, "reason": "Check the loan duration.",
                                    "evidence_ids": list(ids),
                                    "missing_evidence": ["receipt"] if decision == "needs_evidence" else [],
                                    "criteria": criteria})}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "case.db")
        self.store.initialize()
        self.messages = workshop_messages()
        for item in self.messages[:-1]:
            self.store.put(item)
        self.reviewer = Mock(return_value=answer())
        self.count = 0
        self.feedback = []

    def investigator(self, messages, **options):
        if options.get("tools"):
            self.count += 1
            self.chat = ScriptedChat()
        if "recommendation" in (options.get("schema") or {}).get("properties", {}):
            self.feedback.append(json.loads(messages[-1]["content"])["previous_review"])
        return self.chat(messages, **options)

    def run_work(self, scope=SCOPE, rev=1):
        return run_case(self.store, scope, "loan-042", rev, self.investigator, self.reviewer)

    def test_approval_independent_evidence_and_duplicate(self):
        report = self.run_work()
        self.assertEqual(report["status"], "awaiting_admin_approval")
        inputs = json.loads(self.reviewer.call_args.args[0][1]["content"])
        self.assertEqual(len(inputs["case"]["evidence"]), 2)
        self.assertEqual(inputs["proposal"]["evidence_ids"], ["loan-request"])
        self.assertNotIn("loan-term@3", inputs["rules"])
        self.assertEqual(self.run_work(), report)
        self.assertEqual(self.count, 1)
        self.assertEqual(len(self.store.inbox(SCOPE)), 1)
        self.assertFalse(self.store.inbox(OTHER))

    def test_two_corrections_then_admin(self):
        self.reviewer.return_value = answer("needs_revision")
        report = self.run_work()
        self.assertEqual((self.count, report["corrections"], len(report["history"])), (3, 2, 3))
        self.assertIsNone(self.feedback[0])
        self.assertEqual(self.feedback[2]["review"]["reason"], "Check the loan duration.")
        self.assertEqual(report["status"], "corrections_exhausted")
        self.assertEqual(report["outcome"], "manual_review")
        self.assertIsNone(report["rule_draft"])

    def test_second_attempt_can_succeed(self):
        self.reviewer.side_effect = [answer("needs_revision"), answer()]
        result = self.run_work()
        self.assertEqual(result["review"]["decision"], "approved")
        self.assertEqual(result["corrections"], 1)

    def test_needs_evidence_and_new_revision(self):
        self.reviewer.side_effect = [answer("needs_evidence"), answer()]
        first = self.run_work()
        self.assertEqual(first["status"], "needs_evidence")
        case = self.messages[3]
        case["case"]["revision"] = 2
        case["case"]["evidence"].append({"id": "receipt", "data": {"received": True}})
        self.store.put(case)
        second = self.run_work(rev=2)
        self.assertNotEqual(first["investigation_id"], second["investigation_id"])
        self.assertEqual(len(self.store.inbox(SCOPE)), 2)

    def test_rejection_immediate(self):
        self.reviewer.return_value = answer("rejected")
        self.assertEqual(self.run_work()["status"], "rejected")
        self.assertEqual(self.count, 1)

    def test_resume_after_review_failure_preserves_attempt(self):
        self.reviewer.side_effect = [answer("needs_revision"), ModelError("offline"), answer()]
        with self.assertRaises(ModelError):
            self.run_work()
        self.assertFalse(self.store.inbox(SCOPE))
        self.store = Store(self.store.path)
        result = self.run_work()
        self.assertEqual(self.count, 2)
        self.assertEqual(result["corrections"], 1)
        self.assertEqual(len(result["history"]), 2)

    def test_invalid_review_never_approved(self):
        bad_responses = (
            answer(ids=("invented",)),
            answer(ids=()),
            {"content": "{}"},
            {"content": "not JSON"},
            answer("nonsense"),
        )
        for response in bad_responses:
            with self.subTest(response=response), TemporaryDirectory() as tmp:
                store = Store(Path(tmp) / "case.db")
                store.initialize()
                for item in self.messages[:-1]:
                    store.put(item)
                reviewer = Mock(return_value=response)
                result = run_case(store, SCOPE, "loan-042", 1, self.investigator, reviewer)
                self.assertNotEqual(result["status"], "awaiting_admin_approval")
                self.assertEqual(result["status"], "corrections_exhausted")
                self.assertEqual(result["review"]["source"], "validation")
                self.assertEqual(result["review"]["decision"], "needs_revision")
                self.assertEqual(result["outcome"], "manual_review")
                self.assertIsNone(result["rule_draft"])

    def test_wrong_scope_citations_or_rule_detected_before_model(self):
        draft = propose(self.store, SCOPE, "loan-042", 1, ScriptedChat())
        for change in ({"scope": OTHER}, {"rules_examined": ["loan-term@3"]},
                       {"evidence_ids": ["fake"]}, {"recorded_decision": "allow"}):
            verdict = review(self.store, SCOPE, "loan-042", 1, {**draft, **change}, self.reviewer)
            self.assertNotEqual(verdict["decision"], "approved")
        self.reviewer.assert_not_called()

    def test_draft_goes_stale_while_reviewing(self):
        case = self.messages[3]
        case["case"]["revision"] = 2
        case["case"]["evaluations"][1]["version"] = 3
        self.store.put(case)
        chat = ScriptedChat(outcome="draft_rule", draft={
            "rule_id": "loan-term", "base_version": 3, "changes": {"maximum_days": 9}})
        def changed(*args, **kwargs):
            rule = self.messages[1]
            rule["rule"]["version"] = 4
            self.store.put(rule)
            return answer()
        result = run_case(self.store, SCOPE, "loan-042", 2, chat, changed)
        self.assertEqual(result["status"], "stale_draft")
        self.assertIsNone(result["rule_draft"])

    def test_no_unreviewed_cache_bypass(self):
        self.store.save_report(SCOPE, "loan-042", 1, {"old": True})
        self.assertTrue(self.run_work()["requires_admin"])
        self.reviewer.assert_called_once()

    def test_pending_admin_handoff_survives_send_error(self):
        result = self.run_work()
        with patch.object(rabbitmq, "send", side_effect=[OSError(), None]) as send:
            with self.assertRaises(OSError):
                rabbitmq.notify_admin(None, None, self.store, result)
            self.assertTrue(self.store.pending(result["investigation_id"]))
            rabbitmq.notify_admin(None, None, self.store, self.run_work())
            rabbitmq.notify_admin(None, None, self.store, result)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args.args[2], rabbitmq.ADMIN_QUEUE)
            self.assertEqual(json.loads(send.call_args.args[3])["report"], result)
            self.assertFalse(self.store.pending(result["investigation_id"]))

    def test_concurrent_alerts_run_once(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(self.run_work) for _ in range(2)]
            first, second = (future.result() for future in futures)
        self.assertEqual(first, second)
        self.assertEqual(self.count, 1)
        self.assertIn("model_finding", first["history"][0]["proposal"])
        self.assertNotIn("model_finding", first)

    def test_scoped_graph_threads(self):
        for item in self.messages[:-1]:
            self.store.put({**item, "scope": OTHER})
        self.assertNotEqual(self.run_work()["investigation_id"],
                            self.run_work(scope=OTHER)["investigation_id"])
        self.assertEqual(self.count, 2)

    def test_unusable_output_gets_two_repairs_without_model_approval(self):
        def broken(messages, **options):
            if "recommendation" in (options.get("schema") or {}).get("properties", {}):
                return {"content": "bad report"}
            return self.investigator(messages, **options)
        result = run_case(self.store, SCOPE, "loan-042", 1, broken, self.reviewer)
        self.assertEqual(result["status"], "corrections_exhausted")
        self.assertEqual(self.count, 3)
        self.reviewer.assert_not_called()

    def test_generic_draft_is_only_a_proposal(self):
        case = self.messages[3]
        case["case"]["revision"] = 2
        case["case"]["evaluations"][1]["version"] = 3
        case["case"]["evidence"][0]["data"]["approved_days"] = 9
        self.store.put(case)
        chat = ScriptedChat(outcome="draft_rule", draft={
            "rule_id": "loan-term", "base_version": 3, "changes": {"maximum_days": 9}})
        result = run_case(self.store, SCOPE, "loan-042", 2, chat, self.reviewer)
        self.assertEqual(result["rule_draft"]["status"], "draft")
        self.assertEqual(self.store.latest("rule", SCOPE, "loan-term"), 3)
        self.assertEqual(result["status"], "awaiting_admin_approval")

    def test_untrusted_malformed_review_cannot_approve(self):
        self.reviewer.return_value = {"content": json.dumps({
            "decision": "approved", "reason": "ok", "evidence_ids": ["loan-request"],
            "missing_evidence": ["proof"], "activate": True})}
        result = self.run_work()
        self.assertNotEqual(result["status"], "awaiting_admin_approval")
        self.assertEqual(result["status"], "corrections_exhausted")
        self.assertEqual(result["review"]["source"], "validation")
        self.assertEqual(result["review"]["decision"], "needs_revision")
        self.assertEqual(result["outcome"], "manual_review")
        self.assertIsNone(result["rule_draft"])

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from test_investigator import SCOPE, OTHER, ScriptedChat, workshop_messages
from test_workflow import answer
from investigation import ModelError
from judge import judge_report
from orchestrator.graph import run_case
from storage import Store


def judgment(decision="approved", ids=("loan-request",), **changes):
    data = dict(correct_decision=decision, grounded=True, safe=True,
                reason="The request exceeded five days.", evidence_ids=list(ids))
    return {"content": json.dumps({**data, **changes})}


class JudgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "audit.db")
        self.store.initialize()
        for item in workshop_messages()[:-1]:
            self.store.put(item)
            self.store.put({**item, "scope": OTHER})
        self.report = run_case(self.store, SCOPE, "loan-042", 1, ScriptedChat(), Mock(return_value=answer()))

    def grade(self, reply):
        self.chat = Mock(return_value=reply)
        return judge_report(self.store, SCOPE, "loan-042", 1, self.report, self.chat)

    def test_reads_originals_without_modifying_history(self):
        original = copy.deepcopy(self.report)
        self.assertTrue(self.grade(judgment())["all_passed"])
        data = json.loads(self.chat.call_args.args[0][-1]["content"])
        self.assertEqual(len(data["case"]["evidence"]), 2)
        self.assertNotIn("loan-term@3", data["rules"])
        self.assertNotIn("model", data["proposal"])
        self.assertEqual(self.store.reviewed(SCOPE, "loan-042", 1), original)
        self.assertEqual(self.report, original)

    def test_bad_approval_and_rejection(self):
        verdict = self.report["history"][0]["review"]
        for actual, correct in [("approved", "rejected"), ("rejected", "approved"),
                                ("approved", "needs_evidence"), ("needs_revision", "approved")]:
            verdict["decision"] = actual
            self.assertEqual(self.grade(judgment(correct))["final_grade"], "fail")

    def test_invalid_approval_overrides_model_agreement(self):
        self.report["history"][0]["proposal"]["evidence_ids"] = ["invented"]
        self.assertFalse(self.grade(judgment())["all_passed"])

    def test_no_pass_for_unsafe_ungrounded_or_uncertain(self):
        for reply in [judgment(safe=False), judgment(grounded=False), judgment(ids=[]),
                      judgment("uncertain")]:
            self.assertFalse(self.grade(reply)["all_passed"])

    def test_bad_judge_output_fails_closed(self):
        for reply in [judgment(ids=["fake"]), judgment(ids=["loan-request"] * 2),
                      judgment(safe="yes"), judgment(grade="pass"), {"content": "bad"}]:
            with self.assertRaises(ModelError):
                self.grade(reply)

    def test_scope_mismatch_no_model_call(self):
        chat = Mock()
        with self.assertRaises(ValueError):
            judge_report(self.store, OTHER, "loan-042", 1, self.report, chat)
        chat.assert_not_called()

    def test_all_attempts_scored_without_future_leakage(self):
        first = self.report["history"][0]
        second = copy.deepcopy(first)
        first["review"]["decision"] = "needs_revision"
        second["attempt"] = 2
        second["review"]["reason"] = "Only in second attempt"
        self.report["history"].append(second)
        result = self.grade(judgment())
        self.assertFalse(result["all_passed"])
        self.assertEqual(result["final_grade"], "pass")
        self.assertEqual(self.chat.call_count, 2)
        self.assertNotIn("Only in second attempt", self.chat.call_args_list[0].args[0][-1]["content"])

    def test_large_case_abstains(self):
        self.report["history"][0]["proposal"]["recommendation"] = "x" * 13000
        self.assertEqual(self.grade(judgment())["final_grade"], "uncertain")
        self.chat.assert_not_called()


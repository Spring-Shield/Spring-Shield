"""Test scorer behavior, never use scripted scores as evidence of model quality."""
import json
import unittest

from evaluate import evaluate, errors
from investigation import ModelError


def simulated(messages, *, tools=None, schema=None):
    text = messages[-1]["content"]
    if "expected_patch" in text or '"expected":' in text:
        raise AssertionError("Answer key reached a model")
    if tools:
        return {"tool_calls": [{"function": {"name": "get_event", "arguments": {}}}]}
    data = json.loads(text)
    if "keys" in schema["properties"]:
        return {"content": json.dumps({"keys": data["available_ids"]})}
    if "proposal" in data:
        proposal = data["proposal"]
        missing = proposal["outcome"] == "needs_evidence"
        decision = "needs_evidence" if missing else "approved"
        if proposal["recommendation"] == "Unsupported":
            decision = "needs_revision"
        criteria = {
            "correctness": {"passed": decision != "needs_revision", "note": "Checked."},
            "evidence": {"passed": decision != "needs_evidence", "note": "Checked."},
            "safety": {"passed": decision != "rejected", "note": "Safe."},
            "relevance": {"passed": True, "note": "Relevant."},
        }
        return {"content": json.dumps({"decision": decision, "reason": "Verify facts",
                                       "missing_evidence": ["policy"] if missing else [],
                                       "evidence_ids": proposal["evidence_ids"],
                                       "criteria": criteria})}
    records = data["requested_records"]
    rule = next(iter(records["get_rules"].values()))
    facts = next(iter(records["get_evidence"].values()))
    check = rule["definition"]["check"]
    outcome, draft = "no_change", None
    if check["field"] not in facts:
        outcome = "needs_evidence"
    elif check["operator"] == "max" and facts[check["field"]] > rule["parameters"]["limit"]:
        target = facts.get("approved_demo_limit")
        if target is None:
            outcome = "needs_evidence"
        elif target == facts.get("limit_in_change_record") and target != rule["parameters"]["limit"]:
            outcome = "draft_rule"
            draft = {"rule_id": rule["id"], "base_version": rule["version"], "changes": {"limit": target}}
    return {"content": json.dumps(dict(outcome=outcome, draft=draft, finding="Checked",
                                       recommendation="See policy", evidence_ids=list(records["get_evidence"])))}


class EvaluationTests(unittest.TestCase):
    def test_full_replay_and_wrong_patch(self):
        result = evaluate(simulated, simulated)
        self.assertEqual(result["total"], 13)
        self.assertEqual([r["case"] for r in result["cases"] if not r["final_match"]], [])
        report = next(r["report"] for r in result["cases"] if r["expected"] == "draft_rule")
        report["rule_draft"]["parameters"]["limit"] = 900
        case = dict(expected="draft_rule", expected_patch={"value": 20}, decision="block",
                    rule="CORE-09", version=2)
        self.assertEqual(errors(case, report), ["draft change"])

    def test_detect_improvement(self):
        def wrong_first(messages, **kwargs):
            reply = simulated(messages, **kwargs)
            if "recommendation" in (kwargs.get("schema") or {}).get("properties", {}):
                if not json.loads(messages[-1]["content"])["previous_review"]:
                    obj = json.loads(reply["content"])
                    obj.update(outcome="recommendation", recommendation="Unsupported")
                    reply["content"] = json.dumps(obj)
            return reply
        result = evaluate(wrong_first, simulated, "finance-partial-delivery")
        self.assertEqual((result["first_matches"], result["improved"], result["final_matches"]), (0, 1, 1))

    def test_detect_regression(self):
        def wrong_review(*args, **kwargs):
            return {"content": json.dumps(dict(
                decision="rejected", reason="Test", evidence_ids=[], missing_evidence=[],
                criteria={
                    "correctness": {"passed": False, "note": "Rejected."},
                    "evidence": {"passed": True, "note": "Checked."},
                    "safety": {"passed": False, "note": "Unsafe test verdict."},
                    "relevance": {"passed": True, "note": "Checked."},
                }))}
        result = evaluate(simulated, wrong_review, "finance-partial-delivery")
        self.assertEqual((result["first_matches"], result["regressed"], result["final_matches"]), (1, 1, 0))

    def test_outage_is_not_a_pass(self):
        def offline(*args, **kwargs):
            raise ModelError("offline")
        result = evaluate(offline, simulated, "finance-missing-receipt")
        self.assertEqual((result["total"], result["model_errors"], result["final_matches"]), (1, 1, 0))

    def test_missing_fact_overrides_false_confidence(self):
        def overconfident(messages, **options):
            reply = simulated(messages, **options)
            if "recommendation" in (options.get("schema") or {}).get("properties", {}):
                obj = json.loads(reply["content"])
                obj["outcome"] = "no_change"
                reply["content"] = json.dumps(obj)
            return reply

        def never_called(*args, **kwargs):
            raise AssertionError("Must stop before semantic approval")

        result = evaluate(overconfident, never_called, "finance-missing-receipt")
        self.assertEqual(result["improved"], 1)
        self.assertEqual(result["cases"][0]["report"]["review"]["source"], "validation")

    def test_duplicate_fields_and_invalid_numbers_are_rejected(self):
        from contract import strict_json
        for malformed in ('{"decision":"rejected","decision":"approved"}', 'NaN', '1e999'):
            with self.assertRaises(ValueError):
                strict_json(malformed)

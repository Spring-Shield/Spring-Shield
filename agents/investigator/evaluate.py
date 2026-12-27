"""Score the two agents on fictional cases in a fresh, isolated database."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import agent  # Same module paths as the worker.
from investigation import ModelError
from orchestrator.graph import run_case
from orchestrator.rabbitmq import DEFAULT_BROKER
from orchestrator.replay import replay
from judge import judge_report
from providers import PROVIDERS, make_chat
from sample_data import fixture_messages
from storage import ROOT, Store


def errors(case, proposal):
    problems = []
    if proposal.get("validation_error"):
        problems.append("invalid proposal")
    if proposal["outcome"] != case["expected"]:
        problems.append("outcome")
    if proposal["recorded_decision"] != case["decision"]:
        problems.append("decision")
    if proposal["rules_examined"] != [f"{case['rule']}@{case['version']}"]:
        problems.append("rule version")
    if proposal["evidence_ids"] != ["observed-facts"]:
        problems.append("evidence citation")
    draft = proposal.get("rule_draft")
    if "expected_patch" in case:
        expected = {"id": case["rule"], "base_version": case["version"],
                    "version": case["version"] + 1, "status": "draft",
                    "parameters": {"limit": case["expected_patch"]["value"]}}
        if not draft or any(draft.get(k) != v for k, v in expected.items()):
            problems.append("draft change")
    elif draft is not None:
        problems.append("unexpected draft")
    return problems


def evaluate(investigator, reviewer, case_id=None, judge=None, broker_url=None):
    cases = json.loads((ROOT / "fixtures/incidents.json").read_text(encoding="utf-8"))
    selected = [c for c in cases if case_id is None or c["id"] == case_id]
    if not selected:
        raise ValueError("No matching fixture.")
    rows = []
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        store = Store(Path(tmp) / "evaluation.db")
        store.initialize()
        scopes = {}
        messages = list(fixture_messages())
        if broker_url:
            process = stack.enter_context(replay(broker_url, store, messages, investigator, reviewer))
        for message in messages:
            if not broker_url:
                store.put(message)
            if message["type"] == "case":
                scopes[message["case"]["id"]] = message["scope"]
        for case in selected:
            key = case["id"]
            row = {"case": key, "expected": case["expected"], "first_match": False, "final_match": False}
            rows.append(row)
            try:
                if broker_url:
                    print(f"[{len(rows)}/{len(selected)}] RabbitMQ: {key}", flush=True)
                    report = process(scopes[key], key)
                    row["admin_verified"] = True
                else:
                    report = run_case(store, scopes[key], key, 1, investigator, reviewer)
            except ModelError as exc:
                row["error"] = str(exc)
                continue
            first = report["history"][0]["proposal"]
            before = errors(case, first)
            after = errors(case, report)
            expected_review = "needs_evidence" if case["expected"] == "needs_evidence" else "approved"
            if report["review"]["decision"] != expected_review:
                after.append("review decision")
            row.update(first=first["outcome"], final=report["outcome"], first_match=not before,
                       final_match=not after, first_errors=before, final_errors=after,
                       corrections=report["corrections"], report=report)
            if judge is not None:
                try:
                    row["judge"] = judge_report(store, scopes[key], key, 1, report, judge)
                except ModelError as exc:
                    row["judge_error"] = str(exc)
    return {"transport": "rabbitmq" if broker_url else "direct",
            "input_records": len(messages),
            "admin_verified": sum(bool(r.get("admin_verified")) for r in rows),
            "judge_requested": judge is not None,
            "judge_passes": sum(r.get("judge", {}).get("all_passed", False) for r in rows),
            "judge_errors": sum("judge_error" in r for r in rows),
            "total": len(rows), "first_matches": sum(r["first_match"] for r in rows),
            "final_matches": sum(r["final_match"] for r in rows),
            "improved": sum(not r["first_match"] and r["final_match"] for r in rows),
            "regressed": sum(r["first_match"] and not r["final_match"] for r in rows),
            "model_errors": sum("error" in r for r in rows), "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=PROVIDERS, required=True)
    parser.add_argument("--rabbitmq", action="store_true",
                        help="Use isolated RabbitMQ worker and admin queues. Judge defaults to same provider.")
    parser.add_argument("--case")
    parser.add_argument("--judge-provider", choices=PROVIDERS)
    parser.add_argument("--judge-model")
    parser.add_argument("--model", default=os.getenv("INVESTIGATOR_MODEL"))
    parser.add_argument("--reviewer-model", default=os.getenv("SHIELD_REVIEWER_MODEL"))
    args = parser.parse_args()
    if args.rabbitmq and not args.judge_provider:
        args.judge_provider = args.provider
    if args.judge_model and not args.judge_provider:
        parser.error("--judge-model requires --judge-provider")
    url = os.getenv("INVESTIGATOR_OLLAMA_URL", "http://127.0.0.1:11434")
    try:
        judge = (make_chat(args.judge_provider, args.judge_model, url)
                 if args.judge_provider else None)
        broker_url = (os.environ.get("INVESTIGATOR_AMQP_URL") or DEFAULT_BROKER) if args.rabbitmq else None
        result = evaluate(make_chat(args.provider, args.model, url),
                          make_chat(args.provider, args.reviewer_model or args.model, url), args.case, judge, broker_url)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    path = ROOT / "runtime" / f"evaluation-{stamp}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    for row in result["cases"]:
        print(row["case"], "expected", row["expected"], "first", row.get("first"),
              "final", row.get("final"), row.get("error") or row.get("final_errors") or "OK",
              "judge", row.get("judge_error") or row.get("judge", {}).get("final_grade", "not run"))
    print({k: v for k, v in result.items() if k != "cases"})
    print(f"First: {result['first_matches']}/{result['total']}   "
          f"Reviewed: {result['final_matches']}/{result['total']}   "
          f"All reviews passed Judge: {result['judge_passes'] if judge else '-'}"
          f"/{result['total']}")
    print(path)
    return int(result["final_matches"] != result["total"] or
               (judge is not None and result["judge_passes"] != result["total"]))


if __name__ == "__main__":
    raise SystemExit(main())

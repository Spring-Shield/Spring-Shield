"""Run the Spring Shield LangGraph investigation and review workflow."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

from contract import alert_message, validate_scope, strict_json
from judge import judge_report
from providers import PROVIDERS, make_chat
from storage import MissingRecord, ROOT, Store
from .graph import run_case
from .rabbitmq import DEFAULT_BROKER, publish, worker


def case_alert(store, args, scope):
    revision = args.revision if args.revision is not None else store.latest("case", scope, args.incident_id)
    if revision is None:
        raise MissingRecord("No matching case is stored. Import a case or run seed for the bundled test data.")
    return alert_message(scope, args.incident_id, revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path(
        os.environ.get("INVESTIGATOR_DB", str(ROOT / "runtime/investigator.sqlite3"))))
    broker_url = os.environ.get("INVESTIGATOR_AMQP_URL")
    if not broker_url and os.environ.get("SHIELD_BROKER_HOST"):
        password = quote(os.environ["SHIELD_BROKER_PASSWORD"], safe="")
        broker_url = f"amqp://shield:{password}@{os.environ['SHIELD_BROKER_HOST']}:5672/%2F"
    parser.add_argument("--broker", default=broker_url or DEFAULT_BROKER)
    parser.add_argument("--ollama", default=os.environ.get("INVESTIGATOR_OLLAMA_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--provider", choices=PROVIDERS,
                        default=os.environ.get("INVESTIGATOR_PROVIDER", "groq"))
    parser.add_argument("--model", default=os.environ.get("INVESTIGATOR_MODEL"))
    parser.add_argument("--reviewer-model", default=os.environ.get("SHIELD_REVIEWER_MODEL"),
                        help="Reviewer model on the same provider (defaults to investigator model).")
    parser.add_argument("--application", default="enterprise-it")
    parser.add_argument("--company", default="novalume")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("inbox", help="List saved administrator handoffs for this scope.")
    commands.add_parser("seed", help="Import the original sample rules and cases for manual testing.")
    for name, help_text in (
        ("submit", "Publish Shield data or alert messages from a JSON file."),
        ("import", "Import Shield data records directly into a local database."),
    ):
        commands.add_parser(name, help=help_text).add_argument("path", type=Path)
    for name, help_text in (
        ("publish", "Send a stored case alert to RabbitMQ."),
        ("direct", "Investigate a stored case directly with the selected model."),
        ("judge", "Independently grade all reviews of a stored case."),
        ("report", "Print a saved report for a case revision."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("incident_id")
        command.add_argument("--revision", type=int)
    commands.add_parser("worker", help="Receive Shield records and alerts.").add_argument("--once", action="store_true")
    args = parser.parse_args()
    store = Store(args.database)
    scope = {"application": args.application, "company": args.company}
    try:
        validate_scope(scope)
        store.initialize()
        if args.provider not in PROVIDERS:
            raise ValueError("Select one of these model providers: " + ", ".join(PROVIDERS))
        if args.command in ("worker", "direct"):
            chat = make_chat(args.provider, args.model, args.ollama)
            reviewer = make_chat(args.provider, args.reviewer_model or args.model, args.ollama)
        if args.command == "inbox":
            print(json.dumps(store.inbox(scope), indent=2))
        elif args.command == "seed":
            from sample_data import fixture_messages
            messages = list(fixture_messages())
            for message in messages:
                store.put(message)
            print(f"Loaded {len(messages)} sample rule versions and cases.")
        elif args.command in ("import", "submit"):
            raw = strict_json(args.path.read_text(encoding="utf-8-sig"))
            messages = raw if isinstance(raw, list) else [raw]
            if args.command == "submit":
                publish(args.broker, messages)
            else:
                for message in messages:
                    store.put(message)
            print(f"Processed {len(messages)} input message(s).")
        elif args.command == "worker":
            worker(args.broker, store, chat, reviewer, args.once)
        else:
            alert = case_alert(store, args, scope)
            revision = alert["revision"]
            if args.command == "judge":
                reviewed = store.reviewed(scope, args.incident_id, revision)
                judge = make_chat(args.provider, args.model, args.ollama)
                result = judge_report(store, scope, args.incident_id, revision, reviewed, judge)
                print(json.dumps(result, indent=2))
                if not result["all_passed"]:
                    return 3
            elif args.command == "publish":
                publish(args.broker, [alert])
            elif args.command == "direct":
                print(json.dumps(run_case(store, scope, args.incident_id, revision, chat, reviewer), indent=2,
                                 ensure_ascii=False))
            else:
                report = store.report(scope, args.incident_id, revision)
                if report is None:
                    raise RuntimeError("No report exists for that case revision.")
                print(json.dumps(report, indent=2, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        print(f"Investigator: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

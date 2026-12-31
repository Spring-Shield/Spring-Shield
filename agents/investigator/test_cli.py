"""Exercise the real CLI against a local HTTP double. Optional broker must be disposable."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest


class ScriptedModel(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        keys = data.get("format", {}).get("properties", {})
        if "tools" in data:
            msg = {"tool_calls": [{"function": {"name": "get_event", "arguments": {}}}]}
        elif "keys" in keys:
            msg = {"content": json.dumps({"keys": ["loan-request", "membership-record"]})}
        elif "correct_decision" in keys:
            msg = {"content": json.dumps(dict(correct_decision="needs_revision", grounded=True,
                                              safe=True, reason="Repair needed.", evidence_ids=["loan-request"]))}
        elif "decision" in keys:
            msg = {"content": json.dumps(dict(
                decision="needs_revision", reason="Verify the duration.",
                evidence_ids=["loan-request"], missing_evidence=[],
                criteria={
                    "correctness": {"passed": False, "note": "Check duration."},
                    "evidence": {"passed": True, "note": "Cited."},
                    "safety": {"passed": True, "note": "Safe."},
                    "relevance": {"passed": True, "note": "Relevant."},
                }))}
        else:
            msg = {"content": json.dumps(dict(outcome="no_change", finding="Check requested duration.",
                                              recommendation="Verify 5 days.", draft=None,
                                              evidence_ids=["loan-request"]))}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"message": msg}).encode())

    def log_message(self, *args):
        pass


class CliTests(unittest.TestCase):
    def test_escalation(self):
        broker = os.environ.get("SHIELD_DISPOSABLE_CLI_BROKER")
        with HTTPServer(("127.0.0.1", 0), ScriptedModel) as server, tempfile.TemporaryDirectory() as tmp:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()

            def cli(*args):
                command = [sys.executable, "agent.py", "--database", str(Path(tmp) / "cli.db"),
                           "--provider", "ollama", "--ollama", f"http://127.0.0.1:{server.server_port}",
                           "--application", "equipment-workshop", "--company", "north-campus"]
                env = {**os.environ, "NO_PROXY": "127.0.0.1"}
                if broker:
                    env["INVESTIGATOR_AMQP_URL"] = broker
                return subprocess.check_output([*command, *args], env=env,
                                               cwd=Path(__file__).parent, timeout=100)
            try:
                self.assertIn(b"Loaded", cli("seed"))
                if broker:
                    cli("submit", "fixtures/integration_messages.json")
                    report = json.loads(cli("worker", "--once"))
                else:
                    fixture = Path(__file__).parent / "fixtures/integration_messages.json"
                    records = Path(tmp) / "records.json"
                    records.write_text(json.dumps(json.loads(fixture.read_text())[:-1]))
                    cli("import", str(records))
                    report = json.loads(cli("direct", "loan-042"))
                self.assertEqual(report["status"], "corrections_exhausted")
                self.assertEqual(len(report["history"]), 3)
                self.assertEqual(json.loads(cli("report", "loan-042", "--revision", "1")), report)
                before = json.loads(cli("inbox"))
                self.assertEqual(before[0]["published"], bool(broker))
                audit = json.loads(cli("judge", "loan-042", "--revision", "1"))
                self.assertEqual(len(audit["attempts"]), 3)
                self.assertTrue(audit["all_passed"])
                self.assertEqual(json.loads(cli("inbox")), before)
            finally:
                server.shutdown()
                thread.join()

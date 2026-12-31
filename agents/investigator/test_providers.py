from io import BytesIO
from urllib.error import HTTPError
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from investigation import ModelError, investigate
from providers import GroqFirstChat, ProviderHTTPError, load_env_file, make_chat, read_message, wire_messages
from storage import ROOT, Store


class ProviderTests(unittest.TestCase):
    def test_bad_request_reports_stage_without_echoing_data(self):
        for args, stage, data, reason in (
            ({"tools": []}, "tool lookup", b'{"error":{"code":"tool_use_failed","message":"private"}}', "invalid tool"),
            ({"schema": {"properties": {"keys": {}}}}, "evidence selection",
             b'{"error":{"message":"private response_format"}}', "response_format"),
            ({"schema": {}}, "report", b"private", "Invalid request"),
        ):
            with self.subTest(stage=stage), patch.dict(os.environ, {"GROQ_API_KEY": "private"}), patch(
                "providers.urlopen", side_effect=HTTPError("test", 400, "error", {}, BytesIO(data))
            ), self.assertRaises(ProviderHTTPError) as caught:
                make_chat("groq", None, "")([], **args)
            self.assertIn(stage, str(caught.exception))
            self.assertIn(reason, str(caught.exception))
            self.assertNotIn("private", str(caught.exception))

    def test_groq_rejects_key_label_without_printing_it(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "labelgsk_private"}), self.assertRaises(ModelError) as err:
            make_chat("groq", None, "")
        self.assertNotIn("private", str(err.exception))

    def test_invisible_key_rejected_before_network(self):
        for key in ("\x16", "gsk_abc\x01xyz", "gsk_abc\u200bxyz", "gsk_abc\x7f"):
            with self.subTest(), patch.dict(os.environ, {"GROQ_API_KEY": key}, clear=True), patch("providers.urlopen") as send:
                with self.assertRaisesRegex(ModelError, "invisible"):
                    make_chat("groq-first", None, "")
                send.assert_not_called()

    def test_default_is_local_and_hosted_requires_its_own_key(self):
        with TemporaryDirectory() as scratch, patch("providers.ENV_FILE", Path(scratch) / "missing.env"), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(make_chat("ollama", None, "http://localhost:11434").model, "qwen3:8b")
            with self.assertRaisesRegex(ModelError, "GROQ_API_KEY"):
                make_chat("groq", None, "")
            with self.assertRaisesRegex(ModelError, "OPENROUTER_API_KEY"):
                make_chat("openrouter", None, "")

    def test_env_file_supplies_rotating_groq_keys(self):
        with TemporaryDirectory() as scratch:
            env_file = Path(scratch) / ".env"
            env_file.write_text('GROQ_API_KEY="gsk_one,gsk_two"\n', encoding="utf-8")
            with patch("providers.ENV_FILE", env_file), patch.dict(os.environ, {}, clear=True):
                load_env_file(env_file, override=True)
                self.assertEqual(make_chat("groq", None, "").keys, ["gsk_one", "gsk_two"])

    def test_groq_first_works_without_a_backup_key(self):
        for backup in (None, "", "   "):
            env = {"GROQ_API_KEY": "test"}
            if backup is not None:
                env["OPENROUTER_API_KEY"] = backup
            with self.subTest(backup=backup), patch.dict(os.environ, env, clear=True):
                chat = make_chat("groq-first", None, "")
                self.assertEqual(chat.model_info["provider"], "groq")
                with patch("providers.urlopen") as send:
                    send.return_value.__enter__.return_value.read.return_value = (
                        b'{"choices":[{"message":{"content":"ok"}}]}'
                    )
                    self.assertEqual(chat([])["content"], "ok")
                    self.assertEqual(send.call_count, 1)
                    self.assertEqual(send.call_args.args[0].host, "api.groq.com")

    def test_groq_first_switches_on_429_and_stays_on_openrouter(self):
        groq = Mock(side_effect=ProviderHTTPError("groq", 429))
        openrouter = Mock(return_value={"content": "report"})
        switch = GroqFirstChat(groq, openrouter)
        messages = [{"role": "user", "content": "test"}]
        self.assertEqual(switch(messages), {"content": "report"})
        self.assertEqual(switch(messages), {"content": "report"})
        groq.assert_called_once()
        self.assertEqual(openrouter.call_count, 2)
        self.assertIs(switch.model_info, openrouter.model_info)

    def test_groq_first_does_not_hide_an_invalid_key(self):
        groq = Mock(side_effect=ProviderHTTPError("groq", 401))
        openrouter = Mock()
        with self.assertRaises(ProviderHTTPError):
            GroqFirstChat(groq, openrouter)([])
        openrouter.assert_not_called()

    def test_groq_first_builds_both_clients_with_their_own_keys(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "groq-test", "OPENROUTER_API_KEY": "router-test"}, clear=True):
            switch = make_chat("groq-first", None, "")
            self.assertEqual(switch.primary.key, "groq-test")
            self.assertEqual(switch.fallback.key, "router-test")
            self.assertEqual(switch.fallback.model, "openrouter/free")

    def test_openrouter_rejects_paid_model(self):
        with self.assertRaisesRegex(ModelError, ":free"):
            make_chat("openrouter", "paid/model", "")

    def test_tool_call_keeps_its_id_for_the_result(self):
        parsed = read_message({"choices": [{"message": {"tool_calls": [{
            "id": "call_1", "function": {"name": "get_event", "arguments": "{}"},
        }]}}]})
        self.assertEqual(parsed["tool_calls"][0]["function"]["arguments"], {})
        wire = wire_messages([parsed, {"role": "tool", "tool_call_id": "call_1", "content": "{}"}])
        self.assertEqual(wire[0]["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertEqual(wire[1]["tool_call_id"], "call_1")

    def test_both_providers_run_the_existing_investigation_with_mock_http(self):
        fixtures = json.loads((ROOT / "fixtures/integration_messages.json").read_text(encoding="utf-8"))
        providers = (
            ("groq", "GROQ_API_KEY", "api.groq.com", "json_object"),
            ("openrouter", "OPENROUTER_API_KEY", "openrouter.ai", "json_schema"),
        )
        for name, key, host, response_format in providers:
            with self.subTest(provider=name), TemporaryDirectory() as scratch, patch.dict(
                os.environ, {key: "test-key"},
            ), patch("providers.urlopen") as transport:
                store = Store(Path(scratch) / "case.sqlite3")
                store.initialize()
                for fixture in fixtures[:-1]:
                    store.put(fixture)
                replies = iter([
                    {"tool_calls": [{"id": "call_event", "function": {"name": "get_event", "arguments": "{}"}}]},
                    {"content": '{"keys":["loan-request"]}'},
                    {"content": json.dumps({"finding": "The loan exceeded the limit.",
                                             "recommendation": "Request a shorter loan.",
                                             "outcome": "no_change", "evidence_ids": ["loan-request"],
                                             "draft": None})},
                ])
                def send(request, timeout):
                    self.assertIn(host, request.full_url)
                    self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
                    body = json.loads(request.data)
                    if name == "groq" and "response_format" in body:
                        self.assertEqual(sum(m["role"] == "system" for m in body["messages"]), 1)
                        self.assertIn("JSON object", body["messages"][0]["content"])
                    if "response_format" in body:
                        self.assertEqual(body["response_format"]["type"], response_format)
                    else:
                        self.assertTrue(body["tools"])
                        if name == "groq":
                            self.assertEqual(body["tool_choice"], "required")
                            self.assertEqual([t["function"]["name"] for t in body["tools"]], ["get_event"])
                            self.assertEqual(body["tools"][0]["function"]["parameters"]["properties"], {})
                            self.assertNotIn("include_reasoning", body)
                    response = transport.return_value.__enter__.return_value
                    response.read.return_value = json.dumps({"choices": [{"message": next(replies)}]})
                    return transport.return_value
                transport.side_effect = send
                report = investigate(store, fixtures[-1]["scope"], "loan-042", 1, make_chat(name, None, ""))
                self.assertEqual(report["model"]["provider"], name)
                self.assertEqual(report["evidence_ids"], ["loan-request"])
                self.assertEqual(report["rules_examined"], ["loan-term@2", "membership-current@1"])
                self.assertEqual(transport.call_count, 3)


if __name__ == "__main__":
    unittest.main()

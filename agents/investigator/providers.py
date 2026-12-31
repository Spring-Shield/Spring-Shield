"""Hosted model clients for the Investigator's existing tool loop."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from contract import strict_json
from investigation import ModelError, OllamaChat

HOSTS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY", "openai/gpt-oss-20b"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY", "openrouter/free"),
}
PROVIDERS = ("ollama", *HOSTS, "groq-first")

ENV_FILE = Path(__file__).with_name(".env")


def load_env_file(path=ENV_FILE, override=False):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if name and (override or name not in os.environ):
            os.environ[name] = value


load_env_file()


def make_chat(provider, model, ollama_url):
    if provider == "ollama":
        return OllamaChat(ollama_url, model or "qwen3:8b")
    if provider == "groq-first":
        primary = make_chat("groq", model, ollama_url)
        if not os.environ.get("OPENROUTER_API_KEY", "").strip():
            return primary
        fallback = make_chat("openrouter", None, ollama_url)
        return GroqFirstChat(primary, fallback)
    url, key_name, default_model = HOSTS[provider]
    model = model or default_model
    if provider == "openrouter" and model != "openrouter/free" and not model.endswith(":free"):
        raise ModelError("Use openrouter/free or a model ID ending in :free for OpenRouter.", retryable=False)
    keys = [part.strip() for part in os.environ.get(key_name, "").split(",") if part.strip()]
    if not keys:
        raise ModelError(f"Set {key_name} before running the Investigator with {provider}.", retryable=False)
    for candidate in keys:
        if provider == "groq" and (not candidate.isascii() or not candidate.isprintable() or any(c.isspace() for c in candidate)):
            raise ModelError("GROQ_API_KEY contains invisible characters or spaces. Paste a fresh key using right-click.", retryable=False)
        if provider == "groq" and "gsk_" in candidate and not candidate.startswith("gsk_"):
            raise ModelError("Groq key includes a label. Enter only the key starting with gsk_.", retryable=False)
    return HostedChat(provider, url, keys[0], model, keys=keys)


def rejection_reason(error):
    # Provider messages can echo case data or generated text. Only log known labels.
    try:
        raw = error.read(65536)
        if not raw.strip():
            return "Empty error response"
        if raw.lstrip().startswith(b"<"):
            return "Received a web page instead of an API error"
        detail = json.loads(raw)["error"]
        if not isinstance(detail, dict):
            return "Invalid request"
    except (ValueError, TypeError, KeyError, OSError):
        return "Invalid request"
    code = detail.get("code")
    reasons = {
        "tool_use_failed": "The model generated an invalid tool call",
        "json_validate_failed": "The model generated invalid JSON",
        "context_length_exceeded": "The input exceeded the model context limit",
        "model_decommissioned": "The selected model has been retired",
        "model_not_found": "The selected model is unavailable",
        "model_permission_blocked_org": "The organization has disabled this model",
        "model_permission_blocked_project": "The project has disabled this model",
    }
    if isinstance(code, str) and code in reasons:
        return f"{reasons[code]} ({code})"
    message = str(detail.get("message", "")).lower()
    for token, reason in (
        ("invalid api key", "Groq rejected the API key"),
        ("invalid_api_key", "Groq rejected the API key"),
        ("organization", "Check organization access in the provider console"),
        ("billing", "Check account billing status"),
        ("verify", "Check account verification"),
        ("restricted", "Check account restrictions"),
        ("unsupported country", "Region unavailable"),
        ("permission", "Check project permissions"),
        ("decommissioned", "Model retired"),
        ("json schema", "Invalid JSON schema"),
    ):
        if token in message or code == token:
            return reason
    if "failed to call a function" in message:
        return reasons["tool_use_failed"]
    if "failed to generate json" in message:
        return reasons["json_validate_failed"]
    for field in ("include_reasoning", "reasoning_effort", "response_format", "tool_choice",
                  "tool_calls", "tools", "messages", "temperature", "model"):
        if detail.get("param") == field or field in message:
            return f"Check request field {field}"
    return "Unrecognized provider error (JSON)"


RETRYABLE_HTTP_STATUSES = frozenset({408, 409, 425, 429})
def retry_after_ms(value):
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return int(value) * 1000
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return max(0, math.ceil((deadline - datetime.now(timezone.utc)).total_seconds() * 1000))
    except (ValueError, TypeError, OverflowError):
        return None


class ProviderHTTPError(ModelError):
    def __init__(self, provider, status, detail="", *, retry_delay_ms=None):
        retryable = status in RETRYABLE_HTTP_STATUSES or status >= 500
        super().__init__(
            f"{provider} returned HTTP {status}." + (f" {detail}" if detail else ""),
            retryable=retryable,
        )
        self.status = status
        self.retry_delay_ms = retry_delay_ms


class GroqFirstChat:
    def __init__(self, primary, fallback):
        self.primary = primary
        self.fallback = fallback
        self.active = primary

    @property
    def model_info(self):
        return self.active.model_info

    def __call__(self, messages, *, tools=None, schema=None):
        try:
            return self.active(messages, tools=tools, schema=schema)
        except ProviderHTTPError as error:
            if self.active is not self.primary or error.status != 429:
                raise
            self.active = self.fallback
            return self.active(messages, tools=tools, schema=schema)


def wire_messages(messages):
    result = []
    for message in messages:
        role = message["role"]
        entry = {"role": role, "content": message.get("content")}
        if message.get("tool_calls"):
            entry["tool_calls"] = [
                {"id": call["id"], "type": "function", "function": {
                    "name": call["function"]["name"],
                    "arguments": json.dumps(call["function"]["arguments"]),
                }}
                for call in message["tool_calls"]
            ]
        if role == "tool":
            entry["tool_call_id"] = message["tool_call_id"]
        result.append(entry)
    return result


def read_message(payload):
    message = payload["choices"][0]["message"]
    if not isinstance(message, dict):
        raise ValueError("Invalid chat message.")
    calls = []
    for call in message.get("tool_calls") or []:
        function = call["function"]
        try:
            arguments = strict_json(function["arguments"])
        except (ValueError, TypeError):
            arguments = None
        if not isinstance(call["id"], str) or not isinstance(function["name"], str):
            raise ValueError("Invalid tool request.")
        calls.append({"id": call["id"], "function": {"name": function["name"], "arguments": arguments}})
    return {"role": "assistant", "content": message.get("content"), "tool_calls": calls}


class HostedChat:
    def __init__(self, provider, url, key, model, keys=None):
        self.provider = provider
        self.url = url
        self.keys = list(keys or [key])
        self.key = self.keys[0]
        self.model = model
        self.model_info = {"provider": provider, "name": model}

    def __call__(self, messages, *, tools=None, schema=None):
        body = {"model": self.model, "messages": wire_messages(messages), "temperature": 0}
        if self.provider == "openrouter":
            body["provider"] = {"require_parameters": True}
        if tools is not None:
            body["tools"] = tools
            # Only the initial event lookup is mandatory and takes no input.
            if (self.provider == "groq" and len(messages) == 2 and messages[-1].get("role") == "user"
                    and any(t["function"]["name"] == "get_event" for t in tools)):
                body["tools"] = [{"type": "function", "function": {
                    "name": "get_event", "description": "Read the current case.",
                    "parameters": {"type": "object", "properties": {}},
                }}]
                body["tool_choice"] = "required"
        if schema is not None:
            if self.provider == "groq":
                body["response_format"] = {"type": "json_object"}
                instruction = "Return only a JSON object matching this schema: " + json.dumps(schema)
                history = body["messages"]
                if history and history[0]["role"] == "system":
                    history[0]["content"] += "\n" + instruction
                else:
                    history.insert(0, {"role": "system", "content": instruction})
            else:
                body["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "investigator_output", "schema": schema, "strict": False,
                }}
        payload = json.dumps(body).encode("utf-8")
        for index, key in enumerate(self.keys):
            self.key = key
            request = Request(self.url, payload, {
                "Content-Type": "application/json", "Accept": "application/json",
                "User-Agent": "Shield-Investigator/1.0", "Authorization": f"Bearer {key}",
            }, method="POST")
            try:
                with urlopen(request, timeout=120) as response:
                    return read_message(json.load(response))
            except HTTPError as error:
                if error.code == 400:
                    fields = (schema or {}).get("properties", {})
                    stage = ("tool lookup" if tools is not None else "evidence selection" if "keys" in fields
                             else "review" if "decision" in fields else "judge" if "correct_decision" in fields
                             else "report")
                    raise ProviderHTTPError(self.provider, 400, f"During {stage}. {rejection_reason(error)}.") from error
                if self.provider == "groq" and error.code == 429:
                    delay = retry_after_ms(error.headers.get("Retry-After") if error.headers else None)
                    raise ProviderHTTPError(self.provider, 429, retry_delay_ms=delay) from error
                if error.code in (401, 403, 429) and index + 1 < len(self.keys):
                    continue
                raise ProviderHTTPError(self.provider, error.code) from error
            except (URLError, TimeoutError, KeyError, IndexError, TypeError, ValueError) as error:
                raise ModelError(f"Could not obtain a valid response from {self.provider}.") from error

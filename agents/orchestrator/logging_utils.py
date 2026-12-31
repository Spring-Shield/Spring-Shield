"""Correlation ID resolution and safe structured JSON logging."""
from datetime import datetime, timezone
import json
import re
import sys
from uuid import uuid4
CORRELATION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
MAX_LOG_STRING = 300
_REDACT_KEYS = frozenset({
    "api_key",
    "authorization",
    "body",
    "groq_api_key",
    "openrouter_api_key",
    "password",
    "raw_body",
    "secret",
    "token",
})
_REDACT_TOKENS = ("key", "token", "secret", "password")
def new_correlation_id():
    return str(uuid4())
def valid_correlation_id(value):
    return isinstance(value, str) and CORRELATION_ID_RE.fullmatch(value) is not None
def resolve_correlation_id(properties=None, message=None):
    if properties is not None:
        prop_cid = getattr(properties, "correlation_id", None)
        if valid_correlation_id(prop_cid):
            return prop_cid
        headers = getattr(properties, "headers", None)
        if isinstance(headers, dict):
            header_cid = headers.get("x-correlation-id")
            if valid_correlation_id(header_cid):
                return header_cid
    if isinstance(message, dict):
        msg_cid = message.get("correlation_id")
        if valid_correlation_id(msg_cid):
            return msg_cid
    return new_correlation_id()
def _sanitize_value(key, value):
    lowered = str(key).casefold()
    if lowered in _REDACT_KEYS or any(token in lowered for token in _REDACT_TOKENS):
        return "[REDACTED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else str(value)
    if len(text) > MAX_LOG_STRING:
        return text[: MAX_LOG_STRING - 3] + "..."
    return text
def log_event(event, *, correlation_id, level="INFO", stream=None, **fields):
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "event": event,
        "correlation_id": correlation_id,
    }
    for key, value in fields.items():
        record[key] = _sanitize_value(key, value)
    target = stream if stream is not None else sys.stderr
    target.write(json.dumps(record, ensure_ascii=False) + "\n")
    target.flush()
    return record

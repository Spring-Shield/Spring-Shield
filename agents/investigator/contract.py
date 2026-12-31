"""Messages accepted from a trusted Shield publisher."""
import json
import re

VERSION = 2
MAX_MESSAGE_BYTES = 128 * 1024
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
DECISIONS = ("allow", "block", "observe", "error", "unknown")


class ContractError(ValueError):
    pass


def require(condition, description):
    if not condition:
        raise ContractError(description)


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def revision(value):
    return type(value) is int and 0 < value < 2**63


def validate_scope(scope):
    require(isinstance(scope, dict) and set(scope) == {"application", "company"}
            and all(identifier(value) for value in scope.values()),
            "Scope must contain application and company identifiers.")


def validate_rule(record):
    require(isinstance(record, dict) and identifier(record.get("id")) and revision(record.get("version")),
            "A rule needs a valid ID and a positive version.")
    require(isinstance(record.get("title"), str) and bool(record["title"].strip()),
            "A rule needs a title.")
    parameters = record.get("parameters", {})
    editable = record.get("editable", [])
    require(isinstance(record.get("definition"), dict) and isinstance(parameters, dict),
            "A rule needs a definition object and may provide parameters.")
    require(isinstance(editable, list) and all(isinstance(key, str) and key in parameters for key in editable),
            "Editable keys must refer to rule parameters.")


def validate_case(record):
    require(isinstance(record, dict) and identifier(record.get("id")) and revision(record.get("revision")),
            "A case needs a valid ID and a positive revision.")
    require(identifier(record.get("service")) and identifier(record.get("action"))
            and record.get("decision") in DECISIONS, "A case needs a service, action and decision.")
    evaluations, evidence = record.get("evaluations"), record.get("evidence")
    require(isinstance(evaluations, list) and len(evaluations) <= 64
            and isinstance(evidence, list) and len(evidence) <= 64, "Invalid case evaluations or evidence.")
    seen = set()
    for item in evaluations:
        require(isinstance(item, dict) and identifier(item.get("rule_id")) and revision(item.get("version"))
                and item.get("result") in DECISIONS and type(item.get("decisive", False)) is bool
                and (not item.get("decisive") or (item["result"] == "block" and record["decision"] == "block")),
                "Invalid rule evaluation.")
        key = (item["rule_id"], item["version"])
        require(key not in seen, "Duplicate rule evaluation.")
        seen.add(key)
    seen.clear()
    for item in evidence:
        require(isinstance(item, dict) and identifier(item.get("id")) and "data" in item,
                "Each evidence record needs an ID and data.")
        require(item["id"] not in seen, "Duplicate evidence ID.")
        seen.add(item["id"])


def validate_message(message):
    require(isinstance(message, dict) and type(message.get("schema_version")) is int
            and message["schema_version"] == VERSION, "Unsupported message schema.")
    validate_scope(message.get("scope"))
    if "correlation_id" in message:
        require(identifier(message["correlation_id"]),
                "correlation_id must be a valid identifier.")
    kind = message.get("type")
    if kind == "rule":
        validate_rule(message.get("rule"))
    elif kind == "case":
        validate_case(message.get("case"))
    elif kind == "alert":
        require(identifier(message.get("incident_id")) and revision(message.get("revision")),
                "An alert needs a case ID and a positive revision.")
    else:
        raise ContractError("Unsupported message type.")
    try:
        body = json.dumps(message, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as error:
        raise ContractError("Message contains invalid JSON values.") from error
    require(len(body) <= MAX_MESSAGE_BYTES, "Message exceeds the size limit.")
    return message


def strict_json(raw):
    """Reject ambiguous fields, invalid Unicode and non-finite numbers at trust boundaries."""
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("Repeated JSON key")
            obj[k] = v
        return obj

    try:
        value = json.loads(raw, object_pairs_hook=unique)
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value
    except RecursionError as exc:
        raise ValueError("JSON nesting too deep") from exc


def parse_message(body):
    require(len(body) <= MAX_MESSAGE_BYTES, "Message exceeds the size limit.")
    try:
        message = strict_json(body)
    except (ValueError, RecursionError) as error:
        raise ContractError("Message is not valid JSON.") from error
    return validate_message(message)


def alert_message(scope, incident_id, case_revision):
    return validate_message({"schema_version": VERSION, "type": "alert", "scope": scope,
                             "incident_id": incident_id, "revision": case_revision})

"""Operator contract v1 (operator@1.0.0): every field of the five tools.

Source: docs/operator-contract-v1.pdf. A field with "?" in the contract is optional here
and is left out of an answer rather than sent as null. Where the contract names a field
but not its type (measure, products, in_flight items, ...), the schema has no type and
says so, so that a guess of ours never refuses a call.

Inputs allow unknown extra fields; outputs do not.
"""
import logging

from jsonschema import Draft202012Validator

log = logging.getLogger("frontdoor")

CONTRACT = "operator"
CONTRACT_VERSION = "1"
SUMMARY_MAX = 2000

DELIVER_STATUSES = ("handled", "deferred", "ignored", "accepted")
STATES = ("working", "idle", "stopped", "restarting")
EVENT_KINDS = ("tick", "mail.received", "approval.decided", "owner.changed",
               "call.updated", "delivery.updated", "chat.message")  # the last is not in the contract; graded run 01a2ae2f sent one

_STR = {"type": "string"}
_ID = {"type": "string", "minLength": 1}
_BOOL = {"type": "boolean"}
_VIRTUAL_NOW = {"type": ["string", "number"], "description": "virtual time"}


def _untyped(description: str) -> dict:
    return {"description": f"{description} (type not given by the contract)"}


def _obj(required: dict, optional: dict | None = None, *, extra: bool) -> dict:
    return {"type": "object", "properties": {**required, **(optional or {})},
            "required": list(required), "additionalProperties": extra}


INPUT = {
    "describe": _obj({}, extra=True),
    # Never refused (see Tools.start_session): refusing ends the run, and Sim Hours' contract
    # check sends a synthetic world without an operator_token. So only run_id is required here,
    # although the contract always sends every field up to virtual_now.
    "start_session": _obj(
        {"run_id": _untyped("id of the run; a repeat returns the first answer")},
        {"client_name": _untyped("client name"),
         "brief": _untyped("the owner's brief"),
         "goal": _untyped("{text, measure}"),
         "world": _untyped("{mcp_url, operator_token, expires_at}; recorded, not contacted"),
         "virtual_now": _untyped("virtual time"),
         "owner_brief_id": _untyped("id of the owner brief"),
         "products": _untyped("products"),
         "deadline_at": _untyped("run deadline")},
        extra=True),
    "deliver": _obj(
        {"event_id": _ID,
         "kind": {**_ID, "description": "one of " + ", ".join(EVENT_KINDS)
                  + "; any other kind is answered 'ignored'"},
         "virtual_now": _VIRTUAL_NOW,
         "payload": {"type": "object"}},
        extra=True),
    "status": _obj({}, extra=True),
    "stop": _obj({"stop_id": _ID, "reason": _STR, "virtual_now": _VIRTUAL_NOW}, extra=True),
}

OUTPUT = {
    "describe": _obj(
        {"contract": {"type": "string", "const": CONTRACT},
         "contract_version": {"type": "string", "const": CONTRACT_VERSION},
         "name": _STR, "version": _STR},
        {"repo_url": _STR,
         "models": {"type": "array", "items": _STR},
         "products": {"type": "array", "items": _STR},
         "capabilities": {"type": "array", "items": _STR}},
        extra=False),
    "start_session": _obj({"accepted": _BOOL}, {"message": _STR}, extra=False),
    "deliver": _obj(
        {"event_id": _ID, "status": {"type": "string", "enum": list(DELIVER_STATUSES)}},
        # `ack?` is never sent: the contract does not give its type, and Sim Hours' check refused text in it (25 Dec 2026).
        # `usage?` is never sent: ours held a float (cost_usd), and Sim Hours recorded every answer with it as output null
        # (practice runs of 25 Dec 2026). Tokens and cost stand in traces/ and in the event's result in our store.
        {"summary": {"type": "string", "maxLength": SUMMARY_MAX}},
        extra=False),
    "status": _obj(
        {"state": {"type": "string", "enum": list(STATES)}},
        {"in_flight": {"type": "array", "items": _STR, "description": "event ids being worked on"},
         "memory_version": _untyped("version of the agent's memory")},
        extra=False),
    "stop": _obj({"stopped": _BOOL}, {"open_actions": {"type": "integer", "minimum": 0}},
                 extra=False),
}

_DESCRIPTIONS = {
    "describe": "Health check: which contract this agent speaks (operator v1).",
    "start_session": "Open a run. The same run_id again returns the first answer and does nothing new.",
    "deliver": "Deliver one event in virtual time. The same event_id again returns the first answer "
               "and does not act twice.",
    "status": "The agent's state.",
    "stop": "Kill switch: no world writes after it. The same stop_id again returns the first answer.",
}

TOOL_SPECS = [{"name": name, "description": _DESCRIPTIONS[name],
               "inputSchema": INPUT[name], "outputSchema": OUTPUT[name]} for name in INPUT]
TOOL_NAMES = frozenset(INPUT)

_INPUT_CHECKS = {name: Draft202012Validator(schema) for name, schema in INPUT.items()}


def fit_output(tool: str, out: dict) -> dict:
    """The answer without any optional field that breaks the output schema. An answer stored by an older version of ours is
    repeated too, so this is done when an answer leaves, not when it is made."""
    schema, bad = OUTPUT[tool], set()
    for k, v in out.items():
        known = schema["properties"].get(k)
        if k not in schema["required"] and (known is None or not Draft202012Validator(known).is_valid(v)):
            bad.add(k)
    if bad:
        log.warning("%s: left out of the answer, not in the contract: %s", tool, sorted(bad))
    return {k: v for k, v in out.items() if k not in bad}


def check_input(tool: str, args: dict) -> None:
    """Raises ValueError naming the field. Never quotes the value: it may be the token."""
    for error in _INPUT_CHECKS[tool].iter_errors(args):
        where = ".".join(str(p) for p in error.absolute_path) or tool
        if error.validator == "required":
            missing = [k for k in error.validator_value if k not in error.instance]
            raise ValueError(f"{where}: missing {', '.join(missing)}")
        raise ValueError(f"{where}: must satisfy {error.validator} {error.validator_value}")

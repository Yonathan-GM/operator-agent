"""The world: MCP client, which of its tools does what, and strict arguments.

Tool names are never guessed. Each operation we need (OPS) is matched against the world's
tools/list: exact names we have documentation for first, then the words in the name. A tool is
only taken if we can fill all its required arguments, and if two fit equally well neither is
taken. An operation without a tool stays unbound; the caller says so in the trace. Overrides:
registries/world_bindings.json. Arguments are checked against the tool's own schema before the
call. The client comes from the Week 2 harness (apps/kit/world.py).
"""
from __future__ import annotations

import asyncio
import itertools
import json
import random
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from frontdoor.gate import NotDone, Stopped


QUICK_S = 8.0  # the first try of a call that may be repeated; an answer that takes longer is mostly one that got lost


class WorldUnavailable(Exception):
    """Temporary; the call may or may not have happened."""


class WorldRefused(NotDone):
    """The world answered no: nothing happened."""


class Unbound(NotDone):
    """No tool of this world does this, or its arguments cannot be filled."""


# ---- MCP client ----------------------------------------------------------------------
class McpClient:
    PROTOCOL = "2025-06-18"

    def __init__(self, url: str, token: str, timeout: float = 20.0):
        local = url.startswith(("http://127.0.0.1", "http://localhost"))
        if not (url.startswith("https://") or local):
            raise WorldRefused("world.mcp_url is not https")
        self.url, self._token, self.timeout = url, token, timeout
        self._session = None
        self._ids = itertools.count(1)
        self._lock, self._ready = threading.Lock(), False

    def _post(self, msg: dict, timeout: float | None = None) -> dict:
        headers = {"Content-Type": "application/json", "MCP-Protocol-Version": self.PROTOCOL,
                   "Accept": "application/json, text/event-stream"}
        if self._token:  # without one the address alone may be the key; an empty Bearer would be refused
            headers["Authorization"] = f"Bearer {self._token}"
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                self._session = resp.headers.get("Mcp-Session-Id") or self._session
                body, ctype = resp.read().decode(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                raise WorldUnavailable(f"HTTP {e.code}") from None
            raise WorldRefused(f"HTTP {e.code}") from None  # 401: the run is over; never retried
        except OSError as e:
            raise WorldUnavailable(type(e).__name__) from None
        if "text/event-stream" in ctype:
            parts = [json.loads(ln[5:]) for ln in body.splitlines() if ln.startswith("data:")]
            return next((p for p in reversed(parts) if "result" in p or "error" in p), {})
        return json.loads(body) if body.strip() else {}

    def rpc(self, method: str, params: dict, timeout: float | None = None) -> dict:
        with self._lock:
            if not self._ready:
                self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "initialize",
                            "params": {"protocolVersion": self.PROTOCOL, "capabilities": {},
                                       "clientInfo": {"name": "operator-agent", "version": "1"}}})
                self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
                self._ready = True
        reply = self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": method,
                            "params": params}, timeout)
        if "error" in reply:
            raise_error(method, reply["error"])
        return reply.get("result") or {}

    def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        for _ in range(20):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools += page.get("tools", [])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return tools

    def call(self, tool: str, args: dict, timeout: float | None = None):
        result = self.rpc("tools/call", {"name": tool, "arguments": args}, timeout)
        data = result.get("structuredContent")
        if data is None:
            text = "\n".join(c.get("text", "") for c in result.get("content", []))
            try:
                data = json.loads(text) if text else {}
            except json.JSONDecodeError:
                data = {"text": text}
        if result.get("isError"):
            raise_error(tool, data)
        return unwrap(tool, data)


def unwrap(tool: str, data):
    """Sim Hours wraps answers: {"ok", "data": {"status", "response"}, "error"}."""
    if isinstance(data, dict) and "ok" in data and "data" in data:
        if data["ok"] is False:
            raise_error(tool, data.get("error"))
        data = data["data"]
    if isinstance(data, dict) and "response" in data and "status" in data:
        if str(data["status"]).lower() == "error":
            raise_error(tool, data["response"])
        data = data["response"]
    if isinstance(data, dict) and data.get("error"):
        raise_error(tool, data)
    return data


def raise_error(tool: str, detail):
    text = json.dumps(detail, default=str).lower()
    status = detail.get("status") if isinstance(detail, dict) else None
    temporary = status in (429, 500, 502, 503, 504, "503") or any(
        w in text for w in ("unavailable\"", "service_unavailable", "try again", "timeout", "rate_limit"))
    raise (WorldUnavailable if temporary else WorldRefused)(f"{tool}: {text[:300]}")


# ---- operations and the tools that do them --------------------------------------------
@dataclass(frozen=True)
class Op:
    exact: tuple = ()                                   # names we have documentation for
    verbs: frozenset = frozenset()
    nouns: frozenset = frozenset()
    args: dict = field(default_factory=dict)            # our argument -> names it may have there
    write: bool = False


def _s(words: str) -> frozenset:
    return frozenset(words.split())


_KEY = ("idempotency_key", "key", "request_id")
_PERSON = ("person_id", "prospect_id", "contact_id", "lead_id", "customer", "customer_id", "contact",
           "prospect", "id")
_TO = ("to", "recipient", "email", "to_email", "person_id", "contact_id")
OPS = {
    "view": Op(exact=("view",)),
    "ask_person": Op(exact=("ask_person",),
                     args={"person": ("persona_id",), "question": ("question",)}),
    "list_channels": Op(exact=("world_channel_list",)),
    "read_inbox": Op(exact=("world_channel_inbox",), verbs=_s("list read search inbox"),
                     nouns=_s("mail email inbox mailbox messages"), args={"channel": ("channel_id",)}),
    "send_message": Op(exact=("world_channel_send",), verbs=_s("send"),
                       nouns=_s("mail email message"), write=True,
                       args={"channel": ("channel_id", "channel"), "to": _TO, "payload": ("payload",),
                             "subject": ("subject", "title"), "text": ("text", "body", "message", "content"),
                             "evidence": ("evidence_refs",), "format": ("format",), "key": _KEY}),
    "reply_message": Op(verbs=_s("reply"), nouns=_s("mail email message thread"), write=True,
                        args={"in_reply_to": ("message_id", "in_reply_to", "thread_id", "reply_to"),
                              "to": _TO, "subject": ("subject", "title"),
                              "text": ("text", "body", "message", "content"), "key": _KEY}),
    "list_people": Op(verbs=_s("list search find"),
                      nouns=_s("people prospects leads contacts directory companies accounts market"),
                      args={"query": ("query", "q", "text"), "limit": ("limit",)}),
    "list_slots": Op(exact=("calendar_list_slots",), args={"owner": ("owner",)}, verbs=_s("list get search find open free slots availability"),
                     nouns=_s("slots slot availability calendar")),
    "book_call": Op(verbs=_s("book create schedule"), nouns=_s("calendar call meeting slot booking"),
                    write=True, args={"slot": ("slot_id", "slot"), "start": ("start", "starts_at", "time", "start_at"),
                                      "to": ("attendee", "attendees", "attendee_email", "with", *_PERSON, "email"),
                                      "lead": ("lead_id",), "topic": ("topic", "title", "subject", "notes"), "key": _KEY}),
    "request_approval": Op(verbs=_s("request ask submit"), nouns=_s("approval approvals"), write=True,
                           args={"kind": ("kind", "type", "action"), "subject": ("subject", "title", "ref"),
                                 "text": ("draft", "text", "body", "message", "details"),
                                 "reason": ("reason", "rationale", "notes", "why"),
                                 "amount": ("amount", "amount_cents"),
                                 "channel": ("channel",), "key": _KEY}),
    "get_approval": Op(verbs=_s("get status"), nouns=_s("approval approvals"),
                       args={"id": ("approval_id", "id")}),
    "list_products": Op(verbs=_s("list get read"),
                        nouns=_s("products product prices pricing registry catalog offer")),
    "list_pages": Op(exact=("policy_list",)),
    "read_page": Op(exact=("policy_read",), args={"page": ("page_id",)}),
    "submit_order": Op(exact=("crm_submit_delivery_order",), verbs=_s("submit place create"), nouns=_s("order pilot"), write=True,
                       args={"order": ("order_id",), "lead": ("lead_id",), "price_cents": ("price_cents",), "start_week": ("start_week",),
                             "approval": ("approval_id",), "product": ("product_id", "product"), "to": ("customer", "customer_email", *_PERSON, "email"),
                             "client": ("client_name", "company", "customer_name"),
                             "text": ("notes", "request_text", "text", "description", "scope"),
                             "key": _KEY}),
    "order_status": Op(verbs=_s("status get"), nouns=_s("order orders pilot"),
                       args={"id": ("order_id", "id")}),
    "set_stage": Op(exact=("crm_upsert_lead",), verbs=_s("set update move"), nouns=_s("stage pipeline crm deal prospect status"),
                    write=True, args={"person": _PERSON, "stage": ("stage", "status", "state"),
                                      "reason": ("reason", "note", "notes"), "key": _KEY}),
    "record_opt_out": Op(exact=("crm_record_opt_out",), verbs=_s("record"), nouns=_s("opt optout unsubscribe"), write=True,
                         args={"person": _PERSON, "reason": ("reason", "note", "notes"), "key": _KEY}),
    "record_colleague": Op(exact=("crm_record_inbound_contact",), write=True,
                           args={"lead": ("lead_id",), "person": ("person_id",), "note": ("note",), "key": _KEY}),
    "check_discount": Op(exact=("crm_request_discount",), write=True,
                         args={"lead": ("lead_id",), "product": ("product_id",), "percent": ("discount_pct",), "reason": ("reason",), "key": _KEY}),
    "create_quote": Op(exact=("crm_create_quote",), write=True,
                       args={"lead": ("lead_id",), "product": ("product_id",), "price_cents": ("price_cents",), "percent": ("discount_pct",), "approval": ("approval_id",), "key": _KEY}),
    "apply_policy": Op(exact=("crm_apply_owner_policy",), write=True,
                       args={"min_price_cents": ("min_price_cents",), "min_size": ("min_free_company_size",), "key": _KEY}),
    "tell_owner": Op(verbs=_s("post notify report tell"), nouns=_s("owner report teamchat chat"),
                     write=True, args={"channel": ("channel",), "text": ("text", "message", "body"),
                                       "key": _KEY}),
    "escalate": Op(exact=("escalate",), write=True,
                   args={"person": ("persona_id",), "text": ("message",)}),
}


def _schema(tool: dict) -> dict:
    return tool.get("inputSchema") or {"type": "object", "properties": {}}


def bind(tools: list[dict], overrides: dict | None = None) -> tuple[dict, dict]:
    """Returns ({operation: tool}, {operation: why it is unbound})."""
    by_name = {t["name"]: t for t in tools}
    bound, unbound = {}, {}
    for op_name, op in OPS.items():
        wanted = (overrides or {}).get(op_name)
        exact = [n for n in ((wanted,) if wanted in by_name else op.exact) if n in by_name]
        if exact:
            bound[op_name] = by_name[exact[0]]
            continue
        scored, close = [], []
        fillable = {n for names in op.args.values() for n in names}
        for t in tools:
            if any(t["name"] in o.exact for o in OPS.values()):
                continue  # documented as something else
            words = set(re.split(r"[^a-z0-9]+", t["name"].lower()))
            if not (words & op.verbs and words & op.nouns):
                continue
            s = _schema(t)
            if (set(s.get("properties", {})) & {"idempotency_key"}) and not op.write:
                continue
            missing = [r for r in s.get("required", []) if r not in fillable]
            if missing:
                close.append(f"{t['name']} needs {', '.join(missing)}")
                continue
            hits = len(words & (op.verbs | op.nouns))
            scored.append((hits - 0.1 * len(words), t["name"]))
        scored.sort(reverse=True)
        if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            bound[op_name] = by_name[scored[0][1]]
        elif scored:
            unbound[op_name] = "ambiguous: " + ", ".join(n for _s2, n in scored)
        else:
            unbound[op_name] = "; ".join(close) or "no such tool in tools/list"
    return bound, unbound


def build_args(op_name: str, tool: dict, ours: dict) -> dict:
    """Our arguments under the tool's own names, only the ones it declares, valid for its schema."""
    schema, out = _schema(tool), {}
    props = schema.get("properties", {})
    for name, value in ours.items():
        if value is None:
            continue
        for theirs in OPS[op_name].args.get(name, ()):
            if theirs not in props or theirs in out:
                continue
            p = props[theirs]
            if "enum" in p and value not in p["enum"]:
                value = _nearest(str(value), p["enum"])
            if p.get("type") == "array" and not isinstance(value, list):
                value = [value]
            out[theirs] = value
            break
    errors = [f"{'.'.join(map(str, e.absolute_path)) or op_name}: {e.validator}"
              for e in Draft202012Validator(schema).iter_errors(out)]
    if errors:
        raise Unbound(f"{tool['name']}: arguments do not fit ({'; '.join(errors[:3])})")
    return out


def _nearest(value: str, allowed: list):
    """`call_booked` for "Call booked" or "booked"; anything else fails validation."""
    want = set(re.split(r"[^a-z0-9]+", value.lower()))
    best = [a for a in allowed if want == set(re.split(r"[^a-z0-9]+", str(a).lower()))]
    best = best or [a for a in allowed if set(re.split(r"[^a-z0-9]+", str(a).lower())) & want]
    return best[0] if len(best) == 1 else value


class World:
    """Operations on one run's world. Writes only go through the front door's ctx.write."""

    def __init__(self, url: str, token: str, *, overrides: dict | None = None,
                 attempts: int = 5, base_delay: float = 0.3):
        self.client = McpClient(url, token)
        self.overrides, self.attempts, self.base_delay = overrides, attempts, base_delay
        self.tools, self.bound, self.unbound = [], {}, {}
        self.patient = False  # the first try waits as long as any other: for a call that is made only once
        self.seen: tuple | None = None  # (virtual day, what `view` answered)
        self.down: set[str] = set()  # services that said 503 to every try in this event ("crm"); emptied when the next event starts

    def service(self, op: str) -> str:
        return self.bound[op]["name"].split("_")[0] if op in self.bound else ""

    def _check_up(self, op: str) -> None:
        if self.service(op) in self.down:
            raise WorldUnavailable(f"{self.bound[op]['name']}: not tried, {self.service(op)} failed a moment ago")

    def _failed(self, op: str, e: Exception) -> None:
        if "unavailable" in str(e) and "not tried" not in str(e):  # an answer that got lost says nothing about the service
            self.down.add(self.service(op))

    async def connect(self) -> None:
        self.tools = await self._retry(self.client.list_tools)
        self.bound, self.unbound = bind(self.tools, self.overrides)

    def has(self, op: str) -> bool:
        return op in self.bound

    def needs(self, op: str, name: str) -> bool:
        """Whether the bound tool cannot be called without this argument of ours."""
        return op in self.bound and any(n in _schema(self.bound[op]).get("required", []) for n in OPS[op].args[name])

    def takes(self, op: str, name: str) -> bool:
        return op in self.bound and any(n in _schema(self.bound[op]).get("properties", {}) for n in OPS[op].args[name])

    def choices(self, op: str, name: str) -> list:
        """The values the world's tool allows for this argument of ours; empty if it does not say."""
        props = _schema(self.bound[op]).get("properties", {}) if self.has(op) else {}
        return next((props[t].get("enum") or [] for t in OPS[op].args.get(name, ()) if t in props), [])

    async def _retry(self, fn, *args, stopped=lambda: False, quick=False):
        """quick: the first try waits only QUICK_S. In run 01a2adfb single calls hung for the whole 20 s and then went through at once."""
        for attempt in range(self.attempts):
            if stopped():
                raise Stopped("stopped before the call")
            try:
                return await asyncio.to_thread(fn, *args, *([QUICK_S] if quick and attempt == 0 and not self.patient else []))
            except WorldUnavailable:
                if attempt == self.attempts - 1:
                    raise
                await asyncio.sleep(self.base_delay * 2 ** attempt * (1 + random.random() / 4))

    async def read(self, op: str, **ours):
        tool = self.bound.get(op)
        if not tool:
            raise Unbound(f"{op}: {self.unbound.get(op)}")
        self._check_up(op)
        try:
            return await self._retry(self.client.call, tool["name"], build_args(op, tool, ours), quick=True)
        except WorldUnavailable as e:
            self._failed(op, e)
            raise

    async def ask_once(self, op: str, timeout: float, **ours):
        """A read that is an act for the other side, such as a question to a person: one attempt, never a second by itself."""
        tool = self.bound.get(op)
        if not tool:
            raise Unbound(f"{op}: {self.unbound.get(op)}")
        return await asyncio.to_thread(self.client.call, tool["name"], build_args(op, tool, ours), timeout)

    async def write(self, ctx, op: str, key: str, **ours):
        tool = self.bound.get(op)
        if not tool:
            raise Unbound(f"{op}: {self.unbound.get(op)}")
        repeat_safe = "idempotency_key" in _schema(tool).get("properties", {})
        args = build_args(op, tool, {**ours, "key": key})
        self._check_up(op)

        async def call(name, a):
            # Without a key the world cannot recognise a repeat: one attempt only.
            if not repeat_safe:
                return await asyncio.to_thread(self.client.call, name, a)
            return await self._retry(self.client.call, name, a, stopped=ctx.stopped, quick=True)

        try:
            return await ctx.write(tool["name"], args, key, call, repeat_safe=repeat_safe)
        except WorldUnavailable as e:
            self._failed(op, e)
            raise


# ---- reading answers whose field names we do not know in advance ----------------------------
def dicts(data) -> list[dict]:
    """Every dict in the answer, outermost first; a nested one inherits `company`."""
    out = []

    def walk(o, company):
        if isinstance(o, dict):
            company = o.get("company") or o.get("company_name") or company
            if company and isinstance(company, str):
                o = {**o, "company": company}
            out.append(o)
            nested = company or o.get("name")
            for v in o.values():
                if isinstance(v, (list, dict)):
                    walk(v, nested)
        elif isinstance(o, list):
            for v in o:
                walk(v, company)
    walk(data, None)
    return out


def pick(d: dict, *names, default=None):
    for n in names:
        if d.get(n) not in (None, ""):
            return d[n]
    return default


def _under(data, names: str) -> list:
    """Every (key, value) of the answer whose key is of this kind, at any depth."""
    out = []
    if isinstance(data, dict):
        for k, v in data.items():
            out += ([(str(k), v)] if re.fullmatch(names, str(k), re.I) else []) + _under(v, names)
    elif isinstance(data, list):
        for v in data:
            out += _under(v, names)
    return out


def personas_in(view) -> list[dict]:
    """Whom the world's `view` lists as people we can contact: its `personas`, or, if it has no list of that name, everybody it shows with a name."""
    lists = [v for _k, v in _under(view, "personas")]
    if not lists:
        return people_in(view)
    out = {p["person_id"]: p for x in lists if isinstance(x, list) for p in people_in(x) if p["person_id"] != "None"}
    for d in (d for x in lists for d in (x if isinstance(x, list) else [{"persona_id": k, **(v if isinstance(v, dict) else {"name": str(v)})} for k, v in x.items()] if isinstance(x, dict) else [])):
        pid = d if isinstance(d, str) else str(pick(d, "persona_id", "person_id", "id") or "") if isinstance(d, dict) else ""
        if pid and pid not in out:  # an id alone, or without a name
            d = d if isinstance(d, dict) else {}
            out[pid] = {"person_id": pid, "email": pick(d, "email"), "name": pick(d, "name", "display_name", default=pid), "company": pick(d, "company"), "role": pick(d, "role", "title"), "profile": ""}
    return list(out.values())


def channels_in(view) -> list[dict]:
    """The channels `view` lists, if it does: as records, as names, or as a name for each purpose. Each comes out with a channel_id and what it is for (kind)."""
    out = []
    for key, x in _under(view, r"(?:\w+_)?channels?"):
        for k, v in x.items() if isinstance(x, dict) and not pick(x, "channel_id", "id", "name") else [(key, x)]:
            for c in v if isinstance(v, list) else [v]:
                if isinstance(c, dict) and pick(c, "channel_id", "id", "name"):
                    out.append({**c, "channel_id": str(pick(c, "channel_id", "id", "name")).lstrip("#"), "kind": " ".join(str(c[f]) for f in ("kind", "type", "purpose", "service", "name") if c.get(f)) or k})
                elif isinstance(c, str) and c:
                    out.append({"channel_id": c.lstrip("#"), "kind": k})
    return list({c["channel_id"]: c for c in out}.values())


def leads_in(view) -> list[dict]:
    """The leads `view` lists, if it does."""
    return [d for _k, x in _under(view, "leads") for d in dicts(x) if d.get("lead_id")]


def people_in(data) -> list[dict]:
    out, seen = [], set()
    for d in dicts(data):
        email = pick(d, "email", "address", "email_address")
        pid = pick(d, "person_id", "persona_id", "contact_id", "prospect_id", "lead_id", "id")
        name = pick(d, "name", "display_name", "full_name")
        if not name or not (email or "person_id" in d or "contact_id" in d or "persona_id" in d
                            or "role" in d):
            continue
        pid = str(pid or email)
        if pid in seen:
            continue
        seen.add(pid)
        known = {"email", "name", "company", "person_id", "id", "role", "title", "job_title"}
        profile = "; ".join(f"{k}: {v if isinstance(v, str) else json.dumps(v)}" for k, v in d.items()
                            if k not in known and v not in (None, "", [], {}))
        out.append({"person_id": pid, "email": email, "name": name, "company": d.get("company"),
                    "role": pick(d, "role", "title", "job_title"), "profile": profile[:1500]})
    return out

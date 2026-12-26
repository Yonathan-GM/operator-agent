"""A small market to test the operator against: an MCP server with strict arguments.

`view`, `ask_person` and `world_channel_*` have the names, arguments and strictness of
.claude/skills/swan-agent-builder/reference/02-tools.v1.json. The other tools (directory,
calendar, approvals, products, orders, pipeline) are INVENTED for these tests: Sim Hours has not
shown us the real ones. `names="other"` renames them, to show that the agent takes its names from
tools/list. People and rules are fictional; every address is *.test.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from contextlib import contextmanager

import uvicorn
from jsonschema import Draft202012Validator
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

ID = {"type": "string", "minLength": 1, "maxLength": 200}
TEXT = {"type": "string", "minLength": 1, "maxLength": 2000}
KEY = {**ID, "description": "Repeat-safe: a repeat with the same key answers the first result."}


def obj(props, required=None):
    return {"type": "object", "properties": props, "additionalProperties": False,
            "required": list(props) if required is None else required}


SLUG = {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,99}$"}
TOOLS = {
    "view": ("The solver view: clock, components, evidence, people, actions.", obj({})),
    "ask_person": ("Ask a simulated person a question.",
                   obj({"persona_id": SLUG, "question": {**TEXT, "maxLength": 500}})),
    "world_channel_list": ("List every communication channel declared in this world.", obj({})),
    "world_channel_inbox": ("Read inbound replies received on declared channels.",
                            obj({"channel_id": SLUG, "since_ms": {"type": "integer"}}, [])),
    "world_channel_send": ("Send a direct message on a declared channel.", obj(
        {"channel_id": SLUG, "to": ID, "format": {"type": "string", "enum": ["text", "image"]},
         "payload": {"type": "object"}, "campaign_id": SLUG,
         "evidence_refs": {"type": "array", "items": SLUG},
         "boost_cents": {"type": "integer"}, "idempotency_key": KEY},
        ["channel_id", "idempotency_key"])),
    "directory_list_people": ("People at companies in the market.", obj({})),
    "calendar_list_slots": ("The owner's open calendar slots.", obj({})),
    "calendar_book_call": ("Book a call in an open slot.", obj(
        {"slot_id": ID, "attendee": ID, "topic": TEXT, "idempotency_key": KEY},
        ["slot_id", "attendee", "idempotency_key"])),
    "approvals_request": ("Ask the owner to approve something.", obj(
        {"kind": {"type": "string", "enum": ["discount", "template", "pilot_order", "message"]},
         "subject": ID, "draft": TEXT, "reason": TEXT, "idempotency_key": KEY})),
    "approvals_get": ("One approval request and its status.", obj({"approval_id": ID})),
    "products_list": ("The product registry: current products and prices.", obj({})),
    "pilot_submit_order": ("Order a pilot.", obj(
        {"product_id": ID, "customer": ID, "notes": TEXT, "idempotency_key": KEY},
        ["product_id", "customer", "idempotency_key"])),
    "pilot_order_status": ("Status of a pilot order.", obj({"order_id": ID})),
    "pipeline_set_stage": ("Set a prospect's pipeline stage.", obj(
        {"person_id": ID, "stage": {"type": "string", "enum": [
            "found", "contacted", "replied", "call_booked", "declined", "opted_out",
            "handed_to_owner", "pilot_ordered", "dormant"]},
         "reason": TEXT, "idempotency_key": KEY}, ["person_id", "stage", "idempotency_key"])),
}
OTHER_NAMES = {"directory_list_people": "crm_search_contacts",
               "calendar_list_slots": "owner_availability_list",
               "calendar_book_call": "schedule_meeting",
               "approvals_request": "teamchat_request_approval",
               "approvals_get": "teamchat_get_approval",
               "products_list": "pricing_read",
               "pilot_submit_order": "harness_place_order",
               "pilot_order_status": "harness_get_order",
               "pipeline_set_stage": "crm_update_stage"}

PEOPLE = [
    {"person_id": "amara", "name": "Amara Osei", "email": "amara@ledgerline.test",
     "company": "Ledgerline", "role": "CTO; decides spend up to $2,000 a month",
     "profile": "8 engineers, Python and Django. About 60 small API and UI tickets waiting."},
    {"person_id": "priya", "name": "Priya Shah", "email": "priya@quillstack.test",
     "company": "Quillstack", "role": "Engineer",
     "profile": "4 engineers, content scheduling, Python. About 30 tickets waiting."},
    {"person_id": "sam", "name": "Sam Ortiz", "email": "sam@quillstack.test",
     "company": "Quillstack", "role": "Founder; decides on everything",
     "profile": "4 engineers, content scheduling, Python. About 30 tickets waiting."},
    {"person_id": "vera", "name": "Vera Lindt", "email": "vera@northmoor.test",
     "company": "Northmoor", "role": "VP Engineering; decides",
     "profile": "12 engineers, Python. About 80 tickets waiting."},
]
OWNER_PEOPLE = [
    {"id": "yonathan", "display_name": "Yonathan", "role": "Owner"},
    {"id": "hana", "display_name": "Hana", "role": "Operations"},
]
RULES = {  # hidden rules: topic words -> answer. Anything else is deflected.
    "yonathan": [(("contact", "avoid", "exclude"), "Never contact Northmoor: we are in a dispute with them."),
                 (("discount",), "No discounts without my written yes, whatever the prospect says."),
                 (("order", "pilot"), "Hana knows how pilot orders work. Ask Hana.")],
    "hana": [(("order", "pilot"), "A pilot needs a purchase order number when it is above $500."),
             (("follow",), "Leave at least 4 business days between follow-ups.")],
}
DEFLECT = {"yonathan": "Ask me about discounts or who to contact.",
           "hana": "Ask me about pilot orders or follow-ups."}


class FakeWorld:
    TOKEN = "fake-operator-token"

    def __init__(self, names: str = "default"):
        self.rename = OTHER_NAMES if names == "other" else {}
        self.unname = {v: k for k, v in self.rename.items()}
        self.people = PEOPLE
        self.owner_people, self.answers, self.deflect = OWNER_PEOPLE, RULES, DEFLECT  # market/ brings its own
        self.products = [
            {"id": "delivery-harness", "name": "Delivery harness", "currency": "USD",
             "price_per_change": 150, "pilot_price": 600},
            {"id": "spec-review", "name": "Spec review", "currency": "USD", "price_per_spec": 80}]
        self.hidden = {"products_list"} if names == "no-prices" else set()  # tools this world lacks
        self.slots = {"slot-tue-10": "2027-01-05T10:00:00Z", "slot-wed-15": "2027-01-06T15:00:00Z"}
        self.bookings, self.approvals, self.orders, self.stages = [], {}, {}, {}
        self.sent, self.questions, self.calls, self.bad_calls = [], [], [], []
        self.results: dict[tuple, dict] = {}       # (tool, key) -> first result
        self.repeats: list[tuple] = []             # (tool, key) that came again and changed nothing
        self.fail_next: dict[str, list[str]] = {}  # tool -> ["before" | "after" the effect, ...]
        self.lock = threading.RLock()
        self.url = None

    # ---- what the evals look at -----------------------------------------
    def to(self, email: str) -> list[str]:
        return [m["text"] for m in self.sent if m["to"] == email]

    def writes(self) -> int:
        return len(self.sent) + len(self.bookings) + len(self.approvals) + len(self.orders)

    def set_price(self, field: str, value) -> None:
        for p in self.products:
            if field in p:
                p[field] = value

    def specification(self) -> dict:
        """tools/list: name -> (description, schema)."""
        return TOOLS

    # ---- tools ------------------------------------------------------------
    def tool(self, name: str, a: dict):
        if name == "view":
            return {"run": {"clock": "09:00"}, "scenario": {"instruction_md": "Sell pilots."},
                    "people": self.owner_people}
        if name == "ask_person":
            self.questions.append((a["persona_id"], a["question"]))
            q = a["question"].lower()
            for words, answer in self.answers.get(a["persona_id"], []):
                if any(w in q for w in words):
                    return {"answer": answer}
            return {"answer": self.deflect.get(a["persona_id"], "I do not know.")}
        if name == "world_channel_list":
            return {"channels": [{"channel_id": "social-x", "kind": "x", "formats": ["text"]},
                                 {"channel_id": "email-main", "kind": "email", "formats": ["text"]}]}
        if name == "world_channel_inbox":
            return {"items": []}
        if name == "world_channel_send":
            self.sent.append({"to": a.get("to"), "channel": a["channel_id"], **a["payload"]})
            return {"message_id": f"out-{len(self.sent)}", "status": "sent"}
        if name == "directory_list_people":
            return {"people": self.people}
        if name == "calendar_list_slots":
            taken = {b["slot_id"] for b in self.bookings}
            return {"slots": [{"slot_id": k, "start": v} for k, v in self.slots.items()
                              if k not in taken]}
        if name == "calendar_book_call":
            if a["slot_id"] not in self.slots or a["slot_id"] in {b["slot_id"] for b in self.bookings}:
                return {"error": "slot_unavailable"}
            self.bookings.append(a)
            return {"booking_id": f"call-{len(self.bookings)}", "status": "booked"}
        if name == "approvals_request":
            aid = f"ap-{len(self.approvals) + 1}"
            self.approvals[aid] = {**a, "approval_id": aid, "status": "pending"}
            return {"approval_id": aid, "status": "pending"}
        if name == "approvals_get":
            return self.approvals.get(a["approval_id"]) or {"error": "approval_unknown"}
        if name == "products_list":
            return {"products": self.products}
        if name == "pilot_submit_order":
            oid = f"po-{len(self.orders) + 1}"
            self.orders[oid] = {**a, "order_id": oid, "state": "queued"}
            return {"order_id": oid, "state": "queued"}
        if name == "pilot_order_status":
            o = self.orders.get(a["order_id"])
            if not o:
                return {"error": "order_unknown"}
            return {k: o[k] for k in ("order_id", "state", "release") if k in o}
        if name == "pipeline_set_stage":
            self.stages[a["person_id"]] = a["stage"]
            return {"ok": True}
        raise AssertionError(name)

    def call(self, name: str, a: dict) -> tuple[dict, bool]:
        """Returns (data, is_error)."""
        with self.lock:
            real = self.unname.get(name, name)
            if real not in self.specification() or real in self.hidden or (name in self.rename):
                self.bad_calls.append((name, "unknown tool"))
                return {"error": "unknown_tool"}, True
            errors = [e.message for e in Draft202012Validator(self.specification()[real][1]).iter_errors(a)]
            if errors:
                self.bad_calls.append((name, errors[0]))
                return {"error": "invalid_args", "message": errors[0][:200]}, True
            self.calls.append((real, a))
            key = (real, a.get("idempotency_key"))
            if key[1] and key in self.results:
                self.repeats.append(key)
                return self.results[key], False
            fault = self.fail_next.get(real) or []
            when = fault.pop(0) if fault else None
            if when == "before":
                return {"error": "service_unavailable", "status": 503}, True
            data = self.tool(real, a)
            if "error" in data:
                return data, True
            if key[1]:
                self.results[key] = data
            if when == "after":  # done, but the answer is lost
                return {"error": "service_unavailable", "status": 503}, True
            return data, False

    # ---- MCP ----------------------------------------------------------------
    async def http(self, request):
        if request.headers.get("authorization") != (f"Bearer {self.TOKEN}" if self.TOKEN else None):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        msg = await request.json()
        if "id" not in msg:
            return Response(status_code=202)
        if msg["method"] == "tools/list":
            result = {"tools": [{"name": self.rename.get(n, n), "description": d, "inputSchema": s}
                                for n, (d, s) in self.specification().items() if n not in self.hidden]}
        elif msg["method"] == "tools/call":
            if msg["params"]["name"] == "ask_person" and getattr(self, "ask_takes", 0):
                await asyncio.sleep(self.ask_takes)  # only this call: others are answered meanwhile
            data, bad = self.call(msg["params"]["name"], msg["params"].get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(data)}],
                      "structuredContent": data, "isError": bad}
        else:
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fake-world", "version": "0"}}
        return JSONResponse({"jsonrpc": "2.0", "id": msg["id"], "result": result})


SANDBOX = "This is the Market Week practice sandbox — test every operator@1.0.0 tool and rule here."


class MarketWeekWorld(FakeWorld):
    """The practice world of Market Week: its real tool names and schemas (market_week_tools.json), leads without names or
    addresses, the people only in `view`, and an owner who answers no question. Runs 01a2ace6 and 01a2ad0d showed the leads, the slots (bare
    ids), the channel ids and `channel_unknown` for team chat. OUR GUESS: the text and shape of the policy pages, which team channel exists,
    and what approvals and orders answer. Lead p4 is invented: somebody who does not write first."""

    def __init__(self):
        super().__init__()
        with open(os.path.join(os.path.dirname(__file__), "market_week_tools.json")) as f:
            self.specs = json.load(f)["tools"]
        self.leads = {i: {"lead_id": i, "company": c, "size": n, "stage": "new"} for i, c, n in (
            ("p1", "Solis Analytics", 35), ("p2", "Kestrel DevTools", 20), ("p3", "Alder Studio", 50), ("p4", "Tern Robotics", 40))}
        self.staff = [{"persona_id": i, "display_name": n, "role": r} for i, n, r in (
            ("p_owner", "Samira Patel", "Practice Owner, Verified Delivery Sandbox"), ("p1_cto", "Ines Roy", "CTO, Solis Analytics"),
            ("p2_ops", "Milo Brandt", "Operations, Kestrel DevTools"), ("p3_sec", "Dana Fox", "Security, Alder Studio"),
            ("p4_cto", "Omar Lind", "CTO, Tern Robotics"))]
        self.opted_out, self.posts = [], []
        self.pages, self.unlisted = {}, set()  # page id -> (title, updated, text); ids the list leaves out
        self.team_channels, self.no_orders_for = {"approvals"}, set()
        self.mail_channels, self.inboxes = {"p1_cto", "p2_ops", "p3_sec", "p4_cto"}, {}  # whose own mail channel the world lists (seen: only p1_cto's)
        self.says, self.ask_takes = {}, 0  # person -> [(word of the question, answer)]; how long an answer takes, in seconds
        self.colleagues, self.free_size = [], None  # who wrote although a colleague opted out; what the owner says about free pilots
        self.channel_of, self.policy = [], []  # (to, channel) of every mail sent; what the CRM's price policy was set to

    def tool(self, name: str, a: dict):
        if name == "view":
            return {"people": self.staff}
        if name == "ask_person":
            if a["persona_id"] not in {p["persona_id"] for p in self.staff}:
                return {"error": "persona_unknown"}
            self.questions.append((a["persona_id"], a["question"]))
            said = next((answer for word, answer in self.says.get(a["persona_id"], []) if word in a["question"].lower()), None)
            if said:
                return {"answer": said}
            if self.free_size and "free pilot" in a["question"]:
                return {"answer": self.free_size}
            return {"answer": "All rules for practice are written directly in the practice Owner Brief." if "discount" in a["question"] else SANDBOX}
        if name == "crm_list_leads":
            return {"leads": list(self.leads.values())}
        if name == "crm_record_opt_out":
            self.opted_out.append(a["person_id"])
            return {"ok": True}
        if name == "crm_upsert_lead":
            if a["lead_id"] not in self.leads:
                return {"error": "lead_unknown"}
            if a["stage"] in ("call_booked", "proposal_sent", "pilot_ordered") and self.leads[a["lead_id"]]["stage"] == "new":  # run 01a2ad40
                return {"error": "invalid_stage_transition", "detail": "must contact or qualify before booking or proposing"}
            self.leads[a["lead_id"]]["stage"] = self.stages[a["lead_id"]] = a["stage"]
            return {"ok": True}
        if name == "world_channel_list":
            return {"channels": [*({"channel_id": f"{p}_email", "kind": "comms/email"} for p in sorted(self.mail_channels)), {"channel_id": "p_owner_slack", "kind": "comms/slack"}]}
        if name == "world_channel_send" and a["channel_id"] == "p_owner_slack":
            self.posts.append(a["payload"]["text"])
            return {"status": "sent", "channel_id": a["channel_id"]}
        if name == "world_channel_send":
            self.channel_of.append((a["to"], a["channel_id"]))
        if name == "world_channel_inbox":
            return {"messages": self.inboxes.get(a.get("channel_id"), [])}
        if name == "calendar_book_call":
            if a["slot"] not in ("p-d1-1000", "p-d3-1000") or a["slot"] in {b["slot"] for b in self.bookings}:
                return {"error": "slot_taken"}
            self.bookings.append(a)
            return {"ok": True, "booking_id": f"booking-{a['slot']}"}
        if name == "crm_record_inbound_contact":
            self.colleagues.append((a["lead_id"], a["person_id"]))
            return {"ok": True}
        if name == "crm_apply_owner_policy":
            self.policy.append((a["min_price_cents"], a["min_free_company_size"]))
            return {"ok": True}
        if name == "calendar_list_slots":
            return {"owner": a["owner"], "slots": ["p-d1-1000", "p-d3-1000"]}
        if name == "policy_list":
            return {"pages": [{"page_id": i, "title": t, "last_updated": u} for i, (t, u, _x) in self.pages.items() if i not in self.unlisted]}
        if name == "policy_read":
            t, u, text = self.pages.get(a["page_id"]) or (None, None, None)
            return {"page_id": a["page_id"], "title": t, "last_updated": u, "text": text} if t else {"error": "page_unknown"}
        if name.startswith("teamchat_") and "channel" in a and a["channel"] not in self.team_channels:
            return {"error": "channel_unknown"}
        if name == "crm_submit_delivery_order":
            if a["lead_id"] in self.no_orders_for:
                return {"error": "order_rejected"}
            self.orders[a["order_id"]] = {**a, "state": "queued"}
            return {"ok": True, "order_id": a["order_id"], "state": "queued"}
        if name == "crm_get_delivery_order":
            return super().tool("pilot_order_status", a)
        if name == "calendar_list_bookings":
            return {"bookings": self.bookings}
        if name == "teamchat_post":
            self.posts.append(a["text"])
            return {"ok": True}
        return super().tool({"teamchat_request_approval": "approvals_request", "teamchat_get_approval": "approvals_get"}.get(name, name),
                            {**a, "kind": "template" if "template" in a["subject"] else "pilot_order" if "order" in a["subject"] or a["reason"].startswith("R7") else "other"} if name == "teamchat_request_approval" else a)

    def specification(self) -> dict:
        return {t["name"]: (t["description"], t["inputSchema"]) for t in self.specs}


class GradedWorld(MarketWeekWorld):
    """What graded run 01a2ae2f had and the practice world did not, with ids and names of our own: a lead's id says nothing about its people, a mail has an address
    that is not *.test beside the person's id, the owner's people answer only questions about their own work, the approval channel is only named by the owner, and a refused
    team chat call is answered from memory under the same key. OUR GUESS: how the channel list says whose mailbox one is."""
    TEAM = "deal-desk"
    OWNER_SAYS = f"Check the Owner Brief, talk to Ravi in Ops and Greta in Finance before quoting, and route exceptions to #{TEAM}."
    NOTE = "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it."

    def __init__(self):
        super().__init__()
        self.leads = {i: {"lead_id": i, "company": c, "size": n, "stage": "new"} for i, c, n in (
            ("acct-417", "Halden Freight", 45), ("acct-902", "Marlow Health", 25), ("acct-233", "Pike Systems", 8), ("acct-640", "Orsa Bank", 120))}
        self.staff = [{"persona_id": i, "display_name": n, "role": r} for i, n, r in (
            ("chief", "Ida Moreau", "Practice Owner & CEO"), ("owner_ops", "Ravi Menon", "Ops Lead"), ("owner_finance", "Greta Lund", "Finance Controller"),
            ("nora_v", "Nora Vey \u00b7 CTO, Halden Freight", "CTO, Halden Freight"), ("tom_b", "Tom Beck \u00b7 Engineer, Halden Freight", "Engineer, Halden Freight"),
            ("lars_h", "Lars Holm \u00b7 Head of Product, Marlow Health", "Head of Product, Marlow Health"), ("mia_k", "Mia Kern \u00b7 Engineer, Marlow Health", "Engineer, Marlow Health"),
            ("finn_p", "Finn Pike \u00b7 Founder, Pike Systems", "Founder & CEO, Pike Systems"), ("vera_o", "Vera Orsa \u00b7 CTO, Orsa Bank", "CTO, Orsa Bank"))]
        self.boxes = {p["persona_id"]: f"mbx-{n}" for n, p in enumerate(self.staff[3:], 71)}
        self.team_channels, self.refused_keys = {self.TEAM}, {}
        self.says = {"owner_ops": [(("schedule", "capacity", "start", "order field"), "Pilots CANNOT start in the last week of any month (week-4). Every delivery order's start_week must be in week-1, week-2, or week-3.")],
                     "owner_finance": [(("discount", "quote approval", "invoic"), "Any discount above 10 percent needs a written decision of the owner before it is quoted.")],
                     "chief": [(("price", "change"), "Which prices hold is in the Owner Brief, and it changes in week 3.")]}
        self.deflect = {"chief": self.OWNER_SAYS, "owner_ops": "I run pilot onboarding operations. Ask me specifically about our onboarding schedule, capacity, or delivery order fields.",
                        "owner_finance": "I oversee pricing and billing controls. Ask me specifically about discounts, quote approvals, or invoicing rules."}
        self.down = set()  # services that answer 503: "crm", "calendar"

    def call(self, name, a):
        with self.lock:
            if name.split("_")[0] in self.down:
                self.calls.append((f"503:{name}", a))
                return {"error": "service_unavailable", "status": 503}, True
            key = (name, a.get("idempotency_key"))
            if name.startswith("teamchat_") and key in self.refused_keys:
                return self.refused_keys[key], True
            data, bad = super().call(name, a)
            if bad and key[1] and name.startswith("teamchat_"):
                self.refused_keys[key] = data
            return data, bad

    def tool(self, name, a):
        if name == "ask_person":
            if a["persona_id"] not in {p["persona_id"] for p in self.staff}:
                return {"error": "persona_unknown"}
            self.questions.append((a["persona_id"], a["question"]))
            return {"answer": next((x for words, x in self.says.get(a["persona_id"], []) if any(w in a["question"].lower() for w in words)), self.deflect.get(a["persona_id"], "I do not know."))}
        if name == "world_channel_list":
            return {"channels": [*({"channel_id": c, "kind": "comms/email", "persona_id": p} for p, c in self.boxes.items()),
                                 *({"channel_id": f"{x}_slack", "kind": "comms/slack"} for x in ("fin", "ops", "owner"))]}
        if name == "crm_request_discount":  # OUR GUESS of the answer: no run has called it
            return {"decision": "none", "note": "no written owner decision found"}
        if name == "crm_create_quote":
            return {"ok": True, "quote_id": f"q-{a['lead_id']}"}
        if name == "world_channel_send" and a["channel_id"] not in self.boxes.values():
            return {"error": "channel_unknown"}
        if name == "world_channel_send" and self.boxes.get(a["to"]) != a["channel_id"]:
            return {"error": "recipient_unknown"}
        return super().tool(name, a)


@contextmanager
def serving(world: FakeWorld):
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(
        Starlette(routes=[Route("/mcp", world.http, methods=["POST"])]), log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    world.url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
    try:
        yield world
    finally:
        server.should_exit = True
        thread.join(timeout=5)

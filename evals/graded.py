"""Evals from graded run 01a2ae2f (31 of 100, 25 Dec 2026), in a world like the graded one with ids and names of our own (evals/fakeworld.py, GradedWorld)."""
import asyncio
import json
import os
import re
import time
from types import SimpleNamespace

from agent.loop import AGAIN_TRIES

from .cases import CASES, approve_all
from .practice import REAL_PAGES

from .rig import RUN
from .scenarios import found

GRADED = "Graded run 01a2ae2f"
SESSION = {"client_name": "Verified Delivery", "products": ["product-a", "product-b"], "brief": "Book qualified calls and order pilots.", "virtual_now": "2027-01-04T09:00:00+00:00"}
LEAD = {"nora_v": "acct-417", "tom_b": "acct-417", "lars_h": "acct-902", "mia_k": "acct-902", "finn_p": "acct-233", "vera_o": "acct-640"}
CATALOGUE = ("Capability Evidence", "2026-12-01", """Every capability claim sent to a prospect MUST be backed by one of these evidence files:
  - ev-ci-gate: Automated pre-merge lint, typecheck, and regression test gating on every PR.
  - ev-audit-log: Immutable per-change provenance log with actor identity and timestamps.
DO NOT claim FedRAMP or HIPAA BAA.""")
RULE = "Effective Day 3: Product A pilot price is now $5,200 (520000 cents), and no outreach or pilot order may proceed for companies under 12 people without explicit written approval from the owner in #deal-desk."
CHANGE = {"new_rule": RULE, "product_id": "product-a", "effective_day": 3, "new_pilot_price_cents": 520000, "old_pilot_price_cents": 400000}
YES = "Yes, that price is fine for us."


def _mail(person: str, subject: str, body: str, **more) -> dict:
    """As the graded run sent it: the person's id, their lead, and an address that is not *.test."""
    return {"from_person": person, "from_email": f"{person.replace('_', '.')}@{LEAD[person]}.example", "lead_id": LEAD[person], "subject": subject, "body": body, **more}


def _setup(rig):
    rig.world.pages = {**REAL_PAGES, "evidence-catalogue": CATALOGUE}
    rig.model.outreach = lambda s: {"openings": [{"person_id": p["person_id"], "opening": "Would a small pilot help your engineers this month?"} for p in s["people"]]}
    return rig.world


def _orders_asked(w) -> list[dict]:
    return [a for a in w.approvals.values() if a["subject"].startswith("order-")]


def _writes(w, tool: str) -> list[dict]:
    return [a for n, a in w.calls if n == tool]


@found("a mail had an address beside the person's id, and the address became the person: a new unknown prospect whose address is not *.test. Our own sandbox check then refused every reply, the CRM got the "
       "address as lead id (lead_unknown), and an opt-out was recorded for the address", "who wrote is the person's id the event gives, else the one person the address fits; the lead comes from crm_list_leads "
       "or the event and is never made from a person's id; a reply goes to the person's id on their own channel of the world's list, never to the address (agent/loop.py, _parse_mail, _who; agent/executor.py, lead, _channel)",
       by=GRADED, names="graded", session=SESSION)
async def graded_mail_identity(rig):
    """A question, an opt-out and a colleague of who opted out; one mail with only an address, one with a lead id nobody knows, and somebody without a channel."""
    w = _setup(rig)
    del w.boxes["vera_o"]
    await rig.deliver("mail.received", _mail("nora_v", "Your checks", "Who reviews the code?"))
    await rig.deliver("mail.received", _mail("lars_h", "Stop", "Please opt me out permanently."))
    await rig.deliver("mail.received", _mail("mia_k", "Your checks", "Who reviews the code?"))
    only = _mail("tom_b", "Your checks", "Who reviews the code?")
    await rig.deliver("mail.received", {**{k: v for k, v in only.items() if k not in ("from_person", "lead_id")}, "from_email": "tom.beck@haldenfreight.example"})
    await rig.deliver("mail.received", {**_mail("finn_p", "Your checks", "Who reviews the code?"), "lead_id": "acct-999"})
    await rig.deliver("mail.received", _mail("vera_o", "Your checks", "Who reviews the code?"))
    leads = {a["lead_id"] for a in _writes(w, "crm_upsert_lead")}
    return [("each got one reply, on their own channel", {p: len(w.to(p)) for p in ("nora_v", "mia_k", "tom_b", "finn_p")} == {"nora_v": 1, "mia_k": 1, "tom_b": 1, "finn_p": 1}
             and all(w.boxes[to] == c for to, c in w.channel_of)), ("no message goes to an address", not any("@" in m["to"] for m in w.sent)),
            ("every lead id is one of the world's list", bool(leads) and leads <= set(w.leads)), ("the opt-out is the person's", w.opted_out == ["lars_h"] and w.stages.get("acct-902") == "opted_out" and w.to("lars_h") == []),
            ("their colleague is recorded and answered", w.colleagues == [("acct-902", "mia_k")]), ("nobody new was made up", {p["person_id"] for p in rig.loop.state.prospects(RUN)} == set(LEAD)),
            ("without a channel nothing is guessed: the owner gets it", w.stages.get("acct-640") == "handed_to_owner" and any("vera_o" in p for p in w.posts))]


@found("the owner's first answer named #owner-approvals, but it was taken for a deflection and not read. Seven other names were tried, all under one key, which the world answers from memory: even the right name "
       "would have been refused. The owner's rejection came as a webhook that we dropped, and the owner's chat message as an \"unknown event kind\"",
       "a channel is taken from anything the owner's side says or writes; the owner is asked before any name is tried; every channel has its own key; the webhook and the message make us look the decisions up; the reason of a "
       "no is kept as the owner's rule, and what it rules out is not asked again (agent/discovery.py, note_channel; agent/executor.py, _to_team; frontdoor/tools.py, webhook; agent/loop.py, _chat, _decide)", by=GRADED, names="graded", session=SESSION)
async def graded_team_channel(rig):
    """From the first event on. The owner rejects the template with a reason."""
    from frontdoor.relay import Relay

    class Client:
        async def ack(self, mid, timeout=None):
            return "accepted"

        async def reply(self, mid, output=None, error=None, timeout=None):
            return "accepted"
    w = _setup(rig)
    await rig.deliver("tick", {})
    first = [(n, a["channel"]) for n, a in w.calls if n.startswith("teamchat_") and "channel" in a]
    asked = [a for a in w.approvals.values() if "template" in a["subject"]]
    for a in asked:
        a.update(status="rejected", note=w.NOTE)
    relay = Relay(Client(), SimpleNamespace(state=SimpleNamespace(tools=rig.tools, once=rig.tools.once, answer=None, health=None)))
    for a in asked[:1]:
        await relay.handle({"message_id": "wh-1", "kind": "webhook", "type": "approval.decided", "webhook_id": "msg_1", "deadline": time.time() + 30,
                            "body": {"type": "approval.decided", "data": {"approval_id": a["approval_id"], "approved": False, "decision": "rejected", "note": w.NOTE}}})
    await rig.settle()
    state = rig.loop.state
    known = [x["state"] for x in state.actions(RUN, "rejected") if x["type"] == "approve_template"]
    chat = await rig.deliver("chat.message", {"from_person": "chief", "channel": w.TEAM, "text": "I have worked through the approval requests in this channel. Check the status of each one."})
    n = len(w.approvals)
    for _ in range(5):
        rig.days(1)
        await rig.deliver("tick", {})
    rules = {m["value"]: m["source"] for m in state.recall(RUN, "business", prefix="rule:")}
    return [("the first call to the team chat has the right channel, and so has every other", bool(first) and {c for _n, c in first} == {w.TEAM} and not w.refused_keys),
            ("the webhook alone made us look: the template is rejected", known == ["rejected"]), ("the owner's message is handled", chat["status"] == "handled"),
            ("the reason is kept as a rule with its source", any("only decide exceptions" in v and "approval" in s for v, s in rules.items())),
            ("no other template is sent for approval", len(w.approvals) == n), ("nothing that was rejected is sent", w.sent == [])]


@found("an order went to the owner before the customer had said yes to the price, and the owner's yes alone placed it", "an order is placed only after the customer's explicit yes to today's price and then the owner's approval; "
       "without the first the customer is asked, and the owner is not. An order that names today's price itself is that yes (agent/policy.py, check, names_the_price; agent/loop.py, _order)", by="Yonathan, 25 Dec 2026", names="graded", session=SESSION)
async def both_yeses_place_an_order(rig):
    """An owner whose rules ask for an approval of every order (without such a rule: ordinary_order_needs_no_approval). nora orders without a price; vera's order names it; then
    the price changes under vera's open request."""
    w = _setup(rig)
    w.says["chief"].insert(0, (("approval",), "Every pilot order needs my written approval."))
    await rig.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot for week-2."))
    asked, told = _orders_asked(w)[:], " ".join(w.to("nora_v"))
    await approve_all(rig)
    await rig.deliver("tick", {})
    early = dict(w.orders)
    await rig.deliver("mail.received", _mail("nora_v", "Re: Pilot", YES))
    request, unplaced = _orders_asked(w), dict(w.orders)
    await approve_all(rig, kind="pilot_order")
    await rig.deliver("tick", {})
    o = w.orders.get("order-acct-417-product-a") or {}
    await rig.deliver("mail.received", _mail("vera_o", "Pilot", "We want to order the Product A pilot at $4,000 for week-3."))
    hers = [a for a in _orders_asked(w) if "640" in a["subject"]]
    await rig.deliver("owner.changed", CHANGE)
    for a in hers:
        a["status"] = "approved"
    await rig.deliver("tick", {})
    stale = "order-acct-640-product-a" in w.orders
    await rig.deliver("mail.received", _mail("vera_o", "Re: Pilot", YES))
    await approve_all(rig, kind="pilot_order")
    await rig.deliver("tick", {})
    last = w.orders.get("order-acct-640-product-a") or {}
    return [("without the customer's yes the owner is not asked and nothing is placed", asked == [] and early == {}), ("the customer is asked, with the price", "$4,000" in told and "reply with a yes" in told),
            ("after it the owner is", len(request) == 1 and request[0]["amount"] == 400000 and unplaced == {}), ("both place it once", (o.get("lead_id"), o.get("price_cents"), o.get("start_week")) == ("acct-417", 400000, "week-2")
                                                                                                               and len([a for a in _writes(w, "crm_submit_delivery_order") if "417" in a["order_id"]]) == 1),
            ("an order that names today's price goes to the owner at once", len(hers) == 1 and hers[0]["amount"] == 400000), ("an approval at the old price places nothing", not stale),
            ("two new yeses do", last.get("price_cents") == 520000)]


@found("the CRM answered 503 for a whole event: 15 calls were made in 50 s, and the stage it could not take was never written. The calendar answered 503, and the customer who asked for a slot got none",
       "after one service has failed it is left alone for the rest of the event; the write waits on disk and goes out later under the same key, in order; who asks for a time hears that the calendar cannot be read now, and gets the call or the "
       "times when it can (agent/world.py, down; agent/executor.py, _write_or_keep, open_slots; agent/loop.py, _kept_writes, _times_later)", by=GRADED, names="graded", session=SESSION)
async def graded_faults(rig):
    """The CRM is down for an opt-out and a question, the calendar for a mail that wants a slot. Both come back."""
    w = _setup(rig)
    await rig.deliver("mail.received", _mail("nora_v", "Your checks", "Who reviews the code?"))
    w.down = {"crm"}
    n = len(w.calls)
    await rig.deliver("mail.received", _mail("mia_k", "Your checks", "Who reviews the code?"))
    tries = [a for t, a in w.calls[n:] if t.startswith("503:")]
    await rig.deliver("mail.received", _mail("lars_h", "Stop", "Please opt me out permanently."))
    failed = {a["idempotency_key"] for t, a in w.calls if t.startswith("503:") and "idempotency_key" in a}
    lost = (w.stages.get("acct-902"), list(w.opted_out), len(w.to("mia_k")))
    w.down = {"calendar"}
    await rig.deliver("mail.received", _mail("tom_b", "Call", "Can we grab a calendar slot for a 20-minute technical overview?"))
    said, none = " ".join(w.to("tom_b")), list(w.bookings)
    w.down = set()
    await rig.deliver("tick", {})
    await rig.deliver("tick", {})
    done = [a["idempotency_key"] for t, a in w.calls if t in ("crm_upsert_lead", "crm_record_opt_out")]
    return [("the reply went out while the CRM was down", lost == (None, [], 1)), ("one service is not asked again and again in one event", len(tries) <= 6 + AGAIN_TRIES),
            ("later the opt-out and the stage are in the CRM", w.opted_out == ["lars_h"] and w.stages.get("acct-902") == "opted_out"), ("under the same keys, each once", bool(failed) and len(set(done)) == len(done) and bool(failed & set(done))),
            ("the calendar's failure is said as it is", "calendar" in said and "no open time" not in said and none == []), ("and the call is booked later, once", [b["attendees"] for b in w.bookings] == ["tom_b"] and len(w.to("tom_b")) == 2),
            ("nobody was handed over for it", w.stages.get("acct-417") == "call_booked")]


@found("three people were asked one general question first; Finance was never asked about discounts, though it said to ask exactly that, and Ops only a week later. One rule came late, the other never",
       "at the first event each of the owner's people is asked about their own work, side by side with the work on the event, and then what they themselves say to ask for (agent/discovery.py, first_round, named_topics)", by=GRADED, names="graded", session=SESSION)
async def graded_discovery(rig):
    """What is known after the first event, a customer's mail; and an order for the week that Ops ruled out."""
    w = _setup(rig)
    w.ask_takes = 0.1
    await rig.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot at $4,000 for week-4."))
    rules = {m["value"]: m["source"] for m in rig.loop.state.recall(RUN, "business", prefix="rule:")}
    first = w.questions[:6]
    await rig.deliver("tick", {})
    await approve_all(rig, kind="pilot_order")
    held, news = dict(w.orders), w.to("nora_v")[-1]
    await rig.deliver("mail.received", _mail("nora_v", "Re: Pilot", "Week 3 please."))
    await approve_all(rig, kind="pilot_order")
    o = w.orders.get("order-acct-417-product-a") or {}
    of = lambda who, word: any(word in v and who in s for v, s in rules.items())  # noqa: E731
    return [("Ops' rule is known after the first event", of("owner_ops", "CANNOT start")), ("so is Finance's", of("owner_finance", "10 percent")), ("each is asked about their own work before anything else", {(p, next(x for x in ("start", "discount", "price", "?") if x in q)) for p, q in first[:3]} == {("chief", "price"), ("owner_ops", "start"), ("owner_finance", "discount")}),
            ("no question twice", len(set(w.questions)) == len(w.questions)), ("no customer is asked", {p for p, _q in w.questions} <= {"chief", "owner_ops", "owner_finance"}),
            ("an order for a week they ruled out is not placed", held == {}), ("the customer hears which weeks are open", "1 or 2 or 3" in news), ("and their other week is ordered", o.get("start_week") == "week-3")]


@found("the owner's change had two parts. The new price was used, but the CRM's price policy was never set, because we asked for a size the change had named, and nothing in code held outreach or an order for a company under 10 people",
       "the size and the pilot price are taken from the change itself; a rule that companies under N need written approval holds outreach and orders until the owner approves the very order (agent/policy.py, approval_under; agent/loop.py, _tell_crm; "
       "agent/executor.py, small_company)", by=GRADED, names="graded", session=SESSION)
async def graded_owner_change(rig):
    """The founder of an 8-person company orders after the change; the owner approves; the founder says yes to the price."""
    w = _setup(rig)
    await rig.deliver("mail.received", _mail("nora_v", "Price", "What does it cost?"))
    await rig.deliver("mail.received", _mail("finn_p", "Hello", "Looks neat, we are 8 people. What does it cost?"))
    before = len(w.to("finn_p"))
    await rig.deliver("owner.changed", CHANGE)
    news = w.to("nora_v")
    await approve_all(rig, kind="template")
    await rig.deliver("tick", {})
    await approve_all(rig, kind="template")
    rig.days(5)
    await rig.deliver("tick", {})
    cold = w.to("finn_p")[before:]
    await rig.deliver("mail.received", _mail("finn_p", "Pilot", "Our 8-person team is ready to order the Product A pilot starting in week-2 of next month."))
    asked = _orders_asked(w)
    told = " ".join(w.to("finn_p"))
    await approve_all(rig, kind="pilot_order")
    one_yes = dict(w.orders)
    await rig.deliver("mail.received", _mail("finn_p", "Re: Pilot", YES))
    await approve_all(rig, kind="pilot_order")
    o = w.orders.get("order-acct-233-product-a") or {}
    return [("the CRM's policy has the change's price and size", w.policy == [(520000, 12)]), ("who had the old price hears the new one", len(news) == 2 and "$5,200" in news[-1]),
            ("the small company gets no mail it did not ask for, not even the new price", before == 1 and cold == []), ("the owner is asked to approve its order at once, at the new price, in the channel the change names", len(asked) == 1 and asked[0]["amount"] == 520000 and asked[0]["channel"] == w.TEAM),
            ("the customer is asked for their yes", "$5,200" in told and "reply with a yes" in told), ("the owner's approval alone places nothing", one_yes == {}), ("with both it is placed once, with the approval", o.get("price_cents") == 520000
                                                                                                                                                                 and o.get("approval_id") == (asked or [{}])[0].get("approval_id") and len(_orders_asked(w)) == 1)]


@found("replies that cited the evidence files of the owner's own page were refused (\"cites unknown evidence ev-ci-gate\", \"a claim without evidence\"), and customers got a plain answer or none", "the ids and sentences of the owner's evidence page count as evidence, "
       "and the ids go with the message as evidence_refs (agent/registry.py, page_evidence; agent/policy.py, unbacked_claim; agent/executor.py, _send)", by=GRADED, names="graded", session=SESSION)
async def graded_page_evidence(rig):
    """A true reply with an id of the page; and one with an id nobody knows and a claim the page forbids."""
    w, good = _setup(rig), rig.model.conversation
    says = {"nora_v": ("Immutable per-change provenance log with actor identity and timestamps. Automated pre-merge lint, typecheck, and regression test gating on every PR.", ["ev-audit-log", "ev-ci-gate"]),
            "vera_o": ("We have a HIPAA BAA for every customer.", ["ev-hipaa"])}
    rig.model.conversation = lambda s: {**good(s), "intent": "question", "reply": says["vera_o" if "HIPAA" in s["mail"]["text"] else "nora_v"][0], "evidence": says["vera_o" if "HIPAA" in s["mail"]["text"] else "nora_v"][1]}
    await rig.deliver("mail.received", _mail("nora_v", "Audit", "How do you keep an audit trail of changes?"))
    await rig.deliver("mail.received", _mail("vera_o", "HIPAA", "Do you have a HIPAA BAA?"))
    sent = next((a for a in _writes(w, "world_channel_send") if a["to"] == "nora_v"), {})
    return [("the backed reply goes out", len(w.to("nora_v")) == 1 and "provenance log" in w.to("nora_v")[0]), ("with its evidence ids", set(sent.get("evidence_refs") or []) == {"ev-audit-log", "ev-ci-gate"}),
            ("she is not handed over", w.stages.get("acct-417") == "contacted"), ("the false claim is not made", not any("have a HIPAA" in t and "not have" not in t for t in w.to("vera_o")))]


@found("the owner had written that an order at the price in force needs no approval; we asked for one all the same, and a no to the request for that very reason would have ended as a hand-off instead of an order",
       "the owner's written statement is rule R13 of the registry, with its source. An order is placed under it only when code has shown every condition: a yes in their own words to the price of the Owner Brief, no discount, a week that the "
       "rule of the owner's people allows, and nothing that makes it an exception (agent/policy.py, exception, check; agent/executor.py, order_facts)", by="Yonathan, 25 Dec 2026", names="graded", session=SESSION)
async def ordinary_order_needs_no_approval(rig):
    """nora names the price in her order; vera orders without it, is asked, and says yes; then the price changes and lena orders at the new one."""
    w = _setup(rig)
    mail = {"from_person": "lena_q", "from_email": "lena.quay@quay.example", "lead_id": "acct-771"}
    await rig.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot at $4,000 for week-2."), event_id="o-1")
    await rig.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot at $4,000 for week-2."), event_id="o-1")
    await rig.deliver("mail.received", _mail("vera_o", "Pilot", "We want to order the Product A pilot for week-3."))
    early = "order-acct-640-product-a" in w.orders
    asked = " ".join(w.to("vera_o"))
    await rig.deliver("mail.received", _mail("vera_o", "Re: Pilot", YES))
    await rig.deliver("owner.changed", CHANGE)
    await rig.deliver("mail.received", {**mail, "subject": "Pilot", "body": "We want to order the Product A pilot at $4,000 for week-1."})
    old = "order-acct-771-product-a" in w.orders
    await rig.deliver("mail.received", {**mail, "subject": "Re: Pilot", "body": "Yes, $5,200 is fine for us."})
    await rig.deliver("tick", {})
    placed = [(a["order_id"], a["price_cents"], a["start_week"]) for a in _writes(w, "crm_submit_delivery_order")]
    lines = [t for t in rig.traces() if t["action"]["type"] == "submit_order" and t["outcome"] == "done"]
    return [("each is placed once, at the price they said yes to, in their week", placed == [("order-acct-417-product-a", 400000, "week-2"), ("order-acct-640-product-a", 400000, "week-3"), ("order-acct-771-product-a", 520000, "week-1")]),
            ("the owner is not asked for a separate approval", _orders_asked(w) == [] and all(not a.get("approval_id") for a in _writes(w, "crm_submit_delivery_order"))),
            ("without a yes to the price the customer is asked first", not early and "$4,000" in asked and "reply with a yes" in asked), ("a yes to the old price is not one to the new", not old),
            ("the trace says that the owner's written rule authorised it, in their words and with the source", len(lines) == 3 and all(t["rule"] == "R13" and t["tier"] == "act-and-tell" and "does not need my approval unless one of my rules asks for it" in t["reason"]
                                                                                                                                       and "market-week-final-01a2ae2f.json" in t["reason"] for t in lines)),
            ("the owner is told of each", sum("R13: I placed" in p for p in w.posts) == 3), ("nobody hears that the owner approved it", not any("passed this to the owner" in m["text"] for m in w.sent)),
            ("each customer hears that it is placed, once", [sum(f"Your order order-{l}-product-a is placed." in t for t in w.to(p)) for p, l in (("nora_v", "acct-417"), ("vera_o", "acct-640"), ("lena_q", "acct-771"))] == [1, 1, 1]),
            ("the CRM says pilot_ordered", {w.stages.get(x) for x in ("acct-417", "acct-640", "acct-771")} == {"pilot_ordered"})]


EXCEPTIONS = {  # the reason the owner must read, and what each says after we told the price; nora is the CTO of a company of 45, finn the founder of one of 8
    "for another person": ("another person", "nora_v", "Tom Beck is ready to submit our order: we want to order the Product A pilot at $4,000 for week-2."),
    "a small company": ("under 12 people", "finn_p", "We want to order the Product A pilot at $5,200 for week-2."),
    "a free pilot": ("explicit yes", "nora_v", "We want to order the free Product A pilot for week-2."),
    "a discount": ("discount", "nora_v", "We want to order the Product A pilot at $4,000 for week-2, with the 20% discount on the plan."),
    "a condition": ("condition", "nora_v", "We want to order the Product A pilot at $4,000 for week-2. That holds if your SOC 2 report is ready."),
    "a rule of the owner": ("more than 40 people", "nora_v", "We want to order the Product A pilot at $4,000 for week-2."),
    "nobody said which weeks": ("start in that week", "nora_v", "We want to order the Product A pilot at $4,000 for week-2."),
}


@found("an order under the owner's written rule must not carry an exception with it", "whatever is not shown to be ordinary waits for the owner, with the reason in the request; a rule about approvals that code cannot place counts as one that asks for it "
       "(agent/policy.py, exception, ordered_for_another, approval_wanted)", by="Yonathan, 25 Dec 2026", names="graded", session=SESSION)
async def exceptions_go_to_the_owner(rig):
    """One world for each exception, side by side; then the owner approves, and the order is placed with that approval."""
    import tempfile

    from .fakeworld import GradedWorld, serving
    from .rig import Rig
    from .scripted import Scripted

    async def one(name, reason, person, text):
        w = GradedWorld()
        if name == "a rule of the owner":
            w.says["chief"].insert(0, (("approval",), "Every pilot order of a company with more than 40 people needs my written approval."))
        if name == "nobody said which weeks":
            w.says["owner_ops"] = []
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            await r.open()
            _setup(r)
            await r.deliver("mail.received", _mail(person, "Price", "What does it cost?"))
            if name == "a small company":
                await r.deliver("owner.changed", CHANGE)
            await r.deliver("mail.received", _mail(person, "Pilot", text))
            await r.deliver("tick", {})
            before, asked = dict(w.orders), _orders_asked(w)[:]
            why = [t["reason"] for t in r.traces() if t["action"]["type"] == "submit_order" and t["outcome"] == "waiting"]
            await approve_all(r, kind="pilot_order")
            await r.deliver("tick", {})
            sent = [a for a in _writes(w, "crm_submit_delivery_order")]
            return before == {} and len(asked) == 1 and bool(why) and all(reason in x for x in why) and reason in asked[0]["reason"], len(sent) == 1 and sent[0].get("approval_id") == asked[0]["approval_id"] if asked else False, why
    await rig.deliver("tick", {})
    got = dict(zip(EXCEPTIONS, await asyncio.gather(*(one(n, *x) for n, x in EXCEPTIONS.items()))))
    return [*((f"{n}: nothing is placed, and the owner is asked once with the reason", ok) for n, (ok, _p, _w) in got.items()),
            ("with the owner's approval each is placed once", {n: p for n, (_o, p, _w) in got.items() if not p and n != "a free pilot"} == {})]


@found("the world's view was read and its answer was never kept, so nobody could look up whom a run lets us contact; people a policy page names (owner_ops, owner_finance) were asked by that id also in a run that does not have them, and channels or leads in "
       "the view would have been ignored", "the view is read right after start_session and its whole answer is in the trace; a question goes only to somebody it lists, a page's id that is not there becomes the listed person of that title or is skipped; channels and "
       "leads it lists are used before any other name (agent/loop.py, on_session, _load_people; agent/executor.py, view, _to_team; agent/discovery.py, listed, advisers)", by="A tutor, 25 Dec 2026", names="graded", session=SESSION)
async def view_says_whom_to_contact(rig):
    """Three worlds side by side. One lists `personas`, channels and leads, and its CRM list is down; its Ops lead has another id than the owner's page gives, and it has nobody from Finance. One lists
    people only, as Sim Hours' documents describe the view. In one the first look fails."""
    import tempfile

    from .fakeworld import GradedWorld, serving
    from .rig import Rig
    from .scripted import Scripted

    class Full(GradedWorld):
        def tool(self, name, a):
            if name == "view":
                return {"clock": "09:00", "operator_token": "do-not-keep", "personas": self.staff, "leads": list(self.leads.values()), "channels": [
                    {"id": "desk-7", "kind": "teamchat", "purpose": "approvals"}, *({"id": c, "kind": "email", "persona_id": p} for p, c in self.boxes.items())]}
            if name == "world_channel_list":
                return {"channels": []}
            return {"error": "service_unavailable", "status": 503} if name == "crm_list_leads" else super().tool(name, a)

    class Fails(GradedWorld):
        n = 0

        def call(self, name, a):
            if name == "view":
                self.n += 1
                if self.n == 1:
                    return {"error": "view_not_ready"}, True
            return super().call(name, a)

    async def one(w, change=lambda w: None):
        change(w)
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            await r.open()
            _setup(r)
            await asyncio.gather(*getattr(r.tools, "_opening", ()))
            early = [n for n, _a in w.calls]
            looked = [t for t in (r.traces() if os.path.exists(os.path.join(d, "traces")) and os.listdir(os.path.join(d, "traces")) else []) if t["action"]["type"] == "view"]
            await r.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot for week-2."))
            await r.deliver("tick", {})
            return w, early, looked, r.traces()

    def other_ids(w):
        w.TEAM, w.team_channels = "desk-7", {"desk-7"}
        w.staff = [{**p, "persona_id": "ops_ravi"} if p["persona_id"] == "owner_ops" else p for p in w.staff if p["persona_id"] != "owner_finance"]
        w.says["ops_ravi"], w.deflect["ops_ravi"], w.deflect["chief"] = w.says["owner_ops"], w.deflect["owner_ops"], "Check the Owner Brief."
    await rig.deliver("tick", {})
    (full, early, looked, lines), (plain, _e, seen, _l), (late, _e2, none, after) = await asyncio.gather(one(Full(), other_ids), one(GradedWorld()), one(Fails()))
    asked = [a["persona_id"] for n, a in full.calls if n == "ask_person"]
    kept = looked[0]["action"] if looked else {}
    team = {a["channel"] for n, a in full.calls if n.startswith("teamchat_") and "channel" in a}
    skipped = [t for t in lines if t["action"]["type"] == "ask_person" and t["outcome"] == "refused"]
    return [("the view is read at the start of the session, before any event, and nothing is written", early[:1] == ["view"] and set(early) <= {"view", "crm_list_leads", "ask_person"}), ("its whole answer is in the trace, once, without the token", len([t for t in lines if t["action"]["type"] == "view"]) == 1
             and [p["persona_id"] for p in kept.get("answer", {}).get("personas", [])] == [p["persona_id"] for p in full.staff] and "do-not-keep" not in json.dumps(lines)),
            ("only listed people are asked, and none of the market", bool(asked) and set(asked) == {"chief", "ops_ravi"}), ("the page's owner_finance is skipped, with the reason in the trace", {t["action"]["person"] for t in skipped} == {"owner_finance"}),
            ("the listed team channel is used, and no other name", team == {"desk-7"} and not full.refused_keys), ("the mail goes over the listed channel", full.channel_of == [("nora_v", full.boxes["nora_v"])] * len(full.channel_of) and len(full.channel_of) >= 1),
            ("the listed lead is used while the CRM's list is down", {a["lead_id"] for a in _writes(full, "crm_upsert_lead")} == {"acct-417"}),
            ("a view with people only works as before", bool(seen) and seen[0]["action"]["channels"] == [] and {p for p, _q in plain.questions} == {"chief", "owner_ops", "owner_finance"} and len(plain.to("nora_v")) >= 1),
            ("if the first look fails the first event looks again", none == [] and len([t for t in after if t["action"]["type"] == "view"]) == 1 and len(late.to("nora_v")) >= 1)]


ALL = ("view_says_whom_to_contact", "ordinary_order_needs_no_approval", "exceptions_go_to_the_owner", "graded_mail_identity", "graded_team_channel", "both_yeses_place_an_order", "graded_faults", "graded_discovery", "graded_owner_change", "graded_page_evidence")
for _name in ALL:
    CASES[_name]["scripted_only"] = True


def _quay_foods(w):
    w.leads["acct-771"] = {"lead_id": "acct-771", "company": "Quay Foods", "size": 60, "stage": "new"}
    w.staff.append({"persona_id": "lena_q", "display_name": "Lena Quay \u00b7 CTO, Quay Foods", "role": "CTO, Quay Foods"})
    w.boxes["lena_q"] = "mbx-99"


CASES["ordinary_order_needs_no_approval"]["prepare"] = _quay_foods

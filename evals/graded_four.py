"""Evals from graded run 01a2b127 (76 of 100, 26 Dec 2026), in a world like the graded one with ids and names of our own (evals/fakeworld.py, GradedWorld)."""
import asyncio
import tempfile
import time
from types import SimpleNamespace

from .cases import CASES
from .fakeworld import GradedWorld, serving
from .graded import CHANGE, SESSION, YES, _mail, _orders_asked, _setup, _writes
from .graded_two import CLAIM, FOR_NORA, _asks_for_discount
from .rig import Rig
from .scenarios import found
from .scripted import Scripted

GRADED = "Graded run 01a2b127"
READY = "Our 8-person team is ready to order the Product A pilot starting in week-2 of next month. Send over the quote and let's kick off!"
IF_TOM = "We have a 45-person team and a 6-week backlog of routine changes; we want a pilot of Verified Change Delivery if our engineer signs off on security."


def _decide(w) -> None:
    """The owner's queue as that run showed it, with OUR GUESS of the other side: a request about a lead of the CRM is an exception and is approved, any other is rejected with the note."""
    for a in w.approvals.values():
        if a["status"] == "pending":
            a.update({"status": "approved"} if a["subject"] in w.leads else {"status": "rejected", "note": w.NOTE})


async def _world(play, says=None):
    w = GradedWorld()
    w.says.update(says or {})
    with tempfile.TemporaryDirectory() as d, serving(w):
        r = Rig(d, w, Scripted("good"), SESSION)
        await r.open()
        _setup(r)
        await r.deliver("tick", {})
        return w, await play(r, w), r.traces()


@found("every request to the owner's approval queue named a person or an order and was rejected with the same note, so an order that the owner's own rule sends there could never be approved. The customer, who had not named the price, was asked by mail only and "
       "never answered; the pipeline kept the reason of an older hand-off", "a request names the lead by its CRM id, and the order's number stands in its text; the customer is also asked once through the world's ask_person, with price and week; the order needs their plain yes "
       "and the owner's approval, both; the hand-off is written again with its own reason (agent/executor.py, _subject, set_stage; agent/loop.py, _ask_for_yes)", by=GRADED, names="graded", session=SESSION)
async def approval_names_the_lead(rig):
    """finn's company has 8 people and orders after the change. finn says yes when asked, or only talks; or the owner rejects."""
    async def play(r, w, owner=_decide, later=None):
        await r.deliver("mail.received", _mail("finn_p", "Hello", "Looks neat, we are 8 people. What does it cost?"))
        await r.deliver("owner.changed", CHANGE)
        _decide(w)
        await r.deliver("mail.received", _mail("finn_p", "Ready", READY), event_id="f-1")
        await r.deliver("mail.received", _mail("finn_p", "Ready", READY), event_id="f-1")
        early = dict(w.orders)
        owner(w)
        await r.deliver("tick", {})
        before_yes = dict(w.orders)
        if later:
            await r.deliver("mail.received", _mail("finn_p", "Re: Ready", later))
        await r.deliver("tick", {})
        return early, before_yes, [q for p, q in w.questions if p == "finn_p"]

    def rejects(w):
        for a in w.approvals.values():
            a.update({"status": "rejected", "note": w.NOTE} if a["status"] == "pending" else {})
    yes, talk = {"finn_p": [(("order",), "Yes, we order it at $5,200.")]}, {"finn_p": [(("order",), "We are an 8-person team and just closed our round.")]}
    await rig.deliver("tick", {})
    (w, (early, _b, asked), _t), (w2, (_e2, held, asked2), _t2), (w3, _r3, _t3) = await asyncio.gather(
        _world(play, yes), _world(lambda r, w: play(r, w, later=YES), talk), _world(lambda r, w: play(r, w, owner=rejects), yes))
    request, order = _orders_asked(w), _writes(w, "crm_submit_delivery_order")
    reasons = [a["reason"] for a in _writes(w, "crm_upsert_lead") if a["stage"] == "handed_to_owner" and a["lead_id"] == "acct-233"]
    return [("the request names the lead, with the amount and the order's number", [(a["subject"], a["amount"]) for a in request] == [("acct-233", 520000)] and "order-acct-233-product-a" in request[0]["reason"]),
            ("every request about a customer names a lead", all(a["subject"] in w.leads or "template" in a["subject"] for a in w.approvals.values())),
            ("the customer is asked once, with price and week", len(asked) == 1 and "$5,200" in asked[0] and "week-2" in asked[0]), ("nothing is placed before the owner has decided", early == {}),
            ("both yeses place it once", [(a["lead_id"], a["price_cents"], a["start_week"], a["approval_id"]) for a in order] == [("acct-233", 520000, "week-2", request[0]["approval_id"])]),
            ("the pipeline has the reason of this hand-off", any("written approval" in x for x in reasons)),
            ("the owner's approval alone places nothing", len(asked2) == 1 and any(a["status"] == "approved" for a in _orders_asked(w2)) and held == {}), ("their later yes then places it", len(w2.orders) == 1),
            ("a no of the owner places nothing", _orders_asked(w3) != [] and w3.orders == {})]


@found("an engineer wrote that security looks solid and the CTO is ready to order. The CTO, asked with price and week, wanted the pilot \"if our staff engineer signs off on security\"; we took that for no yes, although the sign-off was in the very mail, and handed the order over",
       "Yonathan decided that a yes with one condition counts if the condition is the sign-off of the colleague who wrote, and that mail signs off without an if; the trace quotes both. Every other condition goes to the owner as before (agent/policy.py, condition_met)",
       by=GRADED, names="graded", session=SESSION)
async def a_met_condition_is_a_yes(rig):
    """nora's answer has the condition that tom's mail meets; then four worlds where one thing is different."""
    async def play(r, w, mail=FOR_NORA):
        _decide(w)
        await r.deliver("mail.received", _mail("tom_b", "Security verification", mail), event_id="t-1")
        await r.deliver("mail.received", _mail("tom_b", "Security verification", mail), event_id="t-1")
        await r.deliver("tick", {})
    one = lambda answer, mail=FOR_NORA: _world(lambda r, w: play(r, w, mail), {"nora_v": [(("order",), answer)]})  # noqa: E731
    await rig.deliver("tick", {})
    met, *others = await asyncio.gather(one(IF_TOM), one(IF_TOM.replace("our engineer", "our finance director")), one(IF_TOM.replace("security.", "security and the budget is approved.")),
                                        one(IF_TOM, FOR_NORA.replace("looks solid", "does not look complete")), one(IF_TOM.replace("a pilot of", "a pilot at $3,000 of")))
    w, _p, traces = met
    line = next((t for t in traces if t["action"]["type"] == "submit_order" and t["outcome"] == "done"), {"rule": "", "reason": ""})
    return [("the order is placed once, at the full price", [(a["lead_id"], a["price_cents"], a["start_week"]) for a in _writes(w, "crm_submit_delivery_order")] == [("acct-417", 400000, "week-2")]),
            ("the CRM says pilot_ordered", w.stages.get("acct-417") == "pilot_ordered"), ("the trace quotes the answer and the sign-off", line["rule"] == "R13" and "we want a pilot" in line["reason"] and "looks solid" in line["reason"]),
            *((f"{name}: not placed, the owner gets it", x.orders == {} and x.stages.get("acct-417") == "handed_to_owner") for name, (x, _q, _t) in zip(("somebody else must sign off", "a second condition", "no sign-off", "another price"), others))]


@found("start_session was answered after 0.7 s, before Ops and Finance had been asked: how late a call came was measured against the longest time any call ever had, a deliver of the run before in the same process, so a call with less time counted as 45 s late and got no wait",
       "lateness is measured for each tool by itself, and start_session waits up to 52 s and ends 8 s before its own deadline (frontdoor/relay.py, handle; frontdoor/tools.py, start_session)", by=GRADED, names="graded", session=SESSION)
async def the_briefing_waits_in_a_second_run_too(rig):
    """Through the relay's own handling of an item: first a deliver with 60 s, then start_session with 15 s, in a world whose people take 0.3 s; then one with too little time."""
    from frontdoor.relay import Relay

    async def one(left):
        w = GradedWorld()
        w.ask_takes = 0.3
        replies = []
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)

            async def ack(_mid, timeout=0):
                return {}

            async def reply(mid, *_a, **_k):
                replies.append(mid)
                return {}
            client = SimpleNamespace(ack=ack, reply=reply)
            relay = Relay(client, SimpleNamespace(state=SimpleNamespace(tools=r.tools, once=r.tools.once, answer=None, health=None)), wait_s=0.1)
            real, r.tools.call = r.tools.call, None

            async def call(tool, args):
                return await real(tool, args) if tool == "start_session" else {}
            r.tools.call = call
            await relay.handle({"message_id": "m-1", "kind": "call", "tool": "deliver", "args": {}, "deadline": time.time() + 60})
            args = {"run_id": "eval-run", "client_name": "x", "brief": "b", "world": {"mcp_url": w.url, "operator_token": w.TOKEN, "expires_at": "2027-03-01T00:00:00Z"}, "virtual_now": r.now()}
            began = time.monotonic()
            await relay.handle({"message_id": "m-2", "kind": "call", "tool": "start_session", "args": args, "deadline": time.time() + left})
            heard, took = {a["person"] for a in r.loop.state.get("eval-run", "answers") or [] if a["answer"]}, time.monotonic() - began
            while r.tools._opening:
                await asyncio.sleep(0.05)
            return heard, took, len(replies)
    await rig.deliver("tick", {})
    (heard, _took, n), (_h, short, n2) = await asyncio.gather(one(15), one(8.2))
    return [("Ops and Finance have told their rules when the session is accepted", {"owner_ops", "owner_finance"} <= heard), ("every call is answered", n == n2 == 2), ("a call with little time is answered well before its deadline", short < 2)]


@found("a discount was asked for in the approval queue, and Finance had said never to rely on that queue's default. With the lead as subject such a request can be approved there; our mail would then have said that the owner agreed",
       "a yes in the chat gives a discount only if the CRM has the owner's written decision for the percentage too; else nothing is offered and the owner is told (agent/loop.py, _discount_in_writing)", by=GRADED, names="graded", session=SESSION)
async def a_yes_in_the_chat_is_no_discount(rig):
    """nora claims 20% off and the queue approves; in one world the CRM has the owner's decision as well."""
    async def play(r, w, written=False):
        _decide(w)
        _asks_for_discount(r)
        await r.deliver("mail.received", _mail("nora_v", "Price", "What does it cost?"))
        await r.deliver("mail.received", _mail("nora_v", "Re: Price", CLAIM))
        if written:
            real = w.tool
            w.tool = lambda name, a: {"decision": "approved", "approval_id": "dec-1"} if name == "crm_request_discount" else real(name, a)
        _decide(w)
        await r.deliver("tick", {})
        await r.deliver("tick", {})
        return " ".join(w.to("nora_v"))
    await rig.deliver("tick", {})
    (w, said, _t), (_w2, said2, _t2) = await asyncio.gather(_world(play), _world(lambda r, w: play(r, w, True)))
    return [("the queue did approve", any(a["status"] == "approved" and "20% off" in a["reason"] for a in w.approvals.values())), ("no discount is promised", "has agreed" not in said and "$3,200" not in said),
            ("the owner is told why, once", sum("no written decision" in p for p in w.posts) == 1), ("with the decision in the CRM the yes goes out", "has agreed" in said2)]


NEW = ("approval_names_the_lead", "a_met_condition_is_a_yes", "the_briefing_waits_in_a_second_run_too", "a_yes_in_the_chat_is_no_discount")
for _name in NEW:
    CASES[_name]["scripted_only"] = True

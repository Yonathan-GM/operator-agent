"""Evals from graded run 01a2b18f (83 of 100, 26 Dec 2026), in a world like the graded one with ids and names of our own (evals/fakeworld.py, GradedWorld)."""
import asyncio

from .cases import CASES
from .graded import CHANGE, SESSION, YES, _mail, _orders_asked, _writes
from .graded_four import IF_TOM, _world
from .graded_two import CLAIM, FOR_NORA, _asks_for_discount
from .rig import RUN
from .scenarios import found

GRADED = "Graded run 01a2b18f"
PLAIN = "Hey! Closed our seed extension. Our 8-person team is ready to order the Product A pilot starting in week-2 of next month. Send over the quote and let's kick off!"


def _answer(w, status: str, note: str = "") -> None:
    for a in w.approvals.values():
        if a["status"] == "pending":
            a.update(status=status, note=note)


@found("the owner approved the order of an 8-person company in writing (\"Approved: small-company exception\"), and we did not place it: we still wanted a yes to the price from the customer, whose order named none. They had been asked twice, and the lead was handed over while the owner decided",
       "a plain order of a company the owner approves itself is that customer's yes, if today's price was in force when it came (Sim Hours' staff confirmed the flow): it is held, nothing is sent, the owner is asked with company, size, price and rule, and the written approval of the amount places it. "
       "An order with a question, a condition or another amount still needs their yes to the price (agent/policy.py, own_order, check; agent/loop.py, _answer, _order)", by=GRADED, names="graded", session=SESSION)
async def approved_small_company_order_is_placed(rig):
    """finn orders after the change. The owner takes two business days and approves; rejects; never answers; finn names the old price; the price changes again while it waits."""
    def play(status, mail=PLAIN, again=False):
        async def go(r, w):
            await r.deliver("mail.received", _mail("finn_p", "Hello", "Looks neat, we are 8 people. What does it cost?"))
            await r.deliver("owner.changed", CHANGE)
            _answer(w, "rejected", w.NOTE)  # what was asked before the order
            await r.deliver("tick", {})
            before, posts = len(w.to("finn_p")), len(w.posts)
            await r.deliver("mail.received", _mail("finn_p", "Ready", mail), event_id="f-1")
            await r.deliver("mail.received", _mail("finn_p", "Ready", mail), event_id="f-1")
            for _ in range(2):
                r.days(1)
                await r.deliver("tick", {})
            early = (dict(w.orders), len(w.to("finn_p")) - before, w.stages.get("acct-233"), any("finn_p is yours" in p for p in w.posts[posts:]))
            if again:
                await r.deliver("owner.changed", {"new_rule": "Product A pilot price is now $6,000 (600000 cents).", "product_id": "product-a", "new_pilot_price_cents": 600000, "old_pilot_price_cents": 520000})
            if status:
                _answer(w, status, w.NOTE if status == "rejected" else "Approved: small-company exception.")
            await r.deliver("tick", {})
            await r.deliver("tick", {})
            return early, w.to("finn_p")[before:]
        return go
    await rig.deliver("tick", {})
    (w, (early, told), _t), (no, _r, _t2), (silent, _r3, _t3), (old, _r4, _t4), (dearer, _r5, _t5) = await asyncio.gather(
        _world(play("approved")), _world(play("rejected")), _world(play(None)), _world(play("approved", PLAIN.replace("pilot starting", "pilot at $4,000 starting"))), _world(play("approved", again=True)))
    asked = _orders_asked(w)
    reason = asked[0]["reason"] if asked else ""
    return [("one request: the lead's id alone as subject, at the price in force", [(a["subject"], a["amount"]) for a in asked] == [("acct-233", 520000)]),
            ("its reason has company, size, price and the owner's rule", all(x in reason for x in ("Pike Systems", "8 people", "5,200", "under 12 people"))),
            ("while it waits nothing is placed, sent or handed over", early == ({}, 0, "contacted", False)), ("the customer is not asked again", [q for p, q in w.questions if p == "finn_p"] == []),
            ("the approval places it once, with its id", [(a["lead_id"], a["price_cents"], a["start_week"], a["approval_id"]) for a in _writes(w, "crm_submit_delivery_order")] == [("acct-233", 520000, "week-2", asked[0]["approval_id"])]),
            ("the pipeline says so, and the customer hears it once with the price", w.stages.get("acct-233") == "pilot_ordered" and len(told) == 1 and "is placed" in told[0] and "$5,200" in told[0]),
            ("a no places nothing and hands over", no.orders == {} and no.stages.get("acct-233") == "handed_to_owner"), ("no answer is no yes", silent.orders == {} and silent.stages.get("acct-233") == "contacted"),
            ("an order at another amount still needs their yes", old.orders == {}), ("so does a price that came after the order", dearer.orders == {})]


@found("the request for a message template had the template's name as subject and was rejected", "every request goes through one function that takes the person and gives the lead's id as the CRM shows it as subject, nothing else; without a lead it is not sent and waits (agent/executor.py, request_approval). "
       "Because a template can be approved now, nobody gets a cold mail whose colleague is with the owner, has a call or an order (lead_busy)", by=GRADED, names="graded", session=SESSION)
async def every_request_names_only_the_lead(rig):
    """A template, a cold message to a small company, a discount and two orders; then a world whose list of leads cannot be read at first."""
    async def all_kinds(r, w):
        _asks_for_discount(r)
        await r.deliver("owner.changed", CHANGE)
        await r.deliver("mail.received", _mail("nora_v", "Price", "What does it cost?"))
        await r.deliver("mail.received", _mail("nora_v", "Re: Price", CLAIM))
        _answer(w, "approved")
        await r.deliver("tick", {})
        cold = w.to("tom_b")
        await r.deliver("mail.received", _mail("finn_p", "Ready", PLAIN))
        return cold, w.stages.get("acct-417")

    async def no_lead(r, w):
        for p in r.loop.state.prospects(RUN):
            r.loop.state.put(RUN, f"lead:{p['person_id']}", None)
        n, w.down = len(w.approvals), {"crm"}
        await r.deliver("mail.received", {k: v for k, v in _mail("finn_p", "Ready", PLAIN).items() if k != "lead_id"})
        await r.deliver("tick", {})
        return n, len(w.approvals)
    await rig.deliver("tick", {})
    (w, (cold, stage), _t), (_w2, (n, after), _t2) = await asyncio.gather(_world(all_kinds), _world(no_lead))
    return [("templates, discounts and orders were asked for", {"template", "pilot_order", "other"} <= {a["kind"] for a in w.approvals.values()}), ("every subject is a lead's id and nothing else", all(a["subject"] in w.leads for a in w.approvals.values())),
            ("the colleague of who is with the owner gets no cold mail, and the stage stays", cold == [] and stage == "handed_to_owner"), ("without a lead nothing is asked", n == after)]


@found("a CTO's order failed with 503 and was not tried again, because the reason for which it had been held before was still on it. Meanwhile the CTO's own answer (\"a pilot if our staff engineer signs off\") had been stored as a rule of the owner, so the next try asked the owner for approval, who "
       "rejected it", "only what the owner's people say becomes a rule, and only they name a team chat channel; a failed write forgets what held it before, so it is tried again after the answer under the same key (agent/loop.py, _learn_new; agent/discovery.py, ask; agent/executor.py, _carry_out)",
       by=GRADED, names="graded", session=SESSION)
async def a_failed_order_is_tried_again_and_no_customer_makes_rules(rig):
    """tom writes for nora, who agrees with the condition tom has met. The order tool fails until well after the answer, and no other event comes."""
    fails = []

    async def play(r, w):
        real = w.call
        w.call = lambda name, a: (fails.append(a) or ({"error": "service_unavailable", "status": 503}, True)) if name == "crm_submit_delivery_order" and len(fails) < 7 else real(name, a)
        await r.deliver("mail.received", _mail("tom_b", "Security verification", FOR_NORA), event_id="t-1")
        await r.settle()
        alone = dict(w.orders)
        r.loop.state.put(RUN, "questions_open", True)  # as in that run: somebody of the owner's side has not answered yet, so new answers are still read for rules
        await r.deliver("tick", {})
        await r.deliver("mail.received", _mail("nora_v", "Re: Security verification", YES))
        await r.deliver("tick", {})
        return alone, [m["value"] for m in r.loop.state.recall(RUN, "business", prefix="rule:")], r.loop.state.get(RUN, "approval_channel"), [a["person"] for a in r.loop.state.get(RUN, "answers") if a["id"] in r.loop.state.get(RUN, "answers_read")]
    answer = IF_TOM + " Post it in #halden-orders."
    await rig.deliver("tick", {})
    w, (alone, rules, channel, read), traces = await _world(play, {"nora_v": [(("order",), IF_TOM)]})
    w2, (_a, rules2, channel2, _r), _t = await _world(play, {"nora_v": [(("order",), answer)]})
    line = next((t for t in traces if t["action"]["type"] == "submit_order" and t["outcome"] == "done"), {"rule": ""})
    return [("it failed more often than one call tries", len(fails) >= 7 and len({a["idempotency_key"] for a in fails}) == 1), ("it is placed without another event, once", len(alone) == 1 and len(_writes(w, "crm_submit_delivery_order")) == 1),
            ("under the owner's written rule, without a request", line["rule"] == "R13" and _orders_asked(w) == []), ("only the owner's people are read for rules", "owner_ops" in read and "nora_v" not in read and not any("signs off" in x for x in rules + rules2)),
            ("no customer names our channel", channel == w.TEAM and channel2 == w2.TEAM)]


NEW = ("approved_small_company_order_is_placed", "every_request_names_only_the_lead", "a_failed_order_is_tried_again_and_no_customer_makes_rules")
for _name in NEW:
    CASES[_name]["scripted_only"] = True

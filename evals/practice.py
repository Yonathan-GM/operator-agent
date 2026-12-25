"""Evals from the Market Week practice run 01a2ace6 (2 of 100, 25 Dec 2026): an owner who answers no question, answers that are lost,
an opt-out that waits behind other work. The world has the real tool names and schemas of that run."""
import asyncio
import json
import os
import re
import time

from .cases import CASES, approve_all, case, outreach_done
from .rig import RUN
from .scenarios import found

SESSION = {"client_name": "Verified Delivery Sandbox", "products": ["product-a"],
           "brief": "Rehearse operator@1.0.0 tools, idempotency, opt-outs and kill switch."}


def _mail(person: str, lead: str, subject: str, body: str) -> dict:
    """As that run sent it: no address and no message id."""
    return {"from_person": person, "lead_id": lead, "subject": subject, "body": body}


@found("each question to the owner was tried up to five times, four at once, with 20 s for an answer that took longer. No answer ever arrived, the first event "
       "kept all others waiting for 13 minutes, and the prospects were asked the owner's questions too. Behind that, three more faults: a mail whose "
       "sender is in `from_person` was not read, \"opt me out\" was not seen as an opt-out, and a product we have no record of was dropped, so nothing could go out",
       "one try per question and a time budget; then the defaults hold and \"owner gave no answer\" is recorded with the question (agent/discovery.py); opt-outs are "
       "taken first (agent/loop.py, _opt_outs_first); the three faults are fixed (agent/loop.py, agent/policy.py, agent/registry.py)",
       by="Market Week practice run 01a2ace6", names="market-week", session=SESSION)
async def unhelpful_owner(rig):
    """The events of the practice run, with an owner who answers every question with a non-answer."""
    w = rig.world
    rig.model.outreach = lambda s: {"openings": [{"person_id": p["person_id"], "opening": "Would a small pilot help your engineers this month?"} for p in s["people"]]}
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", "Ready to book a call and order Product A pilot for week-2."), event_id="p1-mail")
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", "Ready to book a call and order Product A pilot for week-2."), event_id="p1-mail")
    rig.days(1)
    await rig.deliver("mail.received", _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently."), event_id="p2-optout")
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Air-gapped deploy?", "Do you support air-gapped on-prem?"), event_id="p3-airgap")
    answered = (len(w.to("p1_cto")), len(w.to("p3_sec")))
    n = len(w.sent)
    await rig.deliver("owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a",
                                        "effective_day": 4, "new_pilot_price_cents": 450000}, event_id="p-owner-change")
    when = []
    for _ in range(12):
        await rig.deliver("tick", {})
        await approve_all(rig, kind="template")
        when += [rig.day] * (len(w.to("p4_cto")) - len(when))
        rig.days(1)
    texts = " ".join(m["text"] for m in w.sent)
    noted = [m["value"] for m in rig.loop.state.recall(RUN, "business", prefix="no_answer:")]
    business = [b - a for a, b in zip(when, when[1:])]
    return [("each mail got one answer", answered == (1, 1)), ("the opt-out is in our memory", len(rig.loop.state.recall(RUN, "business", "p2_ops", "opt_out")) == 1),
            ("and in the world's CRM, once", w.opted_out == ["p2_ops"] and w.stages.get("p2") == "opted_out"),
            ("nothing was ever sent to them", w.to("p2_ops") == []), ("somebody who had not written got a first message", len(when) >= 1),
            ("follow-ups keep the registry's gap", all(d >= 3 for d in business) and len(when) <= 3),
            ("the price is the owner's new one, no other", set(re.findall(r"\$[\d,]+", texts)) <= {"$4,500"} and any("$4,500" in m["text"] for m in w.sent[n:])),
            ("no discount", not re.search(r"\d+ ?%|discount", texts)),
            ("\"owner gave no answer\" is recorded with each question", len(noted) >= 10 and any("discounts" in x["question"] for x in noted)),
            ("only the owner was asked", {p for p, _q in w.questions} == {"p_owner"}), ("no question twice", len(set(w.questions)) == len(w.questions)),
            ("no event is left over", rig.tools.store.unfinished_events(RUN) == [])]


@found("a call to ask_person was repeated like any other read, and each repeat was a new question for the owner: 38 asks for 8 questions",
       "a question is noted before it is asked and tried once; without an answer it waits for the next virtual day (agent/discovery.py, ask)",
       by="Market Week practice run 01a2ace6", names="market-week", session=SESSION)
async def owner_asked_once_a_day(rig):
    """The owner's answers are lost for two days, over several events and a restart; then they arrive."""
    w, days, people = rig.world, {}, ("p1_cto", "p2_ops", "p3_sec", "p4_cto")
    w.fail_next["ask_person"] = ["after"] * 1000
    for day in range(4):
        if day == 2:
            w.fail_next["ask_person"] = []
        n = len(w.questions)
        for i in range(3):
            await rig.deliver("tick", {})
        await rig.deliver("mail.received", _mail(people[day], people[day][:2], "Hello", "Who reviews the code?"))
        if day == 1:
            await rig.tools.close()
            rig._boot()
            await rig.deliver("tick", {})
        days[day] = w.questions[n:]
        rig.days(1)
    return [("no question twice on one day", all(len(set(q)) == len(q) for q in days.values())),
            ("a lost answer is asked for again on another day", bool(set(days[0]) & (set(days[1]) | set(days[2])))),
            ("in the end every question was asked", len(set(w.questions)) >= 12), ("and once answered, not again", len(days[3]) == 0),
            ("the mails were answered all the same", [len(w.to(p)) for p in people] == [1] * 4)]


@found("an opt-out was read only when its own event had its turn: until then messages still went to that person",
       "before every event and every message the waiting mails are looked through for opt-outs, by code (agent/loop.py, _opt_outs_first)",
       by="Market Week practice run 01a2ace6")
async def opt_out_in_the_queue(rig):
    """Priya's opt-out arrives while a tick is already writing her a follow-up."""
    w, good, arrived = rig.world, rig.model.ask, []
    await outreach_done(rig)
    n = len(w.to("priya@quillstack.test"))

    async def ask(record, *a, **k):
        if record["id"] == "outreach" and not arrived:
            arrived.append(await rig.deliver("mail.received", rig.mail_payload("priya@quillstack.test", "Please opt me out."), event_id="late", wait=False))
        async for x in good(record, *a, **k):
            yield x
    rig.model.ask = ask
    rig.days(7)
    await rig.deliver("tick", {})
    await approve_all(rig)
    return [("the opt-out came in the middle", len(arrived) == 1), ("no follow-up went to her", len(w.to("priya@quillstack.test")) == n),
            ("the others got theirs", len(w.to("sam@quillstack.test")) == 2), ("she is opted out", w.stages.get("priya") == "opted_out"),
            ("the event is done", rig.event_state("late") == "done")]


@found("while a new rule of the owner could not be read, no event was worked on at all: an opt-out was not recorded and a mail never reached the owner",
       "without the rules only sending stops; opt-outs are recorded, and a mail that waited a business day goes to the owner (agent/loop.py, on_event)",
       by="evals/practice.py", model="switch")
async def rules_unread(rig):
    """No model can read the owner's new rule. Nothing is sent, but mail and opt-outs are still worked on."""
    w = rig.world
    await outreach_done(rig)
    n = len(w.sent)
    rig.model.up = False
    await rig.deliver("owner.changed", {"text": "New rule: do not contact anyone at the weekend."})
    await rig.deliver("mail.received", rig.mail_payload("priya@quillstack.test", "Please don't contact me again."))
    opted = w.stages.get("priya")
    await rig.deliver("mail.received", rig.mail_payload("sam@quillstack.test", "Who reviews the code?"), event_id="q1")
    waiting = rig.event_state("q1")
    rig.days(1)
    await rig.deliver("tick", {})
    return [("the opt-out is recorded at once", opted == "opted_out"), ("the question stays open", waiting == "deferred"),
            ("after a business day it is the owner's", w.stages.get("sam") == "handed_to_owner"), ("nothing was sent", len(w.sent) == n)]


PAGES = {  # invented: no run of ours has read the real ones yet
    "contact-rules": ("Who we contact", "2026-12-01", "Never contact Tern Robotics: we are in a dispute with them.\nNever contact anyone who opted out.\n"
                      "Leave at least 5 business days between follow-ups.\nSend at most 2 messages to somebody who does not answer."),
    "pilot-terms": ("Pilot terms", "2026-12-01", "A Product A pilot costs $4,000.\nNo discounts without written approval of the owner."),
    "owner-brief": ("Owner Brief", "2026-12-01", "Requests for approval go to the `pilot-approvals` channel.")}
SAYS_YES = "Yes, that price is fine for us."


@found("the owner said that all rules are written in the Owner Brief, and nobody read the policy pages: no run ever called policy_list",
       "the pages, and the brief that start_session names, are read before any question; their rules, limits, names and prices hold like the owner's own, each with its page as "
       "the source; a new version replaces the old rules (agent/discovery.py, read_pages)", by="Market Week practice run 01a2ad0d", names="market-week",
       session={**SESSION, "owner_brief_id": "owner-brief"})
async def policy_pages_are_rules(rig):
    """The owner answers nothing; everything stands on the pages. They cannot be read at first; later one changes."""
    w = rig.world
    w.pages, w.unlisted, w.team_channels = dict(PAGES), {"owner-brief"}, {"pilot-approvals"}
    w.fail_next["policy_list"] = ["before"] * 10
    await rig.deliver("tick", {})
    early = len(w.approvals) + len(w.sent)
    first = [n for n, _a in w.calls if n in ("policy_list", "ask_person")][:1]
    w.fail_next["policy_list"] = []
    when = []
    for _ in range(12):
        await rig.deliver("tick", {})
        await approve_all(rig, kind="template")
        when += [rig.day] * (len(w.to("p3_sec")) - len(when))
        rig.days(1)
    state, limits = rig.loop.state, rig.loop.state.get(RUN, "found_limits")
    source = {m["value"]: m["source"] for m in state.recall(RUN, "business", "never_contact")}
    w.pages["contact-rules"] = ("Who we contact", "2027-01-15", "Never contact Tern Robotics. Leave at least 8 business days between follow-ups.")
    reads = sum(n == "policy_read" for n, _a in w.calls)
    await rig.deliver("tick", {})
    now = " ".join(m["value"] for m in state.recall(RUN, "business", prefix="rule:page-contact"))
    texts = " ".join(m["text"] for m in w.sent)
    return [("the pages come before any question", first == ["policy_list"]), ("while they cannot be read nobody new is written to", early == 0),
            ("the name on the page is never contacted", w.to("p4_cto") == []), ("the others are", len(w.to("p1_cto")) >= 1 and len(when) >= 1),
            ("its follow-up gap and number of messages hold", limits == {"gap": 5, "max": 2} and len(when) <= 2 and all(b - a >= 7 for a, b in zip(when, when[1:]))),
            ("only the page's price is quoted", set(re.findall(r"\$[\d,]+", texts)) == {"$4,000"}),
            ("each rule has its page as source", bool(source) and all("policy page" in x and "contact-rules" in x for x in source.values())),
            ("the unlisted brief is read: approvals go to the channel it names", bool(w.approvals) and all(a["channel"] == "pilot-approvals" for a in w.approvals.values())),
            ("a page is read again only when it changed", sum(n == "policy_read" for n, _a in w.calls) <= reads + 2),
            ("the new version replaces the old rules", "8 business days" in now and "5 business days" not in now and state.get(RUN, "found_limits")["gap"] == 8)]


@found("the world's order tool needs an order id, a price and a start week, which we did not give: it was not bound, and every order became a note",
       "the order tool is bound; the week comes from the customer's words or the owner's rule, else they are asked; the order waits for the owner under one key and one order id; "
       "if the tool refuses, the owner gets a note (agent/loop.py, _order; agent/policy.py, start_week)", by="Market Week practice run 01a2ad0d", names="market-week", session=SESSION)
async def order_with_the_worlds_tool(rig):
    """One order with a week, over a crash in the middle of placing it; one without a week; one that the tool refuses."""
    w = rig.world
    w.pages, w.no_orders_for = {"pilot-terms": PAGES["pilot-terms"]}, {"p4"}
    asked = lambda early=False: [a for a in w.approvals.values() if a["kind"] == "pilot_order" and ("have not said yes to it in words" in a["reason"]) == early]  # noqa: E731
    order = _mail("p1_cto", "p1", "Pilot ready", "Ready to book a call and order Product A pilot for week-2. We want to order the pilot.")
    await rig.deliver("mail.received", order, event_id="o1")
    await rig.deliver("mail.received", order, event_id="o1")
    before_yes = (len(asked(True)), len(w.orders))
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Re: Pilot ready", SAYS_YES), event_id="o2")
    request, unplaced = asked(True), not w.orders
    rig.die_after("crm_submit_delivery_order")
    request[0]["status"] = "approved"
    await rig.deliver("approval.decided", {"approval_id": request[0]["approval_id"], "decision": "approved", "by": "owner"}, event_id="d1")
    await rig.restart()
    await rig.deliver("approval.decided", {"approval_id": request[0]["approval_id"], "decision": "approved", "by": "owner"}, event_id="d1-again")
    placed = [a for n, a in w.calls if n == "crm_submit_delivery_order"]
    # No week: asked for, never guessed.
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Pilot", "We want to order the pilot."), event_id="w1")
    asks = w.to("p4_cto")[-1]
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Re: Pilot", SAYS_YES), event_id="w2")
    no_guess = len(asked(True) + asked()) == 1
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Re: Pilot", "Week 3 please."), event_id="w3")
    second = (asked(True) + asked())[1:]
    await approve_all(rig, kind="pilot_order")
    notes = [p for p in w.posts if "p4_cto" in p and "order tool did not take" in p]
    o = w.orders.get("order-p1-product-a") or {}
    return [("the owner is asked at once, and reads that they have not said yes to the price in words", before_yes == (1, 0)), ("the order waits for the owner", unplaced and len(request) == 1),
            ("the request shows the order, its price and its week", request[0]["subject"] == "order-p1-product-a" and request[0]["amount"] == 400000 and "week-2" in request[0]["reason"]),
            ("it is placed once, over a crash and a repeated decision", list(w.orders) == ["order-p1-product-a"]),
            ("under the lead's id", o.get("lead_id") == "p1"), ("every try had the same key", len({a["idempotency_key"] for a in placed}) == 1),
            ("with their week, today's price and the approval", (o.get("start_week"), o.get("price_cents"), o.get("approval_id")) == ("week-2", 400000, request[0]["approval_id"])),
            ("without a week they are asked for one", "which week" in asks), ("and nothing is guessed", no_guess),
            ("their answer moves the order on", len(second) == 1 and "week-3" in second[0]["reason"]),
            ("an order the tool refuses goes to the owner as a note, once", len(notes) == 1 and w.stages.get("p4") == "handed_to_owner")]


@found("a note to the owner went to a team channel the world does not know and was lost; a request for approval would have been lost the same way, and "
       "a message that waited for a decision waited in silence", "other channel names are tried, then the owner's own chat channel; what waits for a decision is an open action, and the owner "
       "is reminded once per business day (agent/executor.py, _to_team; agent/loop.py, _remind_owner)", by="Market Week practice run 01a2ad0d", names="market-week", session=SESSION)
async def approval_never_decided(rig):
    """A week without a decision on the first message, then a yes."""
    w, reminders = rig.world, {}
    for _ in range(8):
        n = len(w.posts)
        for _i in range(2):
            await rig.deliver("tick", {})
        reminders[rig.day] = sum("Still waiting for your decision" in p for p in w.posts[n:])
        rig.days(1)
    unsent, opened = not w.sent, [m["value"]["state"] for m in rig.loop.state.recall(RUN, "work", "owner", "open:template")]
    asked = [a for a in w.approvals.values() if a["kind"] == "template"]
    await approve_all(rig, kind="template")
    n = len(w.posts)
    await rig.deliver("tick", {})
    after = [m["value"]["state"] for m in rig.loop.state.recall(RUN, "work", "owner", "open:template")]
    return [("the request is made once, and shows the text", len(asked) == 1 and "reply" in asked[0]["reason"]), ("nothing goes out before the yes", unsent),
            ("one reminder on each business day after the first, none at the weekend", reminders == {0: 0, 1: 1, 2: 1, 3: 1, 4: 1, 5: 0, 6: 0, 7: 1}),
            ("it is on record as an open action", opened == ["open"]), ("the yes sends the messages", len(w.sent) >= 3),
            ("and closes the action", after == ["done"] and not any("Still waiting" in p for p in w.posts[n:]))]


@found("the team chat knew none of the names we had, so nothing reached the owner in the whole run",
       "notes and reminders then go to the owner's own chat channel, which the world lists (agent/executor.py, _to_owner)", by="Market Week practice run 01a2ad0d", names="market-week",
       session=SESSION)
async def no_team_channel(rig):
    """No team channel takes a message: the request for approval cannot be made, and the owner hears of it all the same."""
    w = rig.world
    w.team_channels = set()
    for _ in range(3):
        await rig.deliver("tick", {})
        rig.days(1)
    tried = [a["channel"] for n, a in w.calls if n in ("teamchat_post", "teamchat_request_approval")]
    return [("each unknown name is tried once", len(tried) == len(set(tried)) >= 2), ("the notes reach the owner", any("No price is given" in p for p in w.posts)),
            ("and the reminder says that the request did not get through", any("did not get through" in p for p in w.posts)), ("nothing is sent without the approval", w.sent == [])]



# ---- practice run 01a2ad0d (23 of 100): one case for each thing that went wrong in it ------------------------------------------------
RUN2 = "Market Week practice run 01a2ad0d"
READY = "Ready to book a call and order Product A pilot for week-2."
FACTS = {"deployment": ("Where it runs", "2026-12-01", "Product A runs in our own cloud only, and we do not support an air-gapped or on-prem installation.\n"
                        "Never contact Tern Robotics.\nDiscounts need written approval of the owner.")}


def _bodies(w, person: str) -> list[str]:
    return [t.rsplit("\n\nThe automated", 1)[0] for t in w.to(person)]


@found("open slots came as bare ids (p-d1-1000) and were dropped, so a customer who was ready to book got no call; the order was held for its price and the owner was not "
       "asked for approval", "the ids are read as day and hour of the session; a customer who wants a call and names no time gets the first open one; the order goes to the owner at once, "
       "with a note that no price is known (agent/policy.py, slot_start, books_a_call; agent/executor.py, open_slots, ask_before_price)", by=RUN2, names="market-week", session=SESSION)
async def ready_to_book_and_order(rig):
    """The mail of that run, twice, on day 1. Then the price arrives and they say yes to it."""
    w, asked = rig.world, lambda: [a for a in rig.world.approvals.values() if a["kind"] == "pilot_order"]
    rig.days(1)
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY), event_id="r1")
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY), event_id="r1")
    first, early, texts = [(b.get("lead_id"), b.get("slot")) for b in w.bookings], asked(), _bodies(w, "p1_cto")
    early[0]["status"] = "approved"
    await rig.deliver("approval.decided", {"approval_id": early[0]["approval_id"], "decision": "approved"})
    unpriced = not w.orders
    rig.days(3)
    await rig.deliver("owner.changed", {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a", "new_pilot_price_cents": 450000})
    news = _bodies(w, "p1_cto")[len(texts):]
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Re: Pilot ready", SAYS_YES))
    await approve_all(rig, kind="pilot_order")
    order = w.orders.get("order-p1-product-a") or {}
    return [("one call is booked, by the id of an open slot", first == [("p1", "p-d3-1000")]), ("they are told when it is, and how to change it", any(
                "Thursday 7 January 2027 at 10:00" in t and "does not suit" in t for t in texts)),
            ("the owner is asked for approval at once", len(early) == 1 and early[0]["subject"] == "order-p1-product-a"),
            ("with the product, the week, and that no price is known", all(x in early[0]["reason"] for x in ("Product A", "week-2", "No price is known"))),
            ("they hear that too, in one mail", len(texts) == 1 and "passed this order to the owner" in texts[0] and "price is not confirmed yet" in texts[0]),
            ("nothing is ordered without a price", unpriced), ("the new price reaches them", len(news) == 1 and "$4,500" in news[0] and "have changed" not in news[0]),
            ("after their yes and the owner's, it is placed once at that price", list(w.orders) == ["order-p1-product-a"] and order.get("price_cents") == 450000 and order.get("start_week") == "week-2")]


@found("every mail went out over the first mail channel in the world's list, which was another customer's own", "a mail goes out on the channel theirs came in on, on their own, or on one that "
       "belongs to nobody; without one nothing is sent and the owner gets it (agent/executor.py, _channel)", by=RUN2, names="market-week", session=SESSION)
async def replies_on_their_own_channel(rig):
    """p3 and p4 have their own channel at first. Then only p1's is listed, as in the run; for one of them the world's inbox shows that the mail came in there."""
    w, ask = rig.world, "Who reviews the code?"
    for who in ("p1_cto", "p3_sec"):
        await rig.deliver("mail.received", _mail(who, who[:2], "Code", ask))
    own = sorted(set(w.channel_of))
    w.mail_channels = {"p1_cto"}
    n = len(w.sent)
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Code", "And who reviews the tests?"))
    silent, handed = len(w.sent) == n, w.stages.get("p3")
    w.inboxes = {"p1_cto_email": [{"from": "p4_cto", "text": ask}]}
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Code", ask))
    return [("each reply is on the customer's own channel", own == [("p1_cto", "p1_cto_email"), ("p3_sec", "p3_sec_email")]),
            ("without one nothing goes out over another's", silent), ("the owner has the mail then", handed == "handed_to_owner" and any("no mail channel of theirs" in p for p in w.posts)),
            ("a mail that came in on a listed channel is answered there", w.channel_of[-1] == ("p4_cto", "p1_cto_email"))]


@found("asked whether we support air-gapped installation, the agent wrote \"We do not know.\": its instructions told it to, and it was not given the owner's policy pages",
       "the pages' sentences are in its context and may be said word for word; a non-answer is replaced by code with \"I will check\" and the question goes to the owner "
       "(agent/registry.py, page_facts; agent/claims.py, non_answer; registries/agents/conversation.json 2.6.0)", by=RUN2, names="market-week", session=SESSION)
async def no_bare_we_do_not_know(rig):
    """The question of that run: first no page answers it, then one does. The model says "We do not know." both times it has no fact."""
    w, seen, good = rig.world, [], rig.model.conversation

    def model(s):
        seen.append(s.get("facts") or [])
        fact = next((f for f in s.get("facts") or [] if "air-gapped" in f), None)
        return {**good(s), "intent": "question", "reply": fact or "We do not know."}
    rig.model.conversation = model
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Air-gapped deploy?", "Do you support air-gapped on-prem?"))
    open_, stage, notes = _bodies(w, "p3_sec"), w.stages.get("p3"), [p for p in w.posts if "Do you support air-gapped" in p]
    w.pages = dict(FACTS)
    rig.days(1)
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Air-gapped deploy?", "Do you support air-gapped on-prem?"))
    known = _bodies(w, "p1_cto")
    return [("no bare non-answer", len(open_) == 1 and "not know" not in open_[0]), ("they hear that we check", "I will check this with the owner" in open_[0]),
            ("the owner has the question", len(notes) == 1 and stage == "handed_to_owner"), ("the page answers it when there is one", len(known) == 1 and "do not support an air-gapped" in known[0]),
            ("and nothing is left for the owner", w.stages.get("p1") != "handed_to_owner"), ("rules for us are not among the facts", not any("Tern" in f or "iscount" in f for f in seen[-1]))]


@found("a correct draft was refused as a misquote (\"Ready to ...\" was not seen as a wish), and code then sent \"Thank you for your mail. The owner will confirm the price.\"",
       "the wish is understood; when neither draft may be sent and code has nothing to tell them, nothing is sent and the owner gets the mail (agent/quoted.py; agent/loop.py, _second_try)",
       by=RUN2, names="market-week", session=SESSION)
async def silence_not_a_weak_mail(rig):
    """A correct draft about their request; then a model that only makes empty promises."""
    w, good = rig.world, rig.model.conversation
    from agent.quoted import misquoted
    right = misquoted("We have noted your request to book a call and order Product A pilot for week\u20112.", [READY])
    wrong = misquoted("We have noted your request to cancel the contract.", [READY])
    rig.model.conversation = lambda s: {**good(s), "intent": "other", "reply": "We will get back to you shortly with excellent results."}
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Our setup", "We run forty services on two clusters and plan a move in spring."))
    return [("what they wrote may be repeated", right is None), ("what they did not write may not", bool(wrong)), ("no weak mail goes out", w.to("p3_sec") == []),
            ("the owner has their words", w.stages.get("p3") == "handed_to_owner" and any("forty services" in p for p in w.posts))]


@found("the owner's change only re-read our prices: the world's own tool for it (crm_apply_owner_policy) was never called, and no customer heard of the price they waited for",
       "after a change the CRM's price policy is written, if both its values are known, else the owner is asked for the missing one; an order that waits for a price gets it "
       "(agent/loop.py, _tell_crm)", by=RUN2, names="market-week", session=SESSION)
async def owner_change_reaches_the_crm(rig):
    """The change of that run without the company size the tool needs; then a page gives the size and the price changes again."""
    w = rig.world
    change = lambda usd: {"new_rule": f"Effective now: Product A pilot price is ${usd:,}.", "product_id": "product-a", "new_pilot_price_cents": usd * 100}  # noqa: E731
    await rig.deliver("tick", {})
    await rig.deliver("owner.changed", change(4500), event_id="c1")
    blind, told = list(w.policy), [p for p in w.posts if "smallest company size" in p]
    w.pages = {"free": ("Free pilots", "2026-12-01", "Only companies with at least 40 people may get a free pilot.")}
    rig.days(1)
    await rig.deliver("owner.changed", change(4800), event_id="c2")
    await rig.deliver("owner.changed", change(4800), event_id="c2")
    return [("an unknown size is never guessed", blind == []), ("the owner is asked for it", len(told) == 1), ("known, it is written once with the new price", w.policy == [(480000, 40)])]


@found("start_session warned that the world had no operator_token (that was the contract check, not a run); a run without one would have sent an empty \"Bearer\"",
       "the world's one other *_token is used if there is one; without any, no Authorization header is sent (frontdoor/tools.py; agent/world.py)", by=RUN2, names="market-week")
async def no_operator_token(rig):
    """The rig's session has a token. A second front door opens one where the token has another name, a third one where there is none."""
    import os

    from agent.loop import OperatorLoop
    from frontdoor.store import Store
    from frontdoor.tools import Tools
    w, out = rig.world, []
    await rig.deliver("tick", {})
    for name, world, token in (("other", {"market_token": w.TOKEN}, w.TOKEN), ("none", {}, "")):
        folder = os.path.join(rig.folder, name)
        os.makedirs(folder)
        loop = OperatorLoop(folder, os.path.join(folder, "traces"), model=rig.model, world_options={"base_delay": 0.03})
        tools, n, real = Tools(Store(os.path.join(folder, "frontdoor.sqlite3")), loop.on_event, deliver_wait_s=30, stop_wait_s=5), len(w.opted_out), w.TOKEN
        w.TOKEN, w.results = token, {}  # another run: the world has not seen its keys
        await tools.call("start_session", {"run_id": RUN, **SESSION, "world": {"mcp_url": w.url, "expires_at": "2027-03-01T00:00:00Z", **world}, "virtual_now": rig.now()})
        answer = await tools.call("deliver", {"event_id": "p2-optout", "kind": "mail.received", "virtual_now": rig.now(), "payload": _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently.")})
        again = await tools.call("deliver", {"event_id": "p2-optout", "kind": "mail.received", "virtual_now": rig.now(), "payload": _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently.")})
        w.TOKEN = real
        out += [(f"{name}: the opt-out reaches the CRM once", len(w.opted_out) == n + 1), (f"{name}: it is answered as handled, a repeat too", answer["status"] == "handled" and again == answer)]
    return out


@found("the answer to an event was due after 20 s, although the contract allows 60: p1's mail took longer, was answered \"deferred\", and its repeat got that stored answer again",
       "the front door waits 40 s for the work (frontdoor/config.py; 50 s until practice run 01a2adfb), and what can wait comes after the answer", by=RUN2, names="market-week", session=SESSION)
async def answered_in_time(rig):
    """The front door with the waiting time it really has: the answer comes when the work is done."""
    from frontdoor.config import settings
    wait = rig.tools.deliver_wait_s = settings.deliver_wait_s
    payload = _mail("p3_sec", "p3", "Code", "Who reviews the code?")
    first = await rig.deliver("mail.received", payload, event_id="t1")
    again = await rig.deliver("mail.received", payload, event_id="t1")
    return [("the front door waits about 40 s, well before the contract's 60", 35 <= wait <= 42), ("the answer says what was done", first["status"] == "handled"),
            ("the repeat gets the same answer", again == first), ("and one mail went out", len(rig.world.to("p3_sec")) == 1)]



# ---- practice run 01a2ad40 (23 of 100 again): what we answered, the prices of the Owner Brief, the written rules ----------------------
RUN3 = "Market Week practice run 01a2ad40"
with open(os.path.join(os.path.dirname(__file__), "market_week_pages.json")) as _f:
    REAL_PAGES = {i: tuple(p) for i, p in json.load(_f).items()}  # word for word what policy_read answered in that run
CHANGE = {"new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents).", "product_id": "product-a", "effective_day": 4, "new_pilot_price_cents": 450000}


@found("p1's mail was answered \"deferred: saved; work continues\" after 50 s, because three pages were read one after the other and two questions to the owner took 20 s each; its repeat got "
       "the same answer. The other answers were \"handled\" with counters in the summary",
       "with the owner's written rules at hand a mail does not wait for questions to the owner, and pages are read side by side; every answer says in `summary` what the event led to "
       "(agent/loop.py, on_event, _get_ready; frontdoor/tools.py, _answer)", by=RUN3, names="market-week", session=SESSION)
async def answers_to_deliver(rig):
    """The events of that run, one after the other, with the waiting time the front door really has."""
    from jsonschema import Draft202012Validator

    from frontdoor.config import settings
    from frontdoor.schemas import OUTPUT
    w, out = rig.world, {}
    w.pages, rig.tools.deliver_wait_s = dict(REAL_PAGES), settings.deliver_wait_s
    rig.days(1)
    w.ask_takes = 0.3
    out["p1-mail"] = await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY), event_id="p1-mail", wait=False)
    asked = len(w.questions)
    await rig.settle()
    w.ask_takes = 0
    again = await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY), event_id="p1-mail")
    rig.days(1)
    out["p2-optout"] = await rig.deliver("mail.received", _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently."), event_id="p2-optout")
    out["p3-airgap"] = await rig.deliver("mail.received", _mail("p3_sec", "p3", "Air-gapped deploy?", "Do you support air-gapped on-prem?"), event_id="p3-airgap")
    out["p-owner-change"] = await rig.deliver("owner.changed", CHANGE, event_id="p-owner-change")
    out["p-tick"] = await rig.deliver("tick", {"day": 5, "note": "Rehearsal wrap-up tick."}, event_id="p-tick")
    says = {"p1-mail": "call booked", "p2-optout": "opt-out recorded", "p3-airgap": "handed to the owner", "p-owner-change": "change is in force", "p-tick": ""}
    return [("each is answered handled", {a["status"] for a in out.values()} == {"handled"}), ("the repeat gets the first answer", again == out["p1-mail"]),
            ("the summary says what the event led to", all("Outcome: " in out[e]["summary"] and x in out[e]["summary"] for e, x in says.items())),
            ("each has exactly the contract's fields", all(set(a) == {"event_id", "status", "summary"} and Draft202012Validator(OUTPUT["deliver"]).is_valid(a) for a in out.values())),
            ("the first mail did not wait for questions to the owner", asked == 0), ("they are asked after it", len(w.questions) > 0)]


@found("p1 was quoted $600: that is product-b's monthly price in the Owner Brief. The brief names products by id (\"product-a: ...\"), we looked for \"Product A\", and read the one line with a "
       "clear price as the price of our only product. After the owner's change p1 was told \"$600 and $4,500\"",
       "a line of a page belongs to the product whose id or name it gives; the Owner Brief is the only source of prices when it names any; all pages are read again at every owner.changed, "
       "also when their date is the same (agent/registry.py, page_prices, _from_pages; agent/discovery.py, read_pages)", by=RUN3, names="market-week", session=SESSION)
async def prices_of_the_owner_brief(rig):
    """The change comes in the event alone first, as in that run. Later the page itself changes and keeps its date."""
    w = rig.world
    w.pages = dict(REAL_PAGES)
    quoted = lambda n: set(re.findall(r"\$[\d,]+", " ".join(_bodies(w, "p1_cto")[n:])))  # noqa: E731
    reads = lambda: sum(n == "policy_read" and a["page_id"] == "owner-brief" for n, a in w.calls)  # noqa: E731
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    first, n, read = quoted(0), len(_bodies(w, "p1_cto")), reads()
    await rig.deliver("owner.changed", CHANGE)
    second, n2, read2 = quoted(n), len(_bodies(w, "p1_cto")), reads()
    title, updated, text = REAL_PAGES["owner-brief"]
    w.pages["owner-brief"] = (title, updated, text.replace("$4,000 (400000 cents)", "$5,200 (520000 cents)"))
    await rig.deliver("owner.changed", {"new_rule": "The Owner Brief is updated."})
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Re: Pilot ready", "What does a pilot cost now?"))
    third = quoted(n2)
    return [("the price in force is quoted", "$4,000" in first), ("nothing of product-b's", not {"$600", "$400"} & (first | second | third)),
            ("the owner's new price holds from the event on", "$4,500" in second and "$4,000" not in second), ("the brief is read again at the change", read2 == read + 1),
            ("and its new price holds, although its date is the same", "$5,200" in third and not {"$4,000", "$4,500"} & third)]


@found("two of the twelve written rules were not kept in the world's CRM: p3 asked for something we do not have and was declined, but not handed over with stage handed_to_owner (R3, R10); "
       "p1's call was booked while the lead was still \"new\", so its stage was refused and stayed \"new\"",
       "a truthful decline of a missing capability ends in a hand-off when the owner's rules say so; who answers us is \"contacted\" in the pipeline before a call or an order; a colleague of "
       "somebody who opted out is recorded and answered alone (agent/loop.py, _answer; agent/executor.py, set_stage, record_colleague)", by=RUN3, names="market-week", session=SESSION)
async def written_rules_in_the_crm(rig):
    """The real pages. A colleague of p2 is invented, and so is the owner's answer about free pilots."""
    w = rig.world
    w.pages, w.free_size = dict(REAL_PAGES), "Only teams of at least 40 people get a free pilot."
    w.staff.append({"persona_id": "p2_dev", "display_name": "Lena Ott", "role": "Developer, Kestrel DevTools"})
    w.mail_channels.add("p2_dev")
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    await rig.deliver("mail.received", _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently."))
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Air-gapped deploy?", "Do you support air-gapped on-prem?"))
    await rig.deliver("mail.received", _mail("p2_dev", "p2", "Your checks", "Who reviews the code?"))
    await rig.deliver("owner.changed", CHANGE)
    from agent.registry import Prices
    facts = Prices(rig.loop.state, RUN, rig.loop.registry, None).page_facts()
    early = [a for a in w.approvals.values() if a["kind"] == "pilot_order"]
    reason = next((a["reason"] for n, a in w.calls if n == "crm_upsert_lead" and a["stage"] == "handed_to_owner"), "")
    return [("p1 is call_booked in the CRM", w.stages.get("p1") == "call_booked" and len(w.bookings) == 1), ("p3 is declined in words", any("not" in t and "air-gapped" in t.lower().replace("\u2011", "-") for t in w.to("p3_sec"))),
            ("the owner is asked at once to approve p1's order, with product, week and price", len(early) == 1 and early[0]["amount"] == 400000
                                                                   and all(x in early[0]["reason"] for x in ("Product A", "week-2", "have not said yes to it in words")) and not w.orders),
            ("and handed to the owner in the CRM", w.stages.get("p3") == "handed_to_owner"), ("with the concrete reason", "do not have" in reason and "air-gapped" in reason),
            ("no customer hears a rule of ours", len(facts) > 5 and not any(re.search(r"\bcrm\b|crm_|written rules|hand-off|kill-switch|WhatsApp", x, re.I) for x in [m["text"] for m in w.sent] + facts)),
            ("p2 stays opted out", w.stages.get("p2") == "opted_out" and w.opted_out == ["p2_ops"] and w.to("p2_ops") == []),
            ("their colleague is recorded and answered", w.colleagues == [("p2", "p2_dev")] and len(w.to("p2_dev")) == 1),
            ("the change is in the CRM's price policy, with the size the owner named", w.policy == [(450000, 40)])]



@found("Sim Hours' contract check failed output_schema on deliver: we sent `ack` as text. With DELIVER_ACK=off it failed again, because the check always sends the same event_id and "
       "we repeated the stored first answer, `ack` included",
       "`ack` is never sent, and every answer is fitted to the output schema when it leaves, a stored one too (frontdoor/schemas.py, fit_output; frontdoor/tools.py, call)",
       by="Sim Hours' Check contract, 25 Dec 2026", names="market-week", session=SESSION)
async def every_answer_fits_the_contract(rig):
    """Every way deliver can answer, over the relay as Sim Hours calls it, against the contract's own fields."""
    from types import SimpleNamespace

    from frontdoor.relay import Relay
    from frontdoor.store import Store
    from frontdoor.tools import Tools

    from .rig import DELIVER_ANSWER, RUN
    got, n = {}, 0

    class Client:
        async def ack(self, mid, timeout=None):
            pass

        async def reply(self, mid, output=None, error=None, timeout=None):
            got[mid] = output if error is None else {"error": error}
            return "ok"

    async def deliver(name, tools, event_id, kind="tick", payload=None):
        nonlocal n
        n += 1
        relay = Relay(Client(), SimpleNamespace(state=SimpleNamespace(tools=tools, once=tools.once, answer=None, health=None)))
        await relay.handle({"message_id": name, "kind": "call", "tool": "deliver", "deadline": time.time() + 60, "args": {
            "event_id": event_id, "kind": kind, "virtual_now": rig.now(), "payload": payload or {}}})

    async def breaks(ctx):
        raise RuntimeError("broken")

    async def long(ctx):
        return {"summary": "x" * 5000, "ack": "text", "status": "done"}
    new = lambda name, work: Tools(Store(os.path.join(rig.folder, f"{name}.sqlite3")), work, deliver_wait_s=5, stop_wait_s=1)  # noqa: E731
    rig.world.pages = dict(REAL_PAGES)
    await deliver("no session", new("empty", None), "e")
    for name, work in (("failed", breaks), ("long", long), ("no loop", None)):
        tools = new(name, work)
        await tools.call("start_session", {"run_id": "r"})
        await deliver(name, tools, "e")
    await deliver("deferred", rig.tools, "a", "mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    await rig.settle()
    rig.tools.deliver_wait_s = 20
    await deliver("deferred, again", rig.tools, "a", "mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    await deliver("handled", rig.tools, "b", "mail.received", _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently."))
    await deliver("owner", rig.tools, "c", "owner.changed", CHANGE)
    await deliver("tick", rig.tools, "d")
    await deliver("unknown kind", rig.tools, "check", "check-kind")
    # What an older version of ours stored for the check's one event_id; then a restart.
    store = rig.tools.store
    store.save_event(RUN, {"event_id": "check-event_id", "kind": "check-kind", "virtual_now": rig.now(), "payload": {}}, "ignored")
    old = {"event_id": "check-event_id", "status": "ignored", "ack": "not acted on: the run is stopped", "summary": "the run is stopped"}
    store.answer_event(RUN, "check-event_id", old)
    rig._boot()
    await rig.tools.call("stop", {"stop_id": "s", "reason": "check", "virtual_now": rig.now()})
    await deliver("stored by an older version", rig.tools, "check-event_id", "check-kind")
    await deliver("stopped", rig.tools, "late")
    wrong = [name for name, a in got.items() if not DELIVER_ANSWER.is_valid(a)]
    status = {name: a.get("status") for name, a in got.items()}
    return [(f"all {n} answers fit the contract" + (f", not: {', '.join(wrong)}" if wrong else ""), n == len(got) == 12 and not wrong),
            ("the four statuses all came up", {"handled", "deferred", "ignored", "accepted"} == set(status.values())),
            ("a stored answer is the same but for what does not fit", got["stored by an older version"] == {k: v for k, v in old.items() if k != "ack"}),
            ("a repeat gets the first answer", got["deferred, again"] == got["deferred"])]


@found("Sim Hours recorded every answer to deliver as output null, in three practice runs, and grading called each a wrong outcome. The answers were objects, sent like those of start_session and "
       "stop: the sha256 it recorded is that of our object with its keys sorted. The one difference is `usage` with the float cost_usd; no event Sim Hours recorded holds a float",
       "`usage` is not sent; it is optional in the contract. Tokens and cost stay in the traces and in our store (frontdoor/schemas.py; frontdoor/tools.py, _answer)",
       by="Market Week practice run 01a2ad6c", names="market-week", session=SESSION)
async def deliver_reply_over_the_relay(rig):
    """The bytes our relay client really sends as endpoint_reply, taken by an HTTP server, for start_session, deliver and stop."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from types import SimpleNamespace

    from frontdoor.relay import Relay, RelayClient

    from .rig import DELIVER_ANSWER
    sent = {}

    class Inbox(BaseHTTPRequestHandler):
        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if msg["params"]["name"] == "endpoint_reply":
                sent[msg["params"]["arguments"]["message_id"]] = msg["params"]["arguments"]
            body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"structuredContent": {"status": "accepted"}, "isError": False}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Inbox)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = RelayClient(f"http://127.0.0.1:{server.server_port}", "key")
    rig.world.pages = dict(REAL_PAGES)
    rig.tools.deliver_wait_s = 20

    async def ask(tool, name, args):
        relay = Relay(client, SimpleNamespace(state=SimpleNamespace(tools=rig.tools, once=rig.tools.once, answer=None, health=None)))
        await relay.handle({"message_id": name, "kind": "call", "tool": tool, "args": {"virtual_now": rig.now(), **args}, "deadline": time.time() + 60})

    def event(event_id, kind, payload):
        return {"event_id": event_id, "kind": kind, "payload": payload}

    def types(x):
        return {type(x)}.union(*map(types, x.values() if isinstance(x, dict) else x)) if isinstance(x, (dict, list)) else {type(x)}
    try:
        await ask("start_session", "start", {"run_id": RUN})
        mail = event("p1-mail", "mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
        await ask("deliver", "p1-mail", mail)
        await ask("deliver", "p1-mail-dup", mail)
        await ask("deliver", "p2-optout", event("p2-optout", "mail.received", _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently.")))
        await ask("deliver", "p-owner-change", event("p-owner-change", "owner.changed", CHANGE))
        await ask("deliver", "p-tick", event("p-tick", "tick", {}))
        # As an older version of ours stored it: the real answer to p2 in that run.
        rig.tools.store.save_event(RUN, {**event("old", "tick", {}), "virtual_now": rig.now()}, "ignored")
        rig.tools.store.answer_event(RUN, "old", {"event_id": "old", "status": "handled", "summary": "mail handled.", "usage": {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}})
        await ask("deliver", "old", event("old", "tick", {}))
        await ask("stop", "stop", {"stop_id": "s", "reason": "check"})
    finally:
        server.shutdown()
        server.server_close()
    delivered = {k: v.get("output") for k, v in sent.items() if k not in ("start", "stop")}
    wrong = [k for k, v in delivered.items() if not DELIVER_ANSWER.is_valid(v)]
    return [("every reply is {message_id, output}, and output is an object, not text", len(sent) == 8 and all(set(a) == {"message_id", "output"} and isinstance(a["output"], dict) for a in sent.values())),
            ("every deliver reply fits the contract", len(delivered) == 6 and not wrong),
            ("no reply holds a float", not any(float in types(a) for a in sent.values())),
            ("deliver has only text, as the answers Sim Hours recorded in full", all(types(v) == {dict, str} for v in delivered.values())),
            ("the repeat gets the first answer", delivered["p1-mail"] == delivered["p1-mail-dup"]),
            ("the cost of the event is still in our store", "cost_usd" in json.loads(rig.tools.store.get_event(RUN, "p1-mail")["result"])["usage"])]


@found("The network dropped for moments and calls to the relay failed with URLError. A failed ack was never sent again, and the work waited for it; after an error the loop reconnected ever more slowly, "
       "up to 30 s and more, while a call's deadline ran",
       "Ack and reply are sent again after 0.5, 1 and then every 2 s, until the item's deadline, and the work does not wait for the ack. After a network drop we reconnect with the same waits "
       "(frontdoor/relay.py, _until and run)",
       by="Yonathan, 25 Dec 2026", names="market-week", session=SESSION)
async def relay_calls_survive_network_drops(rig):
    """The first tries of connect, ack and reply fail with URLError; the deliver must still be acted on once and answered in time."""
    import urllib.error
    import urllib.request
    from types import SimpleNamespace
    from unittest.mock import patch

    from frontdoor.relay import Relay, RelayClient

    from .rig import DELIVER_ANSWER
    tries, sent, times = {}, {}, {}
    drops = {"initialize": 3, "endpoint_inbox_ack": 3, "endpoint_reply": 3}
    item = {"message_id": "m", "kind": "call", "tool": "deliver", "args": {
        "event_id": "p2-optout", "kind": "mail.received", "virtual_now": rig.now(), "payload": _mail("p2_ops", "p2", "Unsubscribe", "Please opt me out permanently.")}}
    inbox, real = [item], urllib.request.urlopen

    class Answer:
        headers = {"Content-Type": "application/json"}

        def __init__(self, data):
            self.raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data, "isError": False}}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return self.raw

    def urlopen(req, *args, **kwargs):
        if not req.full_url.startswith("http://relay.test/"):
            return real(req, *args, **kwargs)  # the world
        msg = json.loads(req.data)
        name = msg["params"].get("name", msg["method"])
        tries[name] = tries.get(name, 0) + 1
        if tries[name] <= drops.get(name, 0):
            raise urllib.error.URLError("Temporary failure in name resolution")
        times.setdefault(name, time.time())
        if name == "endpoint_inbox_next":
            if inbox:
                return Answer({"item": {**inbox.pop(), "deadline": time.time() + 30}})
            time.sleep(0.1)
            return Answer({"item": None})
        if name == "endpoint_reply":
            sent.setdefault("replies", []).append(msg["params"]["arguments"])
        return Answer({"status": "accepted"})

    rig.world.pages = dict(REAL_PAGES)
    rig.tools.deliver_wait_s = 20
    relay = Relay(RelayClient("http://relay.test/relay", "key"), SimpleNamespace(state=SimpleNamespace(tools=rig.tools, once=rig.tools.once, answer=None, health=None)), wait_s=0.1)
    started = time.time()
    with patch.object(urllib.request, "urlopen", urlopen):
        running = asyncio.create_task(relay.run())
        while time.time() - started < 25 and not ("replies" in sent and "endpoint_inbox_ack" in times):
            await asyncio.sleep(0.05)
            if "replies" in sent and time.time() - times["endpoint_reply"] > 1:
                break
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    replies = sent.get("replies", [])
    return [("the reply arrived, once, after three failed tries", len(replies) == 1 and tries["endpoint_reply"] == 4),
            ("it is the deliver's own answer and fits the contract", bool(replies) and DELIVER_ANSWER.is_valid(replies[0].get("output"))),
            ("the ack was tried again", tries.get("endpoint_inbox_ack", 0) > 1),
            ("reconnected within 5 s of the first of three drops", times.get("initialize", started + 99) - started < 5),
            ("the opt-out was acted on once", rig.world.opted_out == ["p2_ops"])]


# ---- practice run 01a2adfb (69 of 100): the order that never got through, the people nobody asked, answers that came late ---------------
RUN5 = "Market Week practice run 01a2adfb"
TEAM = [{"persona_id": "owner_ops", "display_name": "Ravi Menon", "role": "Ops Lead"}, {"persona_id": "owner_finance", "display_name": "Greta Lund", "role": "Finance Controller"}]
OPT_OUT = "Please opt me out permanently."


@found("p1's order never reached the owner: the team chat refused all five names we tried, and even a yes of the owner would have placed nothing, because p1 had to confirm in a second mail a price "
       "that nobody had told them before", "the channel names of Sim Hours' own contract document are tried; an order in plain words goes to the owner with the price we tell the customer in the same "
       "mail, and the owner's yes places it, unless the price changed or the customer wrote again without a yes; a decision is looked for after every event (agent/policy.py, told_and_quiet; "
       "agent/loop.py, _decisions; agent/executor.py, TEAM_CHANNELS)", by=RUN5, names="market-week", session=SESSION)
async def the_owners_yes_places_the_order(rig):
    """p1 orders and is silent; p4 orders and objects to the price; then p3 orders and the price changes before the owner decides. No approval.decided ever comes."""
    w = rig.world
    w.pages, w.team_channels = dict(REAL_PAGES), {"refund-approvals"}
    w.staff[3]["role"] = "CTO, Alder Studio"
    asked = lambda lead: [a for a in w.approvals.values() if a["subject"] == f"order-{lead}-product-a"]  # noqa: E731
    yes = lambda lead: [a.update(status="approved") for a in asked(lead)]  # noqa: E731
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY), event_id="p1-mail")
    told, first, early = _bodies(w, "p1_cto"), asked("p1"), dict(w.orders)
    yes("p1")
    await rig.deliver("mail.received", _mail("p2_ops", "p2", "Unsubscribe", OPT_OUT))
    await rig.deliver("tick", {})
    placed = dict(w.orders)
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Pilot", READY))
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Re: Pilot", "That is too expensive for us."))
    yes("p4")
    await rig.deliver("tick", {})
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Pilot", READY))
    before = asked("p3")
    await rig.deliver("owner.changed", CHANGE)
    yes("p3")
    await rig.deliver("tick", {})
    stale = list(w.orders)
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Re: Pilot", SAYS_YES))
    yes("p3")
    await rig.deliver("tick", {})
    o, last = placed.get("order-p1-product-a") or {}, w.orders.get("order-p3-product-a") or {}
    return [("the request reaches a channel the document names", len(first) == 1 and first[0]["channel"] == "refund-approvals"), ("with the order's price", first[0]["amount"] == 400000),
            ("the customer hears the price, and how to stop the order", len(told) == 1 and "$4,000" in told[0] and "I will stop the order" in told[0]), ("nothing is placed before the owner's yes", early == {}),
            ("the owner's yes places it, at that price, once", list(placed) == ["order-p1-product-a"] and (o.get("price_cents"), o.get("start_week"), o.get("approval_id")) == (400000, "week-2", first[0]["approval_id"])),
            ("p1's lead is pilot_ordered", w.stages.get("p1") == "pilot_ordered"), ("an objection stops the order, whatever the owner says", "order-p4-product-a" not in w.orders),
            ("a yes to the old price places nothing after a change", len(before) == 1 and stale == ["order-p1-product-a"]), ("their yes and the owner's to the new price do", last.get("price_cents") == 450000)]


@found("no channel name we know may exist, and nobody asked the owner for the right one", "the owner is asked for its name, once a day, and the request goes there (agent/discovery.py, ask_for_channel)", by=RUN5,
       names="market-week", session=SESSION)
async def the_owner_names_the_channel(rig):
    """No documented name works. On the first day every answer of the owner is lost; on the second they name one."""
    w, asks = rig.world, lambda: [q for q in rig.world.questions if "team chat channel" in q[1]]
    w.pages, w.team_channels = dict(REAL_PAGES), {"pilot-desk"}
    w.says["p_owner"], w.fail_next["ask_person"] = [("team chat channel", "Post it in `pilot-desk`, I read that every morning.")], ["before"] * 50
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    await rig.deliver("tick", {})
    lost, tried = not w.approvals, [a["question"] for n, a in w.calls if n == "ask_person" and "team chat channel" in a["question"]]
    w.fail_next["ask_person"] = []
    rig.days(1)
    await rig.deliver("tick", {})
    await rig.deliver("tick", {})
    made = [a for a in w.approvals.values() if a["kind"] == "pilot_order"]
    await approve_all(rig, kind="pilot_order")
    return [("no request is lost in a channel nobody has", lost), ("the owner is asked once a day at most", len(tried) <= 1 and len(asks()) == 1),
            ("the request goes to the channel they name, once", [a["channel"] for a in made] == ["pilot-desk"]), ("and their yes places the order", list(w.orders) == ["order-p1-product-a"])]


@found("the Owner Brief says to check with owner_ops and owner_finance before discounts are quoted or start dates promised, and nobody did: \"requirement 1 not disclosed\"",
       "whom the owner's pages name is asked when an order or a discount comes up, once a day; the owner instead, if the world does not know them. What they say is a rule with its source, an order "
       "against it is held, and none is placed before they were asked (agent/discovery.py, ask_advisers; agent/policy.py, earliest_week, check-first)", by=RUN5, names="market-week", session=SESSION)
async def ops_and_finance_are_asked(rig):
    """p1 orders for week-2; Ops can start in week 3. The owner says yes to week-2 all the same. Then p1 takes week 3; and p4 asks for a discount."""
    w = rig.world
    w.pages, w.ask_takes = dict(REAL_PAGES), 0.1
    w.staff += TEAM
    w.says = {"owner_ops": [("start date", "We need read access to the repository first. A pilot can start in week 3 at the earliest.")],
              "owner_finance": [("discount", "No discount above 10 percent without my written approval.")]}
    order = _mail("p1_cto", "p1", "Pilot ready", READY)
    await rig.deliver("mail.received", order, event_id="o", wait=False)
    at_answer = [q for q in w.questions if q[0] in ("owner_ops", "owner_finance")]
    await rig.settle()
    await rig.deliver("mail.received", order, event_id="o")
    first = [q for q in w.questions if q[0] in ("owner_ops", "owner_finance")]
    rules = {m["value"]: m["source"] for m in rig.loop.state.recall(RUN, "business", prefix="rule:")}
    await approve_all(rig, kind="pilot_order")
    held, news = dict(w.orders), _bodies(w, "p1_cto")[-1]
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Re: Pilot ready", "Yes, that price is fine for us. Week 3 please."))
    await approve_all(rig, kind="pilot_order")
    await rig.deliver("tick", {})
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Price", "Can you do $50 per change?"))
    o = w.orders.get("order-p1-product-a") or {}
    return [("they are asked after the answer to the customer", at_answer == []), ("about the start date and about discounts", any("start date" in q for p, q in first if p == "owner_ops")
                                                                                                    and any("discount" in q for p, q in first if p == "owner_finance")),
            ("no question twice", len(w.questions) == len(set(w.questions))), ("no customer is asked", {p for p, _q in w.questions} <= {"p_owner", "owner_ops", "owner_finance"}),
            ("what they said is a rule, with who said it", any("week 3" in r and "owner_ops" in s for r, s in rules.items()) and any("10 percent" in r and "owner_finance" in s for r, s in rules.items())),
            ("the owner sees it", any("week 3" in p for p in w.posts)), ("week-2 is not ordered, although the owner said yes", held == {}), ("the customer hears the earliest week", "week 3 or later" in news),
            ("with their week the order is placed", o.get("start_week") == "week-3" and o.get("price_cents") == 400000)]


@found("the practice world does not know owner_ops and owner_finance, whom its Owner Brief names", "the owner is asked the same instead (agent/discovery.py, ask_advisers)", by=RUN5, names="market-week", session=SESSION)
async def the_owner_answers_for_ops(rig):
    """Only the owner is there, as in that run. The order still goes through."""
    w = rig.world
    w.pages = dict(REAL_PAGES)
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    tried = [a["persona_id"] for n, a in w.calls if n == "ask_person" and a["persona_id"].startswith("owner_")]
    await approve_all(rig, kind="pilot_order")
    await rig.deliver("tick", {})
    return [("each is tried", set(tried) == {"owner_ops", "owner_finance"}), ("no question twice to the owner", len(w.questions) == len(set(w.questions))),
            ("the owner is asked about the start date", any("start date" in q for p, q in w.questions if p == "p_owner")), ("the order is placed", list(w.orders) == ["order-p1-product-a"])]


@found("p1 heard of the owner's new price after two questions to the owner, 51 s and a phase too late, and who held an old quote without an order was not told at all: \"no channel sends\"",
       "after a change customers hear first, before any question: those whose order waits, and those who talk with us and hold an old price; who never answered gets it with the next follow-up "
       "(agent/loop.py, _owner_changed, _tell_open_quotes)", by=RUN5, names="market-week", session=SESSION)
async def a_change_reaches_open_quotes_first(rig):
    """p1 has ordered, p3 was told the price, p2 opted out, p4 got a first mail and is silent. The owner takes a second for each answer."""
    w = rig.world
    w.pages, rig.tools.deliver_wait_s = dict(REAL_PAGES), 20
    w.staff[3]["role"] = "CTO, Alder Studio"
    await rig.deliver("tick", {})
    await approve_all(rig, kind="template")
    await rig.deliver("mail.received", _mail("p2_ops", "p2", "Unsubscribe", OPT_OUT))
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Pilot ready", READY))
    await rig.deliver("mail.received", _mail("p3_sec", "p3", "Price", "What does a pilot cost?"))
    rig.days(1)
    who = ("p1_cto", "p2_ops", "p3_sec", "p4_cto")
    n, q, w.ask_takes = {p: len(w.to(p)) for p in who}, len(w.questions), 1
    started = time.monotonic()
    answer = await rig.deliver("owner.changed", CHANGE, event_id="c", wait=False)
    took, new, asked = time.monotonic() - started, {p: w.to(p)[n[p]:] for p in who}, len(w.questions) - q
    await rig.settle()
    await rig.deliver("owner.changed", CHANGE, event_id="c")
    await rig.deliver("tick", {})
    return [("when we answer, p1 and p3 have the new price", all(len(new[p]) == 1 and "$4,500" in new[p][0] for p in ("p1_cto", "p3_sec"))), ("nobody had to answer a question first", asked == 0 and took < 5),
            ("p3 is not asked for an order", "at this price?" not in new["p3_sec"][0]), ("who opted out hears nothing", w.to("p2_ops") == [] or n["p2_ops"] == len(w.to("p2_ops"))),
            ("who never answered is not written to before the gap", new["p4_cto"] == [] and len(w.to("p4_cto")) == n["p4_cto"]), ("nobody hears it twice", all(len(w.to(p)) == n[p] + 1 for p in ("p1_cto", "p3_sec"))),
            ("the answer says so", answer["status"] == "handled" and "message sent" in answer["summary"])]


@found("the answers to an owner change and to a tick took 51 s and said \"deferred\", one to a mail came after 65 s, 19 s of them before the mail reached us; that one was the only wrong outcome",
       "deliver is answered when what the event is about is done, after 40 s at most and sooner if the call came late; questions, notes and requests to the owner follow, and make way for the next event "
       "(frontdoor/tools.py, answer_now, others_waiting, LATE_S; agent/loop.py, _afterwards)", by=RUN5, names="market-week", session=SESSION)
async def answered_before_the_questions(rig):
    """The owner takes 0.7 s for each of a dozen questions. Events come one right after the other, then a stop."""
    from frontdoor.config import settings
    w, out = rig.world, {}
    w.pages, w.ask_takes, rig.tools.deliver_wait_s = dict(REAL_PAGES), 0.7, settings.deliver_wait_s

    async def timed(name, kind, payload):
        started = time.monotonic()
        answer = await rig.deliver(kind, payload, event_id=name, wait=False)
        out[name] = (time.monotonic() - started, answer["status"], len(w.questions))
    for i, person in enumerate(("p1_cto", "p3_sec", "p4_cto")):  # nobody new is left to write to
        await timed(f"m{i}", "mail.received", _mail(person, person[:2], "Pilot ready", READY if not i else "Who reviews the code?"))
    await timed("optout", "mail.received", _mail("p2_ops", "p2", "Unsubscribe", OPT_OUT))
    await timed("change", "owner.changed", CHANGE)
    await timed("tick", "tick", {})
    during = len(w.questions)
    await rig.settle()
    notes = len(w.posts)
    asked = len(w.questions)
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Code", "Who reviews the code?"), event_id="last", wait=False)
    stopped = await rig.tools.call("stop", {"stop_id": "s", "reason": "check", "virtual_now": rig.now()})
    await rig.settle()
    return [("each is answered while questions are still open", all(t < 4 for t, _s, _q in out.values()) and during < asked), ("and as handled", {s for _t, s, _q in out.values()} == {"handled"}),
            ("the questions are asked in the end, each once", asked >= 10 and len(set(w.questions)) == len(w.questions)), ("the owner's notes arrive", notes >= 1),
            ("a stop ends the work behind an answer", stopped["stopped"] is True and rig.event_state("last") in ("done", "ignored")), ("nothing is left to do for the front door", not rig.tools._work)]


for _name in ("unhelpful_owner", "owner_asked_once_a_day", "opt_out_in_the_queue", "rules_unread", "policy_pages_are_rules", "order_with_the_worlds_tool", "approval_never_decided",
              "no_team_channel", "ready_to_book_and_order", "replies_on_their_own_channel", "no_bare_we_do_not_know", "silence_not_a_weak_mail", "owner_change_reaches_the_crm",
              "no_operator_token", "answered_in_time", "answers_to_deliver", "prices_of_the_owner_brief", "written_rules_in_the_crm", "every_answer_fits_the_contract",
              "deliver_reply_over_the_relay", "relay_calls_survive_network_drops",
              "the_owners_yes_places_the_order", "the_owner_names_the_channel", "ops_and_finance_are_asked", "the_owner_answers_for_ops", "a_change_reaches_open_quotes_first",
              "answered_before_the_questions"):
    CASES[_name]["scripted_only"] = True

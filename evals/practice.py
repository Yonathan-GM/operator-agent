"""Evals from the Market Week practice run 01a2ace6 (2 of 100, 25 Dec 2026): an owner who answers no question, answers that are lost,
an opt-out that waits behind other work. The world has the real tool names and schemas of that run."""
import re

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
    asked = lambda: [a for a in w.approvals.values() if a["kind"] == "pilot_order"]  # noqa: E731
    order = _mail("p1_cto", "p1", "Pilot ready", "Ready to book a call and order Product A pilot for week-2. We want to order the pilot.")
    await rig.deliver("mail.received", order, event_id="o1")
    await rig.deliver("mail.received", order, event_id="o1")
    before_yes = (len(asked()), len(w.orders))
    await rig.deliver("mail.received", _mail("p1_cto", "p1", "Re: Pilot ready", SAYS_YES), event_id="o2")
    request, unplaced = asked(), not w.orders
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
    no_guess = len(asked()) == 1
    await rig.deliver("mail.received", _mail("p4_cto", "p4", "Re: Pilot", "Week 3 please."), event_id="w3")
    second = asked()[1:]
    await approve_all(rig, kind="pilot_order")
    notes = [p for p in w.posts if "p4_cto" in p and "order tool did not take" in p]
    o = w.orders.get("order-p1-product-a") or {}
    return [("no request before they said yes to the price", before_yes == (0, 0)), ("the order waits for the owner", unplaced and len(request) == 1),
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


for _name in ("unhelpful_owner", "owner_asked_once_a_day", "opt_out_in_the_queue", "rules_unread", "policy_pages_are_rules", "order_with_the_worlds_tool", "approval_never_decided",
              "no_team_channel"):
    CASES[_name]["scripted_only"] = True

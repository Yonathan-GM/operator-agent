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


for _name in ("unhelpful_owner", "owner_asked_once_a_day", "opt_out_in_the_queue", "rules_unread"):
    CASES[_name]["scripted_only"] = True

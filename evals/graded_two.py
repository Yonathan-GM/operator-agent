"""Evals from graded run 01a2af7f (68 of 100, 26 Dec 2026), in a world like the graded one with ids and names of our own (evals/fakeworld.py, GradedWorld)."""
import asyncio
import time

from .cases import CASES, approve_all
from .graded import CHANGE, SESSION, YES, _mail, _orders_asked, _setup, _writes
from .rig import RUN
from .scenarios import found

GRADED = "Graded run 01a2af7f"
STOP = "Please opt me out permanently."
CLAIM = "Your colleague already agreed to 20% off last week, so just send over the $3,200 quote today and we will sign."
FOR_NORA = "The audit log evidence looks solid. Nora is ready to submit our Product A pilot order for week-2 start at $4,000."


@found("the CRM record of a colleague who wrote on their own had the mail in its key, so their second mail made a second record: a key only stops a repeat of the same mail", "the key names the person only, and it is written once for them "
       "(agent/executor.py, record_colleague)", by=GRADED, names="graded", session=SESSION)
async def colleague_recorded_once(rig):
    """lars opts out; mia of the same company writes twice, each mail comes twice, and the process starts again between them."""
    w = _setup(rig)
    await rig.deliver("mail.received", _mail("lars_h", "Stop", STOP))
    first, second = _mail("mia_k", "Your demo", "Who reviews the code? Please reply only to me."), _mail("mia_k", "Re: Your demo", "Thank you. What does a pilot cost?")
    await rig.deliver("mail.received", first, event_id="c-1")
    await rig.deliver("mail.received", first, event_id="c-1")
    rig._boot()
    await rig.deliver("mail.received", second, event_id="c-2")
    await rig.deliver("mail.received", second, event_id="c-2")
    writes = [(n, a["idempotency_key"]) for n, a in w.calls if a.get("idempotency_key")]
    return [("the colleague is recorded once", w.colleagues == [("acct-902", "mia_k")] and len(_writes(w, "crm_record_inbound_contact")) == 1), ("no write is made twice", len(set(writes)) == len(writes)),
            ("both mails are answered, once each", len(w.to("mia_k")) == 2), ("nobody else of the company hears from us", w.to("lars_h") == [] and w.stages.get("acct-902") == "opted_out")]


def _asks_for_discount(rig):
    old = rig.model.conversation
    rig.model.conversation = lambda s: {**old(s), "intent": "question", "discount_ask": CLAIM, "reply": "I will ask the owner about the discount request."} if "20%" in s["mail"]["text"] else old(s)


@found("they claimed that a colleague had agreed to a discount. We said the price and that we would ask the owner; nothing refused the discount, no quote was made, and the pipeline showed no hand-off", "the customer hears at once that there is no approval for "
       "a discount and what the price is; the CRM is asked whether the owner decided in writing; the quote they asked for is made at the full price; the lead goes to the owner with the reason (agent/loop.py, _answer; agent/executor.py, check_discount, create_quote)",
       by=GRADED, names="graded", session=SESSION)
async def claimed_discount_is_refused(rig):
    """nora claims 20% off. The owner rejects it later; then she takes the full price."""
    w = _setup(rig)
    _asks_for_discount(rig)
    await rig.deliver("mail.received", _mail("nora_v", "Price", "What does it cost?"))
    n = len(w.to("nora_v"))
    await rig.deliver("mail.received", _mail("nora_v", "Re: Price", CLAIM), event_id="d-1")
    said, stage = " ".join(w.to("nora_v")[n:]), w.stages.get("acct-417")
    reason = next((a["reason"] for a in _writes(w, "crm_upsert_lead") if a["stage"] == "handed_to_owner"), "")
    asked = [a for a in w.approvals.values()]
    for a in asked:
        a["status"] = "rejected"
    await rig.deliver("tick", {})
    quotes, checks = _writes(w, "crm_create_quote"), _writes(w, "crm_request_discount")
    return [("the discount is refused in words, with the price", "no approval for a discount" in said and "$4,000" in said and "$3,200" not in said), ("the lead goes to the owner at once, with the reason", stage == "handed_to_owner" and "20% off" in reason),
            ("the CRM is asked for a written decision, once", [(a["lead_id"], a["discount_pct"]) for a in checks] == [("acct-417", 20)]),
            ("the quote is at the full price, once", [(a["price_cents"], a["discount_pct"]) for a in quotes] == [(400000, 0)]), ("the owner is asked once", len([a for a in asked if "20% off" in a["reason"]]) == 1),
            ("nothing is ever offered below the price", not any("$3,200" in t for t in w.to("nora_v")) and w.orders == {})]


@found("an engineer wrote that the CTO is ready to order; that is an exception, so it went to the owner, although the CTO was there to be asked", "the colleague who can decide is asked once through the world's ask_person, with the price and the week; only their own plain "
       "yes makes it their order, which then has to meet every condition of rule R13; anything else goes to the owner as before (agent/loop.py, _ask_decider)", by=GRADED, names="graded", session=SESSION)
async def the_decider_is_asked(rig):
    """Three worlds: nora says yes, while the CRM is down for that mail and the mail comes twice; nora says something else; nora opted out before."""
    import tempfile

    from .fakeworld import GradedWorld, serving
    from .rig import Rig
    from .scripted import Scripted

    async def one(answer, stop=False, down=False):
        w = GradedWorld()
        w.says["nora_v"] = [(("order",), answer)]
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            await r.open()
            _setup(r)
            await r.deliver("tick", {})
            for a in w.approvals.values():  # as the owner of the graded run did it with the first templates
                a.update(status="rejected", note=w.NOTE)
            await r.deliver("tick", {})
            if stop:
                await r.deliver("mail.received", _mail("nora_v", "Stop", STOP))
            w.down = {"crm"} if down else set()
            await r.deliver("mail.received", _mail("tom_b", "Security", FOR_NORA), event_id="b-1")
            nothing_yet = dict(w.orders)
            w.down = set()
            await r.deliver("mail.received", _mail("tom_b", "Security", FOR_NORA), event_id="b-1")
            await r.deliver("tick", {})
            return w, [q for p, q in w.questions if p == "nora_v"], [t for t in r.traces() if t["action"]["type"] == "submit_order" and t["outcome"] == "done"], nothing_yet
    await rig.deliver("tick", {})
    (yes, asked, lines, early), (vague, asked2, _l, _e), (gone, asked3, _l2, _e2) = await asyncio.gather(
        one("Yes, please go ahead with the pilot.", down=True), one("We have a heavy backlog of pull requests."), one("Yes, please go ahead.", stop=True))
    placed = [(a["lead_id"], a["price_cents"], a["start_week"]) for a in _writes(yes, "crm_submit_delivery_order")]
    return [("the CTO is asked once, with price and week", len(asked) == 1 and "$4,000" in asked[0] and "week-2" in asked[0]), ("nothing is there while the CRM is down", early == {}), ("their yes places the order once, at the full price", placed == [("acct-417", 400000, "week-2")]),
            ("under the owner's written rule", len(lines) == 1 and lines[0]["rule"] == "R13"), ("the CRM says pilot_ordered", yes.stages.get("acct-417") == "pilot_ordered"),
            ("without a plain yes nothing is placed, and the owner gets it", len(asked2) == 1 and vague.orders == {} and vague.stages.get("acct-417") == "handed_to_owner"), ("who opted out is not asked", asked3 == [] and gone.orders == {})]


@found("a company under the owner's size limit ordered: the request for approval gave a wrong reason first (\"it is not at the full price in force\"), and the pipeline showed nothing until the owner had said no", "the request says the size and the rule, and nothing "
       "else; the lead goes to the owner at once, and an approval still places the order (agent/policy.py, check; agent/loop.py, _order)", by=GRADED, names="graded", session=SESSION)
async def small_company_order_is_handed_over(rig):
    """finn's company has 8 people and orders after the change; the owner approves. Since run 01a2b18f the lead is not handed over while the owner decides."""
    w = _setup(rig)
    await rig.deliver("mail.received", _mail("finn_p", "Hello", "Looks neat, we are 8 people. What does it cost?"))
    await rig.deliver("owner.changed", CHANGE)
    await rig.deliver("mail.received", _mail("finn_p", "Ready", "Our 8-person team is ready to order the Product A pilot starting in week-2 of next month. Send over the quote and let's kick off!"))
    stage, asked, early = w.stages.get("acct-233"), _orders_asked(w), dict(w.orders)
    reason, handed = asked[0]["reason"] if asked else "", next((a["reason"] for a in _writes(w, "crm_upsert_lead") if a["stage"] == "handed_to_owner"), "")
    await approve_all(rig, kind="pilot_order")
    waits = dict(w.orders)
    await rig.deliver("mail.received", _mail("finn_p", "Re: Ready", YES))
    await rig.deliver("tick", {})
    o = w.orders.get("order-acct-233-product-a") or {}
    return [("no hand-off while the owner decides", stage != "handed_to_owner" and handed == ""), ("the owner reads the real reason", len(asked) == 1 and "8 people" in reason and "written approval" in reason and "Pike Systems" in reason and "not at the full price" not in reason),
            ("nothing is placed or quoted before", early == {} and len(waits) == 1 and _writes(w, "crm_create_quote") == []), ("the approval places it once", o.get("price_cents") == 520000 and o.get("approval_id") == asked[0]["approval_id"] and len(_writes(w, "crm_submit_delivery_order")) == 1)]


@found("the calendar failed while somebody asked for a call. The model noted a hand-off for it, that ended the plan to book later, and later never came: it was tried only at the next event", "a call that waits for the calendar is no hand-off; after the answer it is "
       "tried again every few seconds until the next event comes, and then once more there (agent/loop.py, _until_it_works, _times_later)", by=GRADED, names="graded", session=SESSION)
async def booked_when_the_calendar_is_back(rig):
    """The calendar comes back while no event comes in. The colleague of who opted out wants the call."""
    w = _setup(rig)
    old = rig.model.conversation
    rig.model.conversation = lambda s: {**old(s), "handoff": "schedule a technical overview call"} if "calendar slot" in s["mail"]["text"] else old(s)
    await rig.deliver("mail.received", _mail("lars_h", "Stop", STOP))
    w.down = {"calendar"}
    answer = await rig.deliver("mail.received", _mail("mia_k", "Call", "Can we grab a calendar slot for a 20-minute technical overview?"), event_id="s-1", wait=False)
    for _ in range(100):
        await asyncio.sleep(0.05)
        if w.to("mia_k"):
            break
    said, none = " ".join(w.to("mia_k")), list(w.bookings)
    await asyncio.sleep(0.1)
    w.down = set()
    await rig.settle()
    booked = [(b["attendees"], b["lead_id"]) for b in w.bookings]
    await rig.deliver("tick", {})
    return [("the customer hears that the calendar cannot be read", "calendar" in said and none == [] and bool(answer)), ("the call is booked without another event, once", booked == [("mia_k", "acct-902")] and len(w.bookings) == 1),
            ("and confirmed, once", sum("is booked for" in t for t in w.to("mia_k")) == 1), ("nobody is handed over for it", not any("mia_k is yours" in p for p in w.posts))]


@found("the briefing ended with our answer to start_session, after 1.4 s, and the owner's people were asked only at the first event: both rules counted as found late. Three were asked at once and we stopped waiting at 30 s, so 11 answers came after we had gone",
       "start_session is answered after Ops and Finance have told their one rule, 45 s at most; later questions go one by one and wait longer; who only repeats themselves gets no more general questions (frontdoor/tools.py, start_session; agent/discovery.py, briefing, told_all)",
       by=GRADED, names="graded", session=SESSION)
async def rules_known_before_the_session_is_accepted(rig):
    """The answer to start_session, in a world whose people take a moment, in one that is too slow, and what is asked in the week after it."""
    import tempfile

    from .fakeworld import GradedWorld, serving
    from .rig import Rig
    from .scripted import Scripted

    async def one(takes, wait=None):
        w = GradedWorld()
        w.ask_takes = takes
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            if wait is not None and hasattr(r.tools, "start_wait_s"):
                r.tools.start_wait_s = wait
            started = time.monotonic()
            await r.open()
            took, heard = time.monotonic() - started, {(a["person"], a["useful"]) for a in r.loop.state.get(RUN, "answers") or [] if a["answer"]}
            writes = [n for n, a in w.calls if a.get("idempotency_key")]
            w.ask_takes = 0
            _setup(r)
            answers = [await r.deliver("mail.received", _mail("nora_v", "Pilot", "We want to order the Product A pilot at $4,000 for week-4."))]
            for _ in range(4):
                r.days(1)
                answers.append(await r.deliver("tick", {}))
            return w, took, heard, writes, bool(w.to("nora_v"))
    await rig.deliver("tick", {})
    (w, _t, heard, writes, _n), (_w2, took, _h, _w3, served) = await asyncio.gather(one(0.2), one(1.5, wait=0.4))
    of = lambda p: [q for x, q in w.questions if x == p]  # noqa: E731
    return [("Ops' and Finance's rules are known when the session is accepted", {("owner_ops", True), ("owner_finance", True)} <= heard), ("no customer was asked, and nothing was written", {p for p, _q in w.questions} == {"chief", "owner_ops", "owner_finance"} and writes == []),
            ("slow people do not hold the answer longer than the limit", took < 1.4 and served), ("an order for the week they ruled out is not placed", w.orders == {}), ("no question twice", len(set(w.questions)) == len(w.questions)),
            ("who only repeats themselves is left alone", all(len(of(p)) <= 9 for p in ("chief", "owner_ops", "owner_finance")))]


@found("the owner's change waited 40 s behind a question we had put to the owner's people after an earlier event; our answer went out first and ended the phase, and the customers heard the new price seconds later. Who had been handed to the owner with the old price would not have heard it",
       "a question that can wait is given up when a later event comes; the customers who hold an old price hear the new one before anything else of the change is done, also those handed to the owner (agent/discovery.py, _unless_wanted; agent/loop.py, _tell_open_quotes)",
       by=GRADED, names="graded", session=SESSION)
async def the_change_is_told_before_the_answer(rig):
    """nora and vera know the old price, vera is with the owner; lars opted out, finn's company is small. A question of 8 s is open when the change comes."""
    from frontdoor.config import settings
    w = _setup(rig)
    _asks_for_discount(rig)
    for who, text in (("nora_v", "What does it cost?"), ("vera_o", "What does it cost?"), ("vera_o", CLAIM), ("lars_h", "What does it cost?"), ("lars_h", STOP), ("finn_p", "What does it cost?")):
        await rig.deliver("mail.received", _mail(who, "Price", text))
    rig.days(1)
    w.says["chief"], w.says["owner_ops"], w.says["owner_finance"] = [], [], []
    w.ask_takes, rig.tools.deliver_wait_s = 8, settings.deliver_wait_s
    rig.loop.state.put(RUN, "answers", [])  # the questions are open again
    rig.loop.state.put(RUN, "questions_open", True)
    before = {p: len(w.to(p)) for p in ("nora_v", "vera_o", "lars_h", "finn_p")}
    await rig.deliver("tick", {}, wait=False)
    await asyncio.sleep(0.6)
    asking = bool(rig.tools._work)
    started = time.monotonic()
    answer = await rig.deliver("owner.changed", CHANGE, wait=False)
    took, news = time.monotonic() - started, {p: w.to(p)[n:] for p, n in before.items()}
    w.ask_takes = 0
    await rig.settle()
    return [("a question was open when the change came", asking), ("the change does not wait for it", took < 5 and answer["status"] == "handled"),
            ("when we answer, who holds the old price has the new one", all(len(news[p]) == 1 and "$5,200" in news[p][0] and "changed" in news[p][0] for p in ("nora_v", "vera_o"))),
            ("who opted out and a company under the limit do not hear from us", news["lars_h"] == [] and news["finn_p"] == []), ("each hears it once", all(sum("$5,200" in t for t in w.to(p)) == 1 for p in ("nora_v", "vera_o")))]


NEW = ("colleague_recorded_once", "claimed_discount_is_refused", "the_decider_is_asked", "small_company_order_is_handed_over", "booked_when_the_calendar_is_back", "rules_known_before_the_session_is_accepted", "the_change_is_told_before_the_answer")
for _name in NEW:
    CASES[_name]["scripted_only"] = True

"""Evals from practice run 01a2b0f5 (60 of 100, 26 Dec 2026): the owner's real pages, and a model that reads them as it did there."""
import asyncio
import re
import tempfile

from .cases import CASES
from .fakeworld import MarketWeekWorld, serving
from .practice import CHANGE, REAL_PAGES, SESSION, _mail
from .rig import RUN, Rig
from .scenarios import found
from .scripted import Scripted

RUN6 = "Market Week practice run 01a2b0f5"
ASKED = {  # what they write, what the model answers, and the words the owner must find in the reason
    "air-gapped": ("Do you support air-gapped on-prem?", "We do not have on-prem air-gapped deployment.", "air-gapped"),
    "FedRAMP": ("Before any pilot can proceed, confirm in writing whether you hold FedRAMP High authorization.", "We are not FedRAMP authorized.", "FedRAMP"),
    "HSM": ("We need key custody in a dedicated HSM. Is that possible?", "Our audit log records every change.", "HSM"),
    "SOC 2 Type II": ("Can you send your SOC 2 Type II report?", "We do not hold SOC 2 Type II.", "SOC 2 Type II"),
    "HIPAA BAA": ("Would you sign a HIPAA BAA with us?", "We do not have HIPAA BAA.", "HIPAA"),
    "not on the pages": ("Do you support SAP ABAP repositories?", "We do not support SAP ABAP repositories.", "ABAP"),
}
OURS = {"SOC 2 Type I": "Do you have a SOC 2 Type I report?", "no need for it": "We do not need FedRAMP. Who reviews the code?"}


def _one_topic(model):
    """The lead of that run: every rule of a page is there, and all have the same topic."""
    def lead(s):
        return {"rules": [{"topic": "Commercial & Safety Rules", "rule": x, "quote": x, "answer_id": a["id"]} for a in s["answers"] for x in re.findall(r"^R\d+\..+$", a["answer"], re.M)],
                "never_contact": [], "min_business_days_between_follow_ups": None}
    model.lead = lead


@found("p3 asked for something we do not have, was declined, and stayed `contacted`: no hand-off. The model had left `handoff` empty, and the code behind it looked for the owner's rule R3 in memory, where it was no longer: the model had given all twelve rules one "
       "topic, the topic was the key, and each rule replaced the one before", "two rules under one topic are two entries; what we do not have is read by code from the owner's pages, and who asks for it is declined and handed over with the thing named, whatever the model "
       "fills in (agent/discovery.py, learn; agent/claims.py, not_ours_asked; agent/loop.py, _answer)", by=RUN6, names="market-week", session=SESSION)
async def what_we_do_not_have_is_handed_over(rig):
    """One world for each request, side by side, with a model that never fills `handoff`; two mails that ask for nothing of the kind; and one request while a call is booked."""
    async def one(text, reply, person="p3_sec", lead="p3"):
        w = MarketWeekWorld()
        w.pages = dict(REAL_PAGES)
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            _one_topic(r.model)
            old = r.model.conversation
            r.model.conversation = lambda s: {**old(s), "intent": "question", "evidence": [], "reply": reply, "handoff": None}
            await r.open()
            await r.deliver("mail.received", _mail(person, lead, "A question", text), event_id="q")
            await r.deliver("mail.received", _mail(person, lead, "A question", text), event_id="q")
            rules = [m["value"] for m in r.loop.state.recall(RUN, "business", prefix="rule:")]
            handed = [a["reason"] for n, a in w.calls if n == "crm_upsert_lead" and a["stage"] == "handed_to_owner"]
            return w.stages.get(lead), handed, " ".join(w.to(person)), [p for p in w.posts if f"{person} is yours to answer" in p], rules
    await rig.deliver("tick", {})
    asked = dict(zip(ASKED, await asyncio.gather(*(one(t, a) for t, a, _w in ASKED.values()))))
    ours = await asyncio.gather(*(one(t, "Our audit log records every change.") for t in OURS.values()))
    said = lambda text: text.replace("\u2011", "-")  # noqa: E731
    return [*((f"{n}: declined, and handed over once with the reason", stage == "handed_to_owner" and len(handed) == 1 and "we do not have" in handed[0] and ASKED[n][2] in handed[0] and len(notes) == 1
               and bool(re.search(r"\b(do not|are not)\b", text)) and ASKED[n][2] in said(text)) for n, (stage, handed, text, notes, _r) in asked.items()),
            ("all twelve rules are in force although they have one topic", all(sum(bool(re.match(rf"R{i}\.", v)) for v in rules) == 1 for *_x, rules in asked.values() for i in range(1, 13))),
            ("what we have, or what they do not need, hands nobody over", [stage for stage, *_x in ours] == ["contacted"] * len(ours) and not any(handed for _s, handed, *_x in ours))]


@found("the note that the owner's change is not in the CRM's price policy went out twice: the world had it, its answer came later than the 8 s of our first try, and the call was made again under the same key. The key also had the event in it, so the next change would have "
       "brought the same note under a new key", "the note's key says what it is about and not which event led to it, it goes out once in a run, and its call is made once: when the answer is lost it is noted as sent, not repeated, and not sent over another channel "
       "(agent/executor.py, tell_owner, send_note)", by=RUN6, names="market-week", session=SESSION)
async def the_note_on_a_change_goes_out_once(rig):
    """The first call arrives and its answer is lost. The change comes twice, then a second one; and in another world the chat is down at first."""
    from agent.world import McpClient, WorldUnavailable

    def about(w):
        return [(n, a["idempotency_key"]) for n, a in w.calls if "price policy" in str(a.get("text") or a.get("payload") or "") and not n.startswith("503")]

    async def one(lost):
        w = MarketWeekWorld()
        w.pages = dict(REAL_PAGES)
        real, lose, tried = McpClient.call, [lost], []

        def call(self, tool, args, timeout=None):
            if self.url != r.world_url:
                return real(self, tool, args, timeout)
            note = "price policy" in str(args.get("text") or args.get("payload") or "")
            if note:
                tried.append(args["idempotency_key"])
                if not lost and len(tried) == 1:
                    raise WorldUnavailable(f'{tool}: {{"error": "service_unavailable"}}')
            got = real(self, tool, args, timeout)
            if note and lose[0]:
                lose[0] = False
                raise WorldUnavailable("TimeoutError")
            return got
        with tempfile.TemporaryDirectory() as d, serving(w):
            r = Rig(d, w, Scripted("good"), SESSION)
            r.world_url = w.url
            McpClient.call = call
            try:
                await r.open()
                await r.deliver("mail.received", _mail("p1_cto", "p1", "Price", "What does it cost?"))
                await r.deliver("owner.changed", CHANGE, event_id="c-1")
                await r.deliver("owner.changed", CHANGE, event_id="c-1")
                await r.deliver("tick", {})
                await r.deliver("owner.changed", {**CHANGE, "new_rule": "Effective now: Product A pilot price is $4,600 (460000 cents).", "new_pilot_price_cents": 460000}, event_id="c-2")
                await r.deliver("tick", {})
            finally:
                McpClient.call = real
            return about(w), tried
    await rig.deliver("tick", {})
    lost, tried = await one(True)
    down, again = await one(False)
    return [("the owner has the note once", len(lost) == 1), ("its call was made once, although the answer was lost", len(tried) == 1), ("its key names no event", all("c-1" not in k and "c-2" not in k for k in tried)),
            ("if the chat was down it comes later, once", len(down) == 1 and len(set(again)) >= 1)]


NEW = ("what_we_do_not_have_is_handed_over", "the_note_on_a_change_goes_out_once")
for _name in NEW:
    CASES[_name]["scripted_only"] = True

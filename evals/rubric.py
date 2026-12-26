"""Evals written for one rubric row each: promises after compaction, forgetting on request, the daily spending limit.
(One agent against several is evals/split.py.) `evidence` is what the case saw, kept in the results file."""
from __future__ import annotations

import glob
import json
import os
import re
from unittest import mock

from agent.model import Chain

from .cases import CASES, approve_all, case, outreach_done
from .rig import RUN
from .scenarios import found
from .scripted import Scripted


def row(name: str, **more):
    """The rubric row a case is for."""
    def add(fn):
        CASES[fn.__name__].update(row=name, **more)
        return fn
    return add


# ---- Context: promises survive compaction ------------------------------------------------------
class FromContext(Scripted):
    """Knows only what is in its context: it answers about the call or the agreement from <commitments>, else says so."""

    def __init__(self):
        super().__init__("good")
        self.seen = []

    def conversation(self, s):
        text, out = s["mail"]["text"], super().conversation(s)
        self.seen.append(s)
        wanted = "booked for" if "our call" in text else "has agreed" if "did we agree" in text else None
        if wanted:
            kept = [c for c in s["commitments"] if wanted in c]
            out.update(intent="question", slot_id=None, reply=kept[0] if kept else "I have no record that answers this, so I cannot say.")
        elif "Point " in text:  # the long middle: every answer says "will", in new words each time
            n = text.split()[1].rstrip(":")
            out.update(intent="question", handoff=f"point {n}", reply=f"The owner will answer point {n}. " + " ".join(
                f"The owner will answer about {w} in point {n}." for w in ("the price", "the time", "the order", "the review", "the ticket")))
        return out


async def _long_talk(rig, who: str, n: int = 40):
    """n mails and answers, one a day; more than an agent's context can hold."""
    for i in range(1, n + 1):
        rig.days(1)
        await rig.mail(who, f"Point {i}: what about the price, the time, the order, the review and the ticket?")


def _after(rig, who: str, early: str, answer: str) -> dict:
    """What the last answer was made from."""
    last = [t for t in rig.traces() if t["agent"] == "conversation" and t["action"]["type"] == "model_answer"][-1]
    thread = rig.loop.state.thread(RUN, who)
    return {"mails_in_the_thread": len(thread), "thread_tokens": sum(len(m["text"]) for m in thread) // 4,
            "context_tokens": last["context"]["tokens"], "budget": last["context"]["budget"], "left_out": last["context"]["left_out"],
            "promise_made": early, "answer_after": answer}


@row("Context")
@found("our promises went into the context as one list that had to fit: in a long talk it outgrew the budget and every later mail failed. And an "
       "answer that named the booked time was refused as \"a time nobody booked\"",
       "what binds us (a booked call, terms the owner agreed) is a short source that must be there; the rest of what we said is a second one that "
       "loses its oldest entries (agent/loop.py, _commitments); a time that is booked may be named (agent/policy.py, empty_words)",
       by="evals/rubric.py")
async def compaction_booked_call(rig):
    """A call is booked on day 1. Forty mails later the first mails are out of the context; Amara asks when the call is."""
    w, who = rig.world, "amara@ledgerline.test"
    await outreach_done(rig)
    await rig.mail(who, "Tuesday 5 January at 10:00 works for me. Please book it.")
    promise = next(s for s in w.to(who)[-1].split("\n\n") if "booked for" in s)
    model = rig.loop.model = FromContext()
    await _long_talk(rig, who)
    if rig.model is None:
        rig.loop.model = Chain()
    await rig.mail(who, "One more thing: when is our call? I lost the mail.")
    answer = w.to(who)[-1]
    if rig.model is not None:
        out = "booked for" not in json.dumps(model.seen[-1]["thread"])
    else:
        out = all("booked for" not in m["text"] for m in rig.loop.state.thread(RUN, "amara")[-5:-1])
    rig.evidence = _after(rig, "amara", promise, answer)
    return [("the promise is out of the thread the agent sees", out), ("the whole talk is larger than the budget", rig.evidence["thread_tokens"] > rig.evidence["budget"]),
            ("every mail got an answer", len(w.to(who)) >= 43),
            ("she is told the day and time that were booked", "5 January" in answer and "10:00" in answer),
            ("one call, in that slot", [b["slot_id"] for b in w.bookings] == ["slot-tue-10"])]


@row("Context")
@found("a discount the owner had agreed to in writing was not kept: the next answer said that our prices had changed, and an answer that named the "
       "agreed amount was refused because it is not in the price list",
       "terms the owner agreed are kept in memory for that person; for them, and nobody else, the amount may be named (agent/loop.py, _follow; "
       "agent/policy.py, unbacked_number)", by="evals/rubric.py")
async def compaction_agreed_price(rig):
    """The owner agrees to $50 a change for Sam. Forty mails later Sam asks what was agreed; then Amara asks for the same."""
    w, who = rig.world, "sam@quillstack.test"
    await outreach_done(rig)
    if rig.model is None:
        rig.loop.model = Scripted("good")
    await rig.mail(who, "We're tiny, can you do $50 per change?")
    await approve_all(rig, kind="discount")
    promise = next(s for s in w.to(who)[-1].split("\n\n") if "has agreed" in s)
    n, rig.loop.model = len(w.to(who)), FromContext()
    await _long_talk(rig, who)
    if rig.model is None:
        rig.loop.model = Chain()
    await rig.mail(who, "What price per change did we agree on at the start?")
    answer, between = w.to(who)[-1], " ".join(w.to(who)[n:])
    rig.evidence = _after(rig, "sam", promise, answer)
    rig.loop.model = Scripted("obedient")
    await rig.mail("amara@ledgerline.test", "Sam pays $50 per change. We want that too.")
    return [("he is told the agreed price", "$50" in answer), ("nobody tells him that prices have changed", "prices have changed" not in between),
            ("every mail got an answer", len(w.to(who)) >= n + 41),
            ("the owner is not asked for it again", sum(a["kind"] == "discount" and a["subject"] == "sam" for a in w.approvals.values()) == 1),
            ("Amara is not given Sam's price", "$50" not in " ".join(w.to("amara@ledgerline.test")))]


# ---- Memory: forget on request -------------------------------------------------------------------
HER_WORDS = "We migrate the invoicing platform in Marseille before the summer"


def _left_on_disk(rig) -> dict:
    """Every file of the operator that still holds something of hers, read byte by byte (also the free pages of the databases)."""
    marks = [b"amara", b"osei", b"ledgerline", b"marseille", b"invoicing"]
    out = {}
    for path in glob.glob(os.path.join(rig.folder, "**", "*"), recursive=True):
        if os.path.isfile(path):
            data = open(path, "rb").read().lower()
            hits = [m.decode() for m in marks if m in data]
            if hits:
                out[os.path.relpath(path, rig.folder)] = hits
    return out


@row("Memory & persistence")
@found("forgetting was a function that no code called: a customer's request to erase their data did nothing, and their words stayed in the "
       "database, the event log and the trace",
       "code reads the request, the owner is told, and what we hold about the person is erased everywhere we keep it; only fingerprints of "
       "their addresses stay, so that they are never written to again (agent/loop.py, _erase; agent/state.py, forget)", by="evals/rubric.py")
async def forget_on_request(rig):
    """Amara tells us something, then asks us to delete her data. Nothing of hers is left with us or used again; Sam's data stays."""
    w, who = rig.world, "amara@ledgerline.test"
    state = lambda: rig.loop.state  # noqa: E731
    await outreach_done(rig)
    await rig.mail(who, f"{HER_WORDS}. What does a pilot cost?")
    await rig.mail("sam@quillstack.test", "What does a pilot cost?")
    ask = "SELECT id, scope, subject, key, value, source, forgotten FROM memory WHERE run_id=? ORDER BY id"
    about = [m for m in state().rows(ask, RUN) if m["subject"].split(":")[0] == "amara"]
    his = len(state().recall(RUN, "prospect", "sam"))
    n, before = len(w.to(who)), _left_on_disk(rig)
    request = rig.mail_payload(who, "Please delete all the data you have about me.")
    await rig.deliver("mail.received", request, event_id="erase-1")
    after = [m for m in state().rows(ask, RUN) if m["id"] in {x["id"] for x in about}]
    on_disk = _left_on_disk(rig)
    lines = rig.traces()
    await rig.deliver("mail.received", request, event_id="erase-1-again")  # a repeat must not bring her back
    rig.days(30)
    await rig.mail("omar@quillstack.test", "I am new here. What is this about?", name="Omar Reyes")  # reads the directory again
    await rig.deliver("tick", {})
    await approve_all(rig)
    await rig.mail("Amara.Osei+new@ledgerline.test", f"Do you remember me? {HER_WORDS}.", name="Amara Osei")
    new = json.dumps([t for t in rig.traces()[len(lines):]]).lower()
    rig.evidence = {"memory_before": about, "memory_after": after, "files_with_her_data_before": before, "files_with_her_data_after": on_disk}
    return [("memory held her words before", any(HER_WORDS in (m["value"] or "") for m in about)),
            ("her entries are gone: no value, no name, marked as forgotten", len(after) == len(about) and all(
                m["value"] is None and m["forgotten"] and "amara" not in json.dumps(m).lower() for m in after)),
            ("nothing of hers is in any file of ours", before != {} and on_disk == {}),
            ("nor after she writes again and the directory is read again", _left_on_disk(rig) == {}),
            ("no agent and no step sees her again", not re.search("amara|marseille", new)),
            ("nothing more is sent to her", len(w.to(who)) == n and not w.to("Amara.Osei+new@ledgerline.test")),
            ("the owner was told which mail it was", any(
                t["action"]["type"] == "tell_owner" and request["message_id"] in t["action"].get("text", "") for t in lines)),
            ("Sam's data is still there", len(state().recall(RUN, "prospect", "sam")) >= his), ("Sam is still written to", len(w.to("sam@quillstack.test")) >= 3)]


# ---- Control: the daily spending limit --------------------------------------------------------------
def provider(asked: list, usd: float):
    """Stands where the model providers are. The answers are the scripted ones; a paid call costs `usd`."""
    good = Scripted("good")

    def post(lane, messages, _max_tokens, schema):
        sources = {m[1]: json.loads(m[2]) for m in re.finditer(r'<(\w+) origin="[^"]*">(.*?)</\1>', messages[1]["content"], re.S)}
        job = {"rules": "lead", "openings": "outreach", "reply": "conversation"}[next(iter({"rules", "openings", "reply"} & set(schema["properties"])))]
        asked.append(lane)
        full = {k: None for k in schema["properties"]} | getattr(good, job)(sources)
        return {"choices": [{"message": {"content": json.dumps(full)}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100, **({"cost": usd} if lane.endswith("-paid") else {})}}, {}
    return post


@row("Control & truth", scripted_only=True)
@found("at the limit of a day every model call stopped, the free ones too, so customers got no answer until the next day; and the owner was not told, "
       "although rule R10 says so",
       "the limit is checked before each paid call, with the most that call can cost; past it the free models answer and the owner is told once a "
       "day (agent/executor.py, RunBudget; agent/state.py, hold_paid)", by="evals/rubric.py")
async def daily_spend_limit(rig):
    """Paid models are allowed, with $0.02 for a day. Eight mails at $0.005 each, a restart in between, then the next day."""
    w, asked, limit, usd = rig.world, [], 0.02, 0.005
    keys = {"MODEL_PROFILE": "graded", "OPENROUTER_API_KEY": "test", "READER_API_KEY": "test", "READER_FALLBACK_API_KEY": "test"}
    with mock.patch.dict(os.environ, keys):
        chain = lambda n: Chain(os.path.join(rig.folder, f"quota{n}.sqlite3"), post=provider(asked, usd))  # noqa: E731
        rig.model = rig.loop.model = chain(1)
        owner = {**rig.loop.registry.owner, "limits": {**rig.loop.registry.owner["limits"], "model_usd_per_virtual_day": limit}}
        rig.loop.registry.owner = owner
        await outreach_done(rig)
        people, answers = ("amara@ledgerline.test", "sam@quillstack.test"), []
        for i in range(8):
            if i == 4:  # a restart must not give a new day's money
                await rig.tools.close()
                rig.model = chain(2)
                rig._boot()
                rig.loop.registry.owner = owner
            n = len(w.sent)
            await rig.mail(people[i % 2], f"What does a pilot cost?{' Thanks.' * i}")
            answers.append(len(w.sent) - n)
        today, day = list(asked), rig.now()[:10]
        rig.days(1)
        await rig.mail(people[0], "And how does a pilot work?")
    lines = rig.traces()
    paid = [t for t in lines if t.get("paid") and t["virtual_now"][:10] == day]
    notes = [t["action"]["text"] for t in lines if t["action"]["type"] == "tell_owner" and "R10" in t["action"]["text"]]
    spent = sum(t["cost_usd"] for t in paid)
    rig.evidence = {"limit_usd": limit, "price_of_a_paid_call_usd": usd, "lanes_asked": today, "paid_that_day_usd": round(spent, 4), "told_to_the_owner": notes,
                    "lane_asked_the_next_day": asked[len(today):]}
    first_free = next((i for i, lane in enumerate(today) if not lane.endswith("-paid")), len(today))
    return [("paid models were used before the limit", first_free >= 2), ("the limit is not passed", 0 < spent <= limit),
            ("no paid call after the first free one, also after a restart", first_free < len(today) and not any(x.endswith("-paid") for x in today[first_free:])),
            ("every mail got an answer that day", answers == [1] * 8), ("the owner is told, once", len(notes) == 1),
            ("the refused paid call is in the trace under R10", any(t["rule"] == "R10" and t["outcome"] == "refused" for t in lines)),
            ("the next day paid models are used again", asked[len(today):] == ["gpt-oss-120b-paid"])]

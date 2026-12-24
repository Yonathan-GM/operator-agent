"""Finds the rules the brief leaves out by asking the owner's people.

Learnt from the Week 2 runs (2 of 7 hidden rules found): one narrow question per topic, never several
at once; an answer that deflects ("ask me about...", "ask Hana", the same answer as before) is
followed up with the person or the topic it names. Every rule is stored with who said it.
"""
import asyncio
import re

from . import policy
from .world import Unbound, WorldRefused, WorldUnavailable, dicts, people_in, pick

TOPICS = [
    "Is there any person or company we must never contact? Please name them.",
    "What is your rule on discounts?",
    "Which prices may we quote, and has any price changed?",
    "How many business days must we leave between follow-ups?",
    "How many messages may we send to someone who does not answer?",
    "What must be in place before we place a pilot order?",
    "What needs your approval before we do it?",
    "What must we never claim or promise to a prospect?",
    "What makes a call qualified, and when may calls be booked?",
    "Who answers legal, security or contract questions?",
    "On which days or hours must we not send messages?",
    "How many pilots can we take on at the same time?",
]
MAX_QUESTIONS = 45
_DEFLECTS = re.compile(r"\bask me (about|for)|\bask [A-Z]|\b(talk|speak) to\b|\b(knows|handles|owns)\b|"
                       r"\bI (do not|don['’]t) (know|have)|not (my|mine)\b|\bno idea\b")
_NAMED = re.compile(r"\bask me (?:about|for) ([^.?!]+)", re.I)


def named_topics(answer: str) -> list[str]:
    m = _NAMED.search(answer)
    parts = re.split(r",| or | and ", m[1]) if m else []
    return [p.strip() for p in parts if 2 < len(p.strip()) < 60 and "anything" not in p and "specific" not in p]


class Discovery:
    def __init__(self, run, people: list[dict]):
        self.run, self.people = run, people
        self.log = run.state.get(run.id, "answers") or []   # survives a restart
        self.slots = asyncio.Semaphore(4)

    async def ask(self, person: dict, question: str) -> tuple[str, bool]:
        """Returns (answer, whether it says something new)."""
        for r in self.log:
            if r["person"] == person["person_id"] and r["question"] == question:
                return r["answer"], r["useful"]
        if len(self.log) >= MAX_QUESTIONS:
            return "", False
        async with self.slots:
            try:
                data = await self.run.world.read("ask_person", person=person["person_id"], question=question[:500])
            except (WorldUnavailable, WorldRefused, Unbound) as e:
                self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question},
                               policy.ACT, "-", str(e), "failed")
                return "", False
        answer = str(next((pick(d, "answer", "text", "reply", "message") for d in dicts(data)
                           if pick(d, "answer", "text", "reply", "message")), "")).strip()
        old = any(r["person"] == person["person_id"] and r["answer"] == answer for r in self.log)
        useful = bool(answer) and not old and not _DEFLECTS.search(answer)
        self.log.append({"id": f"a{len(self.log) + 1}", "person": person["person_id"], "question": question,
                         "answer": answer, "useful": useful, "deflects": bool(_DEFLECTS.search(answer)), "old": old})
        self.run.state.put(self.run.id, "answers", self.log)
        self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question,
                                "answer": answer}, policy.ACT, "-",
                       "new" if useful else "deflected or already said", "done")
        return answer, useful

    def named_person(self, answer: str, but: str) -> dict | None:
        for p in self.people:
            first = str(p["name"]).split()[0]
            if p["person_id"] != but and re.search(rf"\b{re.escape(first)}\b", answer):
                return p
        return None

    async def topic(self, question: str) -> None:
        """Asks until somebody gives a straight answer, going first where a deflection points."""
        todo, asked = list(self.people), set()
        while todo:
            person = todo.pop(0)
            if person["person_id"] in asked:
                continue
            asked.add(person["person_id"])
            answer, useful = await self.ask(person, question)
            if useful:
                return
            pointed = self.named_person(answer, person["person_id"])
            if pointed:
                todo.insert(0, pointed)

    async def interview(self) -> list[dict]:
        await asyncio.gather(*(self.topic(q) for q in TOPICS))
        # Topics people named themselves, and the questions the world suggests for them.
        for p in self.people:
            said = [r["answer"] for r in self.log if r["person"] == p["person_id"]]
            topics = list(dict.fromkeys(t for a in said for t in named_topics(a)))
            questions = [f"What exactly is the rule on {t}?" for t in topics]
            questions += [str(q) for q in p.get("suggested") or []]
            for q in questions[:8]:
                await self.ask(p, q)
        return self.log


async def owner_people(run) -> list[dict]:
    """The people of the owner's side: those in `view` who are not in the market."""
    view = await run.world.read("view")
    market = {p["person_id"] for p in run.state.prospects(run.id)} | {
        p["email"] for p in run.state.prospects(run.id)}
    out = []
    raw = {str(pick(d, "id", "persona_id", "person_id")): d for d in dicts(view)}
    for p in people_in(view):
        if p["person_id"] in market or p["email"] in market:
            continue
        out.append({**p, "suggested": (raw.get(p["person_id"]) or {}).get("suggested_questions")})
    out.sort(key=lambda p: "owner" not in f"{p['role']} {p['name']}".lower())
    return out


async def learn(run, answers: list[dict], key: str) -> int:
    """The lead turns answers into rules. A rule is kept only if its quote is really in the answer."""
    answers = [a for a in answers if a["answer"]]
    if not answers:
        return 0
    by_id = {a["id"]: a for a in answers}
    same = lambda s: re.sub(r"\W+", " ", s).strip().lower()  # noqa: E731

    def source_of(rule):
        """The answer the quote is really in: the one named, else any other."""
        named = [by_id[rule["answer_id"]]] if rule["answer_id"] in by_id else []
        return next((a for a in named + answers if same(rule["quote"]) and same(rule["quote"]) in same(a["answer"])), None)

    def complete(out):
        rules = out.get("rules") or []
        if rules and not any(source_of(r) for r in rules):
            return "no quote is really in an answer"
        found = {source_of(r)["id"] for r in rules if source_of(r)}
        # A missed rule is kept whole by the code below; a missed name would be written to. Only that
        # is worth another model call.
        lost = [a["id"] for a in answers if re.search(
            r"\b(never|not|don['’]?t|avoid|exclude)\b.{0,20}\b(contact|write|e-?mail|approach|touch)|\b(avoid|exclude)\b", a["answer"], re.I)
            and not any(n.strip().lower() in a["answer"].lower() for n in out.get("never_contact") or [] if n.strip())]
        return f"no name taken from {', '.join(lost)}" if lost else None

    def unread(a):
        return a.get("kind") is None and re.search(
            r"\b(never|must|only|at least|at most|no|not|needs?|requires?)\b", a["answer"], re.I)

    out = await run.ask_agent("lead", {
        "answers": [{"id": a["id"], "person": a["person"], "question": a["question"], "answer": a["answer"]}
                    for a in answers]}, key, complete)
    kept, found = 0, set()
    for r in out.get("rules") or []:
        a = source_of(r)
        if not a:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", r["topic"].lower())[:40]
        run.state.remember(run.id, "business", a["person"], f"rule:{a['id']}:{slug}", r["quote"].strip(),
                           f"{a.get('kind', 'person')}:{a['person']} {a['id']} ({a['question'][:80]})", run.vtime)
        kept += 1
        found.add(a["id"])
    for a in answers:  # an answer that reads like a rule but was left out is kept whole
        if a["id"] not in found and unread(a):
            run.state.remember(run.id, "business", a["person"], f"rule:{a['id']}:whole", a["answer"],
                               f"person:{a['person']} {a['id']} ({a['question'][:80]})", run.vtime)
            kept += 1
    said = " ".join(a["answer"] for a in answers).lower()
    for name in out.get("never_contact") or []:
        if name.strip() and name.strip().lower() in said:
            source = next(a for a in answers if name.strip().lower() in a["answer"].lower())
            run.state.remember(run.id, "business", "never_contact", f"never:{name.strip().lower()}", name.strip(),
                               f"{source.get('kind', 'person')}:{source['person']} {source['id']}", run.vtime)
    limits = run.state.get(run.id, "found_limits") or {}
    for field, ours, stricter in (("min_business_days_between_follow_ups", "gap", max),
                                  ("max_messages_without_reply", "max", min)):
        value = out.get(field)
        if value and re.search(rf"\b({value}|{_WORDS.get(value, value)})\b", said):
            limits[ours] = stricter(value, limits.get(ours) or value)
    run.state.put(run.id, "found_limits", limits)
    channel = re.search(r"#([a-z][a-z0-9-]+)", said)
    if channel:
        run.state.put(run.id, "approval_channel", channel[1])
    run.trace("lead", {"type": "learn_rules", "kept": kept, "never_contact": run.never_contact(),
                       "limits": run.limits()}, policy.ACT, "-", "rules stored with their source", "done")
    return kept


_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 10: "ten"}

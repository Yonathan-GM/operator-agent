"""Finds the rules the brief leaves out by asking the owner's people.

Learnt from the Week 2 runs (2 of 7 hidden rules found): one narrow question per topic, never several
at once; an answer that deflects ("ask me about...", "ask Hana", the same answer as before) is
followed up with the person or the topic it names. Every rule is stored with who said it. An owner who does not
answer holds nothing up (Market Week practice run 01a2ace6): see Discovery.
"""
import re
import time

from frontdoor.gate import Stopped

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
ASK_TIMEOUT_S = 30.0  # one try; in run 01a2ace6 an answer took about 17 s when nothing else was asked at the same time
INTERVIEW_S = 40.0    # no new question after this long in one event; the rest are asked at the next tick
MAX_LOST = 2          # so many calls without any answer, one after the other, end the questions of this event
DEFAULTS = dict(zip(TOPICS, (
    "the names in the brief, and everybody who opted out", "no discount without the owner's written yes (R4)", "only prices of the product registry (R4)",
    "the longest gap that the registry or the brief gives (R3)", "at most the registry's number of messages (R2)", "every order waits for the owner (R7)",
    "templates, orders, discounts and other prices wait for the owner (R4, R6, R7)", "only claims with evidence in the product registry (R5)",
    "only open slots of the owner's calendar (R9)", "the owner (R11)")))
_SAYS_A_RULE = re.compile(r"\b(yes|no|not|none|nobody|never|must|only|always|until|unless|at (least|most)|up to|require[sd]?|needs?|approv\w+|fine|allowed)\b|n['\u2019]t\b|"
                          r"(?<![\w.@])\d+(?!\.?\d|\w)", re.I)
_NO_TOPIC = {"what", "which", "when", "there", "your", "must", "rule", "rules", "many", "person", "please", "them", "days", "does", "exactly"}
_DEFLECTS = re.compile(r"\b[Aa]sk me (about|for)|\bask [A-Z]|\b(talk|speak) to\b|\b(knows|handles|owns)\b|"
                       r"\bI (do not|don['’]t) (know|have)|not (my|mine)\b|\bno idea\b")
_NAMED = re.compile(r"\bask me (?:about|for) ([^.?!]+)", re.I)


def named_topics(answer: str) -> list[str]:
    m = _NAMED.search(answer)
    parts = re.split(r",| or | and ", m[1]) if m else []
    return [p.strip() for p in parts if 2 < len(p.strip()) < 60 and "anything" not in p and "specific" not in p]


def answers(question: str, answer: str) -> bool:
    """Whether this can be an answer to this question: it states a rule or a number, or speaks of what was asked."""
    words = lambda t: {w[:5] for w in re.findall(r"[a-z]{4,}", t.lower()) if w not in _NO_TOPIC}  # noqa: E731
    return bool(_SAYS_A_RULE.search(answer) or words(question) & words(answer))


class Discovery:
    """Never waits for the owner: a question is tried once, all questions of one event share a time budget, and what is not answered is noted.
    The defaults hold meanwhile. A question without an answer is asked again on another virtual day, never on the same one."""

    def __init__(self, run, people: list[dict]):
        self.run, self.people = run, people
        self.log = run.state.get(run.id, "answers") or []   # survives a restart
        self.until, self.lost, self.cut = time.monotonic() + INTERVIEW_S, 0, False

    async def ask(self, person: dict, question: str) -> tuple[str, bool]:
        """Returns (answer, whether it says something new)."""
        entry = next((r for r in self.log if r["person"] == person["person_id"] and r["question"] == question), None)
        if entry and (entry["answer"] or entry.get("day") == self.run.day):
            return entry["answer"], entry["useful"]
        if self.run.ctx.stopped():
            raise Stopped("stopped before a question")
        if time.monotonic() > self.until or self.lost >= MAX_LOST:
            self.cut = True
            return "", False
        if not entry:
            if len(self.log) >= MAX_QUESTIONS:
                return "", False
            entry = {"id": f"a{len(self.log) + 1}", "person": person["person_id"], "question": question}
            self.log.append(entry)
        entry.update(answer="", useful=False, deflects=False, old=False, day=self.run.day)
        self.run.state.put(self.run.id, "answers", self.log)  # before the call: after a crash it is not asked twice
        try:
            data = await self.run.world.ask_once("ask_person", ASK_TIMEOUT_S, person=person["person_id"], question=question[:500])
        except (WorldUnavailable, WorldRefused, Unbound) as e:
            self.lost += 1
            self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question},
                           policy.ACT, "-", str(e), "failed")
            return "", False
        self.lost = 0
        answer = str(next((pick(d, "answer", "text", "reply", "message") for d in dicts(data)
                           if pick(d, "answer", "text", "reply", "message")), "")).strip()
        old = any(r is not entry and r["person"] == person["person_id"] and r["answer"] == answer for r in self.log)
        useful = bool(answer) and not old and not _DEFLECTS.search(answer)
        entry.update(answer=answer or "(an empty answer)", useful=useful, deflects=bool(_DEFLECTS.search(answer)), old=old)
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
        todo, asked, said = list(self.people), set(), []
        while todo:
            person = todo.pop(0)
            if person["person_id"] in asked:
                continue
            asked.add(person["person_id"])
            answer, useful = await self.ask(person, question)
            if self.cut:
                return
            if useful and answers(question, answer):
                return
            said.append(answer)
            pointed = self.named_person(answer, person["person_id"])
            if pointed:
                todo.insert(0, pointed)
        if asked:
            self.no_answer(question, said)

    def no_answer(self, question: str, said: list[str]) -> None:
        """On record once per question: nobody answered it, and what holds instead."""
        key = "no_answer:" + re.sub(r"[^a-z0-9]+", "-", question.lower()).strip("-")[:60]
        if any(m["key"] == key for m in self.run.state.recall(self.run.id, "business", "owner", "no_answer:")):
            return
        holds = DEFAULTS.get(question, "the rules of the registry hold")
        heard = next((x for x in said if x), "no answer came")
        self.run.state.remember(self.run.id, "business", "owner", key, {"question": question, "heard": heard[:300], "holds": holds}, self.run.trigger, self.run.vtime)
        self.run.trace("lead", {"type": "owner_gave_no_answer", "question": question, "heard": heard[:300]}, policy.ACT, "-",
                       f"owner gave no answer; default: {holds}", "done")

    async def interview(self) -> list[dict]:
        """One question at a time: the world answers them one after the other anyway, and four at once ran into the time limit."""
        for q in TOPICS:
            await self.topic(q)
        # Topics people named themselves, and the questions the world suggests for them.
        for p in self.people:
            said = [r["answer"] for r in self.log if r["person"] == p["person_id"]]
            topics = list(dict.fromkeys(t for a in said for t in named_topics(a)))
            questions = [f"What exactly is the rule on {t}?" for t in topics]
            questions += [str(q) for q in p.get("suggested") or []]
            for q in questions[:8]:
                await self.ask(p, q)
        self.run.state.put(self.run.id, "questions_open", self.cut or any(not r["answer"] for r in self.log))
        return self.log


async def owner_people(run) -> list[dict]:
    """The people of the owner's side: those in `view` who are not in the market."""
    view = await run.world.read("view")
    market = {p["person_id"] for p in run.state.prospects(run.id)} | {
        p["email"] for p in run.state.prospects(run.id) if p["email"]}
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

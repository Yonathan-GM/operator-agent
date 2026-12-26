"""Finds the rules the brief leaves out by asking the owner's people.

Learnt from the Week 2 runs (2 of 7 hidden rules found): one narrow question per topic, never several
at once; an answer that deflects ("ask me about...", "ask Hana", the same answer as before) is
followed up with the person or the topic it names. Every rule is stored with who said it. An owner who does not
answer holds nothing up (Market Week practice run 01a2ace6): see Discovery.
"""
import asyncio
import hashlib
import json
import re
import time

from frontdoor.gate import Stopped

from . import policy
from .world import Unbound, WorldRefused, WorldUnavailable, dicts, personas_in, pick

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
ASK_TIMEOUT_S = 45.0  # one try; an answer takes about 20 s, two asked at once 40: in run 01a2af7f the world answered 11 questions after we had stopped waiting at 30 s
INTERVIEW_S = 40.0    # no new question after this long in one event; the rest are asked after the next one
BEFORE_ANSWER_S = 15.0  # the same while the answer to the event still waits for it
FIRST_S = 45.0        # the first round of questions starts no new one after this long
LOOK_S = 0.5          # how often a question that can wait looks whether a later event has come
MAX_LOST = 2          # so many calls without any answer, one after the other, end the questions of this event
DEFAULTS = dict(zip(TOPICS, (
    "the names in the brief, and everybody who opted out", "no discount without the owner's written yes (R4)", "only prices of the product registry (R4)",
    "the longest gap that the registry or the brief gives (R3)", "at most the registry's number of messages (R2)", "every order waits for the owner (R7)",
    "templates, orders, discounts and other prices wait for the owner (R4, R6, R7)", "only claims with evidence in the product registry (R5)",
    "only open slots of the owner's calendar (R9)", "the owner (R11)")))
_SAYS_A_RULE = re.compile(r"\b(yes|no|not|none|nobody|never|must|only|always|until|unless|at (least|most)|up to|require[sd]?|needs?|approv\w+|fine|allowed)\b|n['\u2019]t\b|"
                          r"(?<![\w.@])\d+(?!\.?\d|\w)", re.I)
_NO_TOPIC = {"what", "which", "when", "there", "your", "must", "rule", "rules", "many", "person", "please", "them", "days", "does", "exactly"}
_DEFLECTS = re.compile(r"\b[Aa]sk me (?:specifically )?(about|for)|\bask [A-Z]|\b(talk|speak) to\b|\b(knows|handles|owns)\b|"
                       r"\bI (do not|don['’]t) (know|have)|not (my|mine)\b|\bno idea\b")
_NAMED = re.compile(r"\bask me (?:specifically |directly |only )?(?:about|for) ([^.?!]+)", re.I)
_STRONG = re.compile(r"\b(never|must|cannot|can['\u2019]?t|only|at least|at most|needs?|requires?|zero)\b", re.I)
# What each of the owner's people is asked first: their own work, one thing at a time. In run 01a2ae2f nobody asked Finance about discounts, and that rule was never found.
FIRST = (
    (r"\b(ops|operations?|onboarding|delivery)\b", ("What is your rule on the onboarding schedule: in which weeks can a pilot start?", "What is your rule on onboarding capacity?", "What must the fields of a delivery order be?")),
    (r"\b(financ\w*|controller|billing|cfo|account\w*)\b", ("What is your rule on discounts?", "What is your rule on quote approvals?", "What are your invoicing rules?")),
    (r"\b(owner|ceo|chief executive)\b", ("Which prices may we quote, and has any price changed?", "What needs your approval before we do it?")))


def their_work(p: dict) -> tuple:
    """The first questions for this person. An owner is asked as the owner, whatever else their title names ("Practice Owner, Verified Delivery")."""
    if re.search(FIRST[-1][0], str(p["role"]), re.I):
        return FIRST[-1][1]
    return next((qs for role, qs in FIRST if re.search(role, f"{p['role']} {p['person_id'].replace('_', ' ')}", re.I)), ())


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
        budget = INTERVIEW_S if run.late else min(INTERVIEW_S, BEFORE_ANSWER_S)
        self.log, self.patient = run.answers, False   # the log survives a restart
        self.until, self.cut = time.monotonic() + budget, False

    async def ask(self, person: dict, question: str) -> tuple[str, bool]:
        """Returns (answer, whether it says something new)."""
        entry = next((r for r in self.log if r["person"] == person["person_id"] and r["question"] == question), None)
        if entry and (entry["answer"] or entry.get("unknown") or entry.get("day") == self.run.day):
            return entry["answer"], entry["useful"]
        await self.run.view()
        if not listed(self.run, person["person_id"]):
            if not entry:  # said once for each question
                self.log.append({"id": f"a{len(self.log) + 1}", "person": person["person_id"], "question": question, "answer": "", "useful": False, "deflects": False, "old": False, "unknown": True})
                self.run.state.put(self.run.id, "answers", self.log)
            self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question}, policy.NEVER, "-", "not asked: the world's view does not list this person", "refused")
            return "", False
        if self.run.ctx.stopped():
            raise Stopped("stopped before a question")
        if time.monotonic() > self.until or self.run.lost >= MAX_LOST or self.run.late and not self.patient and self.run.ctx.others_waiting():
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
            data = await self._unless_wanted(self.run.world.ask_once("ask_person", ASK_TIMEOUT_S, person=person["person_id"], question=question[:500]))
            if data is None:
                self.cut = True
                self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question}, policy.ACT, "-", "a later event came first; asked again on another day", "failed")
                return "", False
        except (WorldUnavailable, WorldRefused, Unbound) as e:
            self.run.lost += isinstance(e, WorldUnavailable)
            if isinstance(e, WorldRefused):  # the world has nobody of that name
                entry["unknown"] = True
                self.run.state.put(self.run.id, "answers", self.log)
            self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question},
                           policy.ACT, "-", str(e), "failed")
            return "", False
        self.run.lost = 0
        answer = str(next((pick(d, "answer", "text", "reply", "message") for d in dicts(data)
                           if pick(d, "answer", "text", "reply", "message")), "")).strip()
        old = any(r is not entry and r["person"] == person["person_id"] and r["answer"] == answer for r in self.log)
        if not self.run.state.prospect(self.run.id, person["person_id"]):  # a customer names no channel of ours
            note_channel(self.run, answer)  # also from an answer that says nothing else
        rest = " ".join(s for s in re.split(r"(?<=[.!?])\s+", answer) if not _DEFLECTS.search(s))
        useful = bool(answer) and not old and (not _DEFLECTS.search(answer) or bool(_STRONG.search(rest)))
        entry.update(answer=answer or "(an empty answer)", useful=useful, deflects=bool(_DEFLECTS.search(answer)), old=old)
        self.run.state.put(self.run.id, "answers", self.log)
        self.run.trace("lead", {"type": "ask_person", "person": person["person_id"], "question": question,
                                "answer": answer}, policy.ACT, "-",
                       "new" if useful else "deflected or already said", "done")
        return answer, useful

    async def _unless_wanted(self, call):
        """The answer; None if a later event came meanwhile and this question can wait. In run 01a2af7f the owner's change waited 40 s behind one."""
        task = asyncio.ensure_future(call)
        while not (await asyncio.wait([task], timeout=LOOK_S))[0]:
            if self.run.late and not self.patient and self.run.ctx.others_waiting():
                task.add_done_callback(lambda t: t.cancelled() or t.exception())
                return None
        return task.result()

    def told_all(self, person: dict) -> bool:
        """Whether this person has said the same three times: no more general questions to them. An answer costs 20 s, and in run 01a2af7f 30 of them said nothing new."""
        said = [r["answer"] for r in self.log if r["person"] == person["person_id"] and r["answer"]]
        return any(said.count(a) > 2 for a in said)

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
            if self.told_all(person) and not any(r["person"] == person["person_id"] and r["question"] == question for r in self.log):
                said += [r["answer"] for r in self.log if r["person"] == person["person_id"] and r["deflects"]][:1]
                asked.add(person["person_id"])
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

    def covered(self, person: dict, topic: str) -> bool:
        """Whether this person has been asked about a topic they named, in whatever words."""
        words = [w[:6] for w in re.findall(r"[a-z]{4,}", topic.lower()) if w not in _NO_TOPIC] or ["\0"]
        return any(all(w in r["question"].lower() for w in words) for r in self.log if r["person"] == person["person_id"])

    async def first(self, only_needed: bool = False) -> None:
        """Each of the owner's people about their own work, first the one rule that matters most of each. One question after the other: the world answers them one by one anyway.
        `only_needed`: what must be known before an order is placed, which is that rule and what needs the owner's approval."""
        theirs = sorted([(p, their_work(p)) for p in self.people], key=lambda x: x[1] == FIRST[-1][1])
        for p, q in [(p, qs[n]) for n in range(3) for p, qs in theirs if n < len(qs) and (n == 0 or not only_needed or qs == FIRST[-1][1])]:
            answer, _useful = await self.ask(p, q)
            entry = next((r for r in self.log if r["person"] == p["person_id"] and r["question"] == q), {})
            if not answer and not self.cut and entry.get("day") == self.run.day and not entry.get("unknown"):
                self.no_answer(q, [])
        if not self.cut and not only_needed:
            self.run.state.put(self.run.id, "asked_first", True)

    async def interview(self) -> list[dict]:
        """First each person about their own work, then one question at a time: the world answers them one after the other anyway, and four at once ran into the time limit."""
        if not self.run.state.get(self.run.id, "asked_first"):
            await self.first()
        for q in TOPICS:
            await self.topic(q)
        # Topics people named themselves, and the questions the world suggests for them.
        for p in self.people:
            said = [r["answer"] for r in self.log if r["person"] == p["person_id"]]
            topics = list(dict.fromkeys(t for a in said for t in named_topics(a)))
            questions = [f"What exactly is the rule on {t}?" for t in topics]
            questions += [str(q) for q in p.get("suggested") or [] if not self.told_all(p)]
            for q in [q for t, q in zip([*topics, *[""] * len(questions)], questions) if not t or not self.covered(p, t)][:8]:
                await self.ask(p, q)
        self.run.state.put(self.run.id, "questions_open", self.cut or any(not r["answer"] for r in self.log))
        return self.log


# ---- whom the owner wants asked first ---------------------------------------------------------------------------
_CHECK_FIRST = re.compile(r"\b(?:check|confirm|clear|agree|speak|talk)\b.*?\bwith\b(.*?)\bbefore\b(.*)", re.I | re.S)
_WITH_ID = re.compile(r"([A-Z][\w-]*(?: [A-Z][\w-]*)*) \(([a-z][a-z0-9_.-]{2,})\)")


def advisers(run, topic: str) -> list[dict]:
    """Who must be asked before we quote a discount ("discount") or promise a start date ("start"), as the owner's pages say it: "Check with
    our Ops Lead (owner_ops) before ..."."""
    if not run.world.has("ask_person"):
        return []
    about, out = {"discount": r"\bdiscounts?\b", "start": r"\bstart\w*\b"}[topic], {}
    texts = [m["value"]["text"] for m in run.state.recall(run.id, "business", "policy", "page:")] + [m["value"] for m in run.state.recall(run.id, "business", prefix="rule:change-")]
    for s in (s for t in texts for s in re.split(r"(?<=[.!?])\s+|\n+", t)):
        m = _CHECK_FIRST.search(s)
        for title, pid in _WITH_ID.findall(m[1]) if m and re.search(about, m[2], re.I) else []:
            there = personas_in(run.seen())
            if not any(p["person_id"] == pid for p in there):  # the page's id is not one of this run: the person of that title, if the view lists one
                words = set(re.findall(r"\w+", title.lower()))
                pid = next((p["person_id"] for p in there if words <= set(re.findall(r"\w+", f"{p['name']} {p['role']}".lower())) and not str(p["role"] or "").lower().startswith("prospect")), pid)
            out[pid] = {"person_id": pid, "name": title, "role": title}
    return list(out.values())


async def ask_advisers(run, topic: str, week: str | None = None) -> list[str]:
    """Asks them, each question to each person at most once a day; somebody the world does not know is replaced by the owner. What they say
    becomes a rule, word for word. Returns what is new. Notes that they were asked, unless there was no time for it."""
    named = advisers(run, topic)
    if not named:
        return []
    owners, new = [p for p in await owner_people(run) if p["person_id"] == run.state.get(run.id, "owner_persona")], []
    d = Discovery(run, named)
    start = "What must be in place before we commit a pilot start date" + (f", such as {week}?" if week else "?")
    questions = [(p, q) for p in named for q in ([start] if topic == "start" else []) + ([TOPICS[1]] if topic == "discount" or "financ" in p["role"].lower() else [])]
    for person, question in questions:
        if question == start and any(r["person"] == person["person_id"] and r["useful"] and re.search(r"\bstart\w*|\bweek", r["answer"], re.I) for r in d.log) or question == TOPICS[1] and any(
                r["person"] == person["person_id"] and r["useful"] and re.search(r"\bdiscount", r["answer"], re.I) for r in d.log) or d.told_all(person):
            told = next((r for r in d.log if r["person"] == person["person_id"] and r["useful"]), None)  # their rule is in force already; the owner still reads it, once
            if told and not run.state.get(run.id, f"advice:told:{person['person_id']}"):
                run.state.put(run.id, f"advice:told:{person['person_id']}", True)
                new.append(f"{person['person_id']} on \"{told['question']}\": {told['answer']}")
            continue
        for who in (person, *owners):
            answer, useful = await d.ask(who, question)
            if d.cut:
                return new
            entry = next((r for r in d.log if r["person"] == who["person_id"] and r["question"] == question), {})
            if useful and answers(question, answer):
                known = any(m["key"] == f"rule:{entry['id']}:advice" for m in run.state.recall(run.id, "business", who["person_id"]))
                run.state.remember(run.id, "business", who["person_id"], f"rule:{entry['id']}:advice", answer, f"person:{who['person_id']} {entry['id']} ({question[:80]})", run.vtime)
                new += [] if known or who in owners else [f"{who['person_id']} on \"{question}\": {answer}"]
            if not entry.get("unknown"):
                break
    run.state.put(run.id, f"advice:{topic}", run.day)
    return new


async def first_round(run) -> list[dict]:
    """What must be known before an order is placed and the briefing left open, asked while the event itself is worked on. They do not give way to later events."""
    d = Discovery(run, await owner_people(run))
    d.until, d.patient = time.monotonic() + FIRST_S, True
    await d.first(only_needed=True)
    return d.log


async def briefing(run) -> None:
    """Before start_session is answered: the rule each colleague of the owner holds, side by side, because the briefing ends with our answer. The owner is asked at the first event."""
    d = Discovery(run, await owner_people(run))
    d.until, d.patient = time.monotonic() + FIRST_S, True
    asked = [(p, their_work(p)[0]) for p in d.people if their_work(p) and their_work(p) != FIRST[-1][1]]
    got = await asyncio.gather(*(d.ask(p, q) for p, q in asked), return_exceptions=True)
    for e in got:
        if isinstance(e, BaseException):
            raise e


def note_channel(run, said: str) -> None:
    """Keeps the team chat channel the owner's side names, wherever they say it: an answer, a page, a change, a message. One that works is not given up for it."""
    found, unknown, now = channel_in(said), run.state.get(run.id, "chat_unknown") or [], run.state.get(run.id, "approval_channel")
    if found and found not in unknown and found != now and not run.state.get(run.id, "chat_channel") and (not now or now in unknown or "approv" in found):
        run.state.put(run.id, "approval_channel", found)
        run.trace("lead", {"type": "channel_named", "channel": found}, policy.ACT, "-", "the owner's side named this channel of the team chat", "done")


CHANNEL_QUESTION = "What is the name of the team chat channel where you take requests for approval?"


def channel_in(said: str) -> str | None:
    said = said.lower()
    channel = re.search(r"#([a-z][a-z0-9-]+)", said) or re.search(r"[`'\"]([a-z][a-z0-9-]+)[`'\"] channel\b|\bchannel:? [`'\"]([a-z][a-z0-9-]+)[`'\"]|\b([a-z0-9]+(?:-[a-z0-9]+)+) channel\b", said)
    return next(x for x in channel.groups() if x) if channel else None


async def ask_for_channel(run) -> str | None:
    """The team chat takes only names it knows and lists none. The owner is asked for the one that takes approvals, once a day."""
    d = Discovery(run, [p for p in await owner_people(run) if p["person_id"] == run.state.get(run.id, "owner_persona")])
    for person in d.people:
        answer, _useful = await d.ask(person, CHANNEL_QUESTION)
        m = re.search(r"[`'\"]([a-z][a-z0-9-]+)[`'\"]|^\W*([a-z][a-z0-9-]+)\W*$|\b([a-z0-9]+(?:-[a-z0-9]+)*-approvals?)\b", answer.lower())
        found = channel_in(answer) or (next(x for x in m.groups() if x) if m else None)
        if found and found not in (run.state.get(run.id, "chat_unknown") or []):
            run.state.put(run.id, "approval_channel", found)
            return found
    return None


# ---- the owner's policy pages -------------------------------------------------------------------------------
PAGE = "policy page"
PART_CHARS = 9000  # what fits in the lead's context beside its instructions
_ABOUT_A_PAGE = {"id", "page_id", "slug", "title", "name", "updated", "updated_at", "last_updated", "date", "version", "status", "ok"}


def _page_text(data) -> str:
    """All words of a page, whatever its fields are called."""
    if isinstance(data, str):
        return data.strip()
    if isinstance(data, list):
        return "\n".join(x for x in map(_page_text, data) if x)
    if isinstance(data, dict):
        return "\n".join(x for x in (_page_text(v) for k, v in data.items() if k not in _ABOUT_A_PAGE) if x)
    return ""


def _listed(data) -> list[dict]:
    """The pages of a list: records with an id, or bare ids."""
    out = [{"id": str(pick(d, "page_id", "id", "slug")), "title": str(pick(d, "title", "name", default="")),
            "updated": str(pick(d, "last_updated", "updated_at", "updated", "date", "version", default=""))} for d in dicts(data) if pick(d, "page_id", "id", "slug")]
    bare = [x for d in dicts(data) for v in d.values() if isinstance(v, list) for x in v] + (data if isinstance(data, list) else [])
    return out + [{"id": x, "title": "", "updated": ""} for x in bare if isinstance(x, str)]


async def read_pages(run, again: bool = False) -> None:
    """The owner's policy pages: at the start, then once per virtual day and after a change of the owner. What is new waits in `unread_rules`
    until the lead has read it, and nothing is sent before. A page that cannot be read now is tried at the next event."""
    if not (run.world.has("list_pages") and run.world.has("read_page")):
        return
    state, open_since = run.state, run.state.get(run.id, "pages_open")
    if state.get(run.id, "pages_day") == run.day and not again and not open_since:
        return
    known, failed = state.get(run.id, "pages") or {}, []

    def not_read(page, e):
        run.trace("lead", {"type": "read_policy", "page": page}, policy.ACT, "-", str(e), "failed")
        failed.extend([page] if isinstance(e, WorldUnavailable) else [])
    try:
        pages = _listed(await run.world.read("list_pages"))
    except (WorldUnavailable, WorldRefused, Unbound) as e:
        not_read("(the list)", e)
        pages = []
    brief = json.loads(run.ctx.session["request"]).get("owner_brief_id")
    if brief and brief not in [p["id"] for p in pages] and known.get(brief) != "refused":
        pages.append({"id": str(brief), "title": "the owner's brief", "updated": ""})  # start_session names it; the list may not
    pages = [p for p in pages if again or not p["updated"] or (known.get(p["id"]) or {}).get("updated") != p["updated"]]
    got = await asyncio.gather(*(run.world.read("read_page", page=p["id"]) for p in pages), return_exceptions=True)  # one after the other took 8 s
    for p, page in zip(pages, got):
        try:
            if isinstance(page, BaseException):
                raise page
            text = _page_text(page)
        except (WorldUnavailable, WorldRefused, Unbound) as e:
            not_read(p["id"], e)
            if p["id"] == brief and not isinstance(e, WorldUnavailable):
                known[p["id"]] = "refused"
            continue
        digest = hashlib.sha256(text.encode()).hexdigest()[:12]
        if text and (known.get(p["id"]) or {}).get("digest") != digest:
            source = f"{PAGE}:{p['id']}" + (f" (updated {p['updated']})" if p["updated"] else "")
            new = state.remember(run.id, "business", "policy", f"page:{p['id']}", {"title": p["title"], "updated": p["updated"], "text": text}, source, run.vtime)
            state.replace_rules(run.id, f"rule:page-{p['id']}#", new)
            run.trace("lead", {"type": "read_policy", "page": p["id"], "title": p["title"], "updated": p["updated"], "text": text}, policy.ACT, "-",
                      "a new version of the page" if p["id"] in known else "first reading", "done")
            waiting = [w for w in state.get(run.id, "unread_rules") or [] if not w["id"].startswith(f"page-{p['id']}#")]
            state.put(run.id, "unread_rules", waiting + [
                {"id": f"page-{p['id']}#{n}-{digest}", "person": "policy", "kind": PAGE, "question": p["title"] or p["id"], "answer": part}
                for n, part in enumerate(_parts(text), 1)])
        known[p["id"]] = {"updated": p["updated"], "digest": digest}
        state.put(run.id, "pages", known)
    state.put(run.id, "pages", known)
    state.put(run.id, "pages_day", run.day)
    state.put(run.id, "pages_open", (open_since or run.vtime) if failed else None)


def _parts(text: str) -> list[str]:
    parts = [""]
    for line in [x[i:i + PART_CHARS] for x in text.split("\n") for i in range(0, max(len(x), 1), PART_CHARS)]:
        if len(parts[-1]) + len(line) >= PART_CHARS:
            parts.append("")
        parts[-1] += line + "\n"
    return [p.strip() for p in parts if p.strip()]


def hands_off_missing(rules: list[str]) -> bool:
    """Whether the owner's rules say: decline a capability we do not have, and hand the prospect over."""
    return any(re.search(r"\bcapabilit\w+", r, re.I) and re.search(r"\bhand(ed|s)?[ -]?(it |them |that )?(off|over)\b", r, re.I) for r in rules)


async def ask_free_size(run) -> int | None:
    """The smallest company that gets a free pilot: the world's CRM wants it with every price change. Asked like any other question, once a day."""
    question, d = "What is the smallest company size (number of people) that may get a free pilot?", Discovery(run, await owner_people(run))
    for person in d.people:
        answer, useful = await d.ask(person, question)
        found = re.finditer(r"\b(\d{1,5})\b(?=[ -]?(?:people|person|employees|staff|engineers|or more))|(?:at least|minimum(?: of| is)?) (\d{1,5})\b", answer)
        said = {int(m[1] or m[2]) for m in found}
        if useful and len(said) == 1:
            run.state.remember(run.id, "business", person["person_id"], "rule:free-size", answer, f"person:{person['person_id']} ({question[:80]})", run.vtime)
            return said.pop()
    return None


_EVERYBODY = re.compile(r"\b(opt(s|ed)?[ -]?out|unsubscribe\w*|asked|anyone|anybody|people|persons?|prospects?|leads?|customers?|weekends?|again)\b", re.I)
_GAP = re.compile(r"\b(?:at least|minimum(?: of)?|wait|every)\s+(\w+)\s+(?:business|working)\s+days?\b", re.I)
_MOST = re.compile(r"\b(?:at most|no more than|maximum(?: of)?|max\.?|up to)\s+(\w+)\s+(?:\w+\s+)?(?:messages|e-?mails|mails|contacts|touches)\b", re.I)


def _page_rules(run, page: dict, kept: str) -> int:
    """What a model left out of a page: every sentence that states a rule is kept whole, and the limits code can read are set, only ever stricter."""
    n, limits = 0, run.state.get(run.id, "found_limits") or {}
    number = lambda w: next((k for k, v in _WORDS.items() if v == w.lower()), int(w) if w.isdigit() else None)  # noqa: E731
    for s in re.split(r"(?<=[.!?])\s+|\n+", page["answer"]):
        s = s.strip(" \t-*#|")
        for pattern, ours, stricter in ((_GAP, "gap", max), (_MOST, "max", min)):
            m = pattern.search(s) if ours == "max" or re.search(r"follow|between|message|mail|contact", s, re.I) else None
            if m and number(m[1]):
                limits[ours] = stricter(number(m[1]), limits.get(ours) or number(m[1]))
        if len(s) > 12 and s not in kept and re.search(r"\b(never|must|only|at least|at most|no|not|needs?|requires?)\b", s, re.I):
            n += 1
            run.state.remember(run.id, "business", "policy", f"rule:{page['id']}:code-{n}", s, f"{PAGE}:{page['id'][5:].split('#')[0]} ({page['question'][:80]})", run.vtime)
    run.state.put(run.id, "found_limits", limits)
    return n


def listed(run, person_id: str) -> bool:
    """Whether the world's view lists this person. Nobody else is asked anything, whatever page or answer names them."""
    return any(p["person_id"] == person_id for p in personas_in(run.seen()))


async def owner_people(run) -> list[dict]:
    """The people of the owner's side: those in `view` who are not in the market."""
    view = await run.view()
    market = {p["person_id"] for p in run.state.prospects(run.id)} | {
        p["email"] for p in run.state.prospects(run.id) if p["email"]}
    out = []
    raw = {str(pick(d, "person_id", "persona_id", "id")): d for d in dicts(view)}
    for p in personas_in(view):
        if p["person_id"] in market or p["email"] in market or str(p["role"] or "").lower().startswith("prospect"):
            continue
        out.append({**p, "suggested": (raw.get(p["person_id"]) or {}).get("suggested_questions")})
    out.sort(key=lambda p: "owner" not in f"{p['role']} {p['name']}".lower())
    return out


def _names_somebody(text: str) -> bool:
    """Whether a page's "do not contact" is about somebody by name, and not about everybody who opted out, for one."""
    return any(re.search(r"\b(never|not|don['’]?t|avoid|exclude)\b.{0,20}\b(contact|write|e-?mail|approach|touch)|\b(avoid|exclude)\b", s, re.I) and not _EVERYBODY.search(s)
               for s in re.split(r"(?<=[.!?])\s+|\n+", text))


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
            and not any(n.strip().lower() in a["answer"].lower() for n in out.get("never_contact") or [] if n.strip())
            and (a.get("kind") != PAGE or _names_somebody(a["answer"]))]
        return f"no name taken from {', '.join(lost)}" if lost else None

    def unread(a):
        return a.get("kind") in (None, "owner.changed") and re.search(
            r"\b(never|must|only|at least|at most|no|not|needs?|requires?)\b", a["answer"], re.I)

    out = await run.ask_agent("lead", {
        "answers": [{"id": a["id"], "person": a["person"], "question": a["question"], "answer": a["answer"]}
                    for a in answers]}, key, complete)
    kept, found, topics = 0, set(), {}
    for r in out.get("rules") or []:
        a = source_of(r)
        if not a:
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", r["topic"].lower())[:40]
        # Two rules under one topic are two rules. In run 01a2b0f5 all twelve of a page got the same topic, each replaced the one before, and only the last was in force.
        if topics.setdefault((a["id"], slug), same(r["quote"])) != same(r["quote"]):
            slug += "-" + hashlib.sha256(same(r["quote"]).encode()).hexdigest()[:8]
        run.state.remember(run.id, "business", a["person"], f"rule:{a['id']}:{slug}", r["quote"].strip(),
                           f"{a.get('kind', 'person')}:{a['person']} {a['id']} ({a['question'][:80]})", run.vtime)
        kept += 1
        found.add(a["id"])
    for a in answers:  # an answer that reads like a rule but was left out is kept whole
        if a["id"] not in found and unread(a):
            run.state.remember(run.id, "business", a["person"], f"rule:{a['id']}:whole", a["answer"],
                               f"person:{a['person']} {a['id']} ({a['question'][:80]})", run.vtime)
            kept += 1
        if a.get("kind") == PAGE:
            kept += _page_rules(run, a, " ".join(r["quote"] for r in out.get("rules") or [] if source_of(r) is a))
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
    note_channel(run, said)
    run.trace("lead", {"type": "learn_rules", "kept": kept, "never_contact": run.never_contact(),
                       "limits": run.limits()}, policy.ACT, "-", "rules stored with their source", "done")
    return kept


_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 10: "ten"}

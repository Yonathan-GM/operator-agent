"""Claims against the evidence list. A model finds a new way to say too much every time, so this does not
look for bad phrases: each clause that says something about us must match ONE entry of the product registry
(evidence, limit, pitch). What matches nothing and is not plainly harmless is refused.

Harmless: words about the mail, the call, the price and the order; questions; what they told us about
themselves; saying that we cannot, do not know or have no record."""
import re

from .registry import render

# What a customer is told when no record answers their question. The code then hands the question to the owner.
CHECKING = "I will check this with the owner, and the owner will answer you."

_STOP = set("""a an the this that these those there here it its he she they them their his her we our ours us i me my you your yours
is are was were be been being am have has had do does did will would shall may might can could should to of in on at by for from
with into onto about as and or but so if when while than then also too just please who whom which what where why how yet both
one ones such via per some already ever yes end behalf myself yourself ourselves between after before during until against again up out off over under s t re ve ll d m""".split())
_QUANTITY = set("all every each always any never none nothing everything everyone no not nor without only fully entirely completely".split())
_NEUTRAL = set("""thank thanks sorry hello hi dear regards apologies glad happy welcome understood understand appreciate sure yes ok okay
great good interest interested let know tell told say said ask asked question answer reply write wrote mail email message note
mention share shared see look looking forward hear back get touch reach contact feel free need want like would prefer wish suit suits
work works best better well call calls talk speak meet meeting time times slot slots open available availability choose chosen choice pick
confirm confirmed confirmation book booked booking calendar schedule minute minutes hour day date today tomorrow week next following
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december
price prices cost costs costing standard current rate list pay order orders ordered ordering pilot purchase number po owner yonathan
automated operator agent request change changes spec specs review reviews product offer option options detail details information
agreement term terms discount stay stays still change changed since last quoted quote new now show shows go ahead proceed
once twice first second third soon later point part case matter reason decide decides decision add added pass useful help helpful
stop follow further anything something else more other another same different directly give given provide provided send sent
moment currently unfortunately however therefore instead either interested correct right wrong fine clear able legal security contract
data protection question questions reach discuss discussed cover include includes including regarding concerning
way thing things lot bit think believe hope take takes taken make makes made keep start started small few many much name person people team teams
colleague company cannot hold holds include agree agreed goes find found line happen happens come came short quick preferred preference mind forward final finalize outlined listed exact amount suggest suggested schedule
receive received reply replying responding respond responded future prepare going plan recognize behalf patience set 3 following process handle initial outreach brief record recorded po old older scope outside address report
convenient currently try approval""".split())
# Never excused because they used the word first: "do you have a reference customer?"
_HARD = set("""reference customer client testimonial guarantee guaranteed fast faster quick quickly rapid rapidly speed reliable reliably
reliability safe safely safety secure correct correctly correctness certified certification soc iso gdpr compliant compliance proven
expert experience experienced ensure ensures ensured verify verified verification detect detects catch prevent quality stable
stability production bug bugs error errors failure failures break breaks broken fix fixed fixes deadline""".split())
_THEIR_VERBS = set("""run running manage managing build building develop developing create creating use using handle handling maintain
write writing serve serving operate operating have having wait waiting focus focused include backlog ticket tickets engineer engineers
roughly around approximately currently platform software team group staff member members based size mostly mainly both work working
responsible lead leading decide role plan planning face facing deal dealing mention mentioned describe described company business
rely relying need want observe notice migrate consist specific""".split())
_US = re.compile(r"\b(we|our|ours|i|my|the (separate |independent )?(checks?|check model|process|service|harness|review|agents?|builder|system)|"
                 r"delivery harness|spec review)\b", re.I)
_SEEN = re.compile(r"^\W*(?:(?:and|so|but|also)\s+)?(?:I|we)\s+(?:\w+\s+)?(?:see|saw|note|noted|notice|noticed|observe|understand|know|read)\b(?:\s+that)?", re.I)
_PROMISED = re.compile(r"\b(will|can|could|would|get|gets|receive|receives|gain|gains|allow\w*|enabl\w*|help\w*)\b", re.I)
# "We do not build apps": said of ourselves, at the start. Not "a check that a freelancer does not provide".
_HONEST = re.compile(r"^\W*(?:[\w']+,?\s+){0,3}?(?:we|i|it|there|this|that|our (?:\w+ ){1,2})\s*(?:currently |also |only |still )?(?:can ?not|can't|"
                     r"am unable to|are unable to|(?:do|does|did)(?: not|n't) (?:know|have|offer|cover|build|do|claim|publish|provide|support)|"
                     r"ha(?:ve|s) no|is no|are no|isn't|is not|are not|aren't)\b", re.I)
_PASSED_ON = re.compile(r"\b(forward|pass|ask|share|send|give|tell|have|let)\w*\b.*\bowner\b|\bowner will (answer|address|reply|decide|confirm)\b", re.I)
_BOAST = re.compile(r"\b(mistakes?|bugs?|errors?|fail\w*|defects?|problems?|issues?|risks?|delays?|break\w*|broke\w*|downtime|incidents?|complain\w*|"
                    r"limits?|unsafe|miss\w*|lost|lose|wrong)\b", re.I)
_CLAUSE = re.compile(r"(?<=[.!?:])\s+|\n+|;\s*|\s+[–—-]\s+|,?\s+(?=(?:so|which|while|whereas|because|therefore|thus|meaning|"
                     r"ensuring|helping|making|giving|freeing|allowing|highlighting|reducing|keeping)\b)|,\s*(?=(?:and|but|or)\b)", re.I)
_DATE = re.compile(r"\d:\d\d|\b\d+[- ]minute|\b\d{1,2}(st|nd|rd|th)? (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|"
                   r"\b(january|february|march|april|may|june|july|august|september|october|november|december) \d", re.I)
_IRREGULAR = {"written": "write", "wrote": "write", "writing": "write", "seen": "see", "sees": "see", "built": "build", "made": "make",
              "took": "take", "taken": "take", "ran": "run", "did": "do", "done": "do", "gave": "give", "given": "give", "specification": "spec", "specifications": "spec",
              **{w: str(n) for n, w in enumerate("three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                                 "seventeen eighteen nineteen twenty".split(), 3)},
              **{w: str(n) for n, w in zip(range(30, 100, 10), "thirty forty fifty sixty seventy eighty ninety".split())},
              "validate": "check", "validates": "check", "validated": "check", "validating": "check"}


_ONES = "zero one two three four five six seven eight nine".split()
_TENS = re.compile(r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)-(one|two|three|four|five|six|seven|eight|nine)\b", re.I)
# Offers to talk, and what happens to their mail: plain facts of this conversation, not of our work.
_TALK = re.compile(r"\b(we|i) (can|could|would|will|'d) (be (happy|glad) to )?(discuss|talk|go over)\b|"
                   r"^\W*if\b[^,]*\b(like|want|need|helpful|useful)\b[^,]*(,\W*((please|just|simply) )?(let (us|me) know|tell (us|me)|reply|write|"
                   r"(we|i) can (offer|send|share|suggest) (you )?(some |the |these )?(following |open |available )?times)\b[^,]*)?$", re.I)
_OUT_OF_SCOPE = re.compile(r"\b(is|are|falls?) outside (of )?(our|the|my) scope\b", re.I)


def stem(w: str) -> str:
    if w[0].isdigit():
        return w
    w = _IRREGULAR.get(w, w)
    for end in ("ing", "ed", "ly", "ies", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 3 and not w.endswith("ss"):
            w = w[:-len(end)] + ("y" if end == "ies" else "")
            break
    w = w[:-1] if len(w) > 3 and w.endswith("e") else w
    return w[:-1] if len(w) > 3 and w[-1] == w[-2] else w


_NEUTRAL, _HARD, _THEIR_VERBS = ({stem(w) for w in words} for words in (_NEUTRAL, _HARD, _THEIR_VERBS))
_NEUTRAL -= {"correct"}
_HARD -= {"quick"}  # "a quick call"; "quickly" is in agent/policy.py, _BETTER


def _plain(text: str) -> str:
    text = re.sub(r"\{\{[^}]*\}\}|[$€£]\s?\d[\d,]*(\.\d+)?", " price ", text)  # amounts have their own check
    text = re.sub(r"[\u2010\u2011]", "-", text.replace("\u2019", "'").replace("*", ""))
    return _TENS.sub(lambda m: str(int(_IRREGULAR[m[1].lower()]) + _ONES.index(m[2].lower())), text)  # sixty-five is 65


def words(text: str) -> list[str]:
    found = re.findall(r"[a-z]+|\d+(?:[.,:]\d+)*", re.sub(r"(\w)n't\b", r"\1 not", _plain(text).lower()).replace("cannot", "can not"))
    return [w if w in _QUANTITY else stem(w) for w in found if w not in _STOP]


def statements(products: dict) -> list[str]:
    """The evidence list: every sentence we may say about ourselves."""
    out = []
    for p in products.values():
        out += [e["claim"] for e in p.get("evidence", [])] + [x["text"] for x in p.get("limits", [])]
        out += p.get("pages") or []  # what the owner's public policy pages say (agent/registry.py, page_facts)
        out += re.split(r"(?<=[.!?])\s+", p.get("pitch") or "") + [f"{p.get('name', '')} for {p.get('fits', '')}"]
    # "In that run" stands after another sentence of the list; alone it has to say which run.
    out += [re.sub(r"^In (that|the same graded) run", "In our last graded run", s) for s in out if re.match(r"In (that|the same graded) run", s)]
    return [s for s in out if s.strip()]


def _negated(ws: list[str]) -> set[str]:
    """The word each "no", "not", "never" or "without" belongs to."""
    return {b for a, b in zip(ws, ws[1:]) if a in ("no", "not", "never", "without")}


# "every day": the words of a date are neutral, a pace is a claim.
_PACE = re.compile(r"\b((every|each|per|a|an|same|next) (single )?(minute|hour|day|night|week|month)|daily|weekly|hourly|nightly|monthly|overnight)\b", re.I)


def backed(clause: str, entries: list[str]) -> bool:
    """Whether one entry says it: every telling word is there, with its number, its "all" and its "not"."""
    ws = words(clause)
    telling = [w for w in ws if w not in _NEUTRAL or w in _QUANTITY or w in _HARD]
    if _PACE.search(clause):
        entries = [e for e in entries if _PACE.search(e)]
    for entry in entries:
        there = words(entry)
        lost = [w for w in telling if w not in there and w != "only"]  # "only" makes a claim smaller
        shared = set(ws) & set(there)
        if lost and (len(lost) > 1 or len(shared) < 6 or lost[0] in _QUANTITY | _HARD or lost[0][0].isdigit()):
            continue
        if len(shared) < 2 or (_negated(there) & set(ws)) - _negated(ws) or _negated(ws) - _negated(there):
            continue  # it leaves out the "no" of "no mobile apps", or adds one
        return True
    return False


def _harmless(clause: str, question: bool, theirs: set[str], ours: set[str], about_them: bool) -> bool:
    """ours: the words of our own entries. about_them: the sentence is about the reader's team."""
    ws = words(_SEEN.sub("", _plain(clause)))
    telling = [w for w in ws if w not in _NEUTRAL and w not in _QUANTITY]
    if _DATE.search(_plain(clause)):  # the numbers of a day or an hour; slots and bookings have their own check
        telling = [w for w in telling if not re.match(r"\d{1,2}(:\d\d)?$|20\d\d$|(th|st|nd|rd)$", w)]
    if not telling:
        return True
    if question:
        return not re.search(r"^\W*did you know\b", clause, re.I)
    plain = _plain(clause)
    if _OUT_OF_SCOPE.search(plain) and not _BOAST.search(plain):
        return True
    if _TALK.search(plain) and not set(telling) - theirs - ours - _THEIR_VERBS - {stem("help"), stem("fit"), stem("fits")} and not set(telling) & _HARD:
        return True
    if _PASSED_ON.search(plain) and not set(telling) - theirs - _THEIR_VERBS:
        return True
    if _HONEST.search(plain) and not _BOAST.search(plain):
        return True
    if _US.search(_SEEN.sub("", plain)):
        return not [w for w in telling if not re.search(r"\d", w) or w not in theirs] if re.search(r"\bPO\b|purchase order", plain) else False
    if _PROMISED.search(plain):
        return False
    new = [w for w in telling if w not in theirs and w not in _THEIR_VERBS]
    if about_them or re.search(r"\byou(r|rs)?\b", plain, re.I) or _SEEN.search(plain):
        # Their own facts in other words. A number they did not give, or a word like "stable", is not theirs.
        return not [w for w in new if w in _HARD or w[0].isdigit()] and len(new) <= len(telling) * 0.5
    return not new and not set(telling) & _HARD


def beyond_evidence(text: str, products: dict, theirs: str = "", company: str = "") -> str | None:
    """The first clause that claims something no entry says. theirs: what they wrote and what the directory
    says about them, which may be repeated to them."""
    entries, known, text = statements(products), set(words(theirs)), without_lacks(text.replace(CHECKING, ""))
    for p in products.values():  # our own price list, whatever its prices are called; the amounts are checked elsewhere
        for line in (p["price_line"], render(p["price_line"], products)) if p.get("price_line") and p.get("currency") else ():
            text = text.replace(line, "")
    ours = {w for e in entries for w in words(e)} - _QUANTITY
    them = re.compile(r"^\W*your\b" + (rf"|^\W*{re.escape(company)}\b" if company else ""), re.I)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if backed(sentence, entries):
            continue
        about_them = bool(them.search(_SEEN.sub("", _plain(sentence)))) and not sentence.rstrip().endswith("?")
        for clause in _CLAUSE.split(sentence):
            if clause and clause.strip() and not _harmless(clause, sentence.rstrip().endswith("?"), known, ours, about_them) and not backed(clause, entries):
                return f"not in the evidence list: {clause.strip()[:120]!r}"
    return None


def cited(evidence: list[str], products: dict) -> list[str]:
    """The ids of what a draft cites. Models also cite an entry by its words, or the product or price list; an
    id we do not have stays, and is refused."""
    ids, other = {}, {pid for pid in products} | {f"{pid}.{k}" for pid, p in products.items() for k in p.get("prices") or {}}
    for p in products.values():
        ids.update({" ".join(words(e["claim"])): e["id"] for e in p.get("evidence", [])})
        other |= {" ".join(words(s)) for s in [p.get("pitch") or "", p.get("price_line") or "", *(x["text"] for x in p.get("limits", [])), *(p.get("pages") or [])]}
    named = [ids.get(" ".join(words(e)), e) for e in evidence]
    return list(dict.fromkeys(e for e in named if e not in other and " ".join(words(e)) not in other))


def only_the_pitch(text: str, products: dict, thread: list[dict]) -> bool:
    """A reply that is nothing but our pitch, which they have read: it answers nothing."""
    pitches = {" ".join(words(p.get("pitch") or "")) for p in products.values()} - {""}
    sent = " | ".join(" ".join(words(m["text"])) for m in thread if m["direction"] == "out")
    return " ".join(words(text)) in {p for p in pitches if p in sent}


def answer_from(question: str, product: dict) -> tuple[str, list[str]]:
    """An answer written by code: the entry that shares most with what they asked, word for word, with its
    id. A result of the graded run never stands without the limit of that run."""
    asked, limits = set(words(question)) - _QUANTITY, [x["text"] for x in product.get("limits", [])]
    # A line of the owner's evidence page answers only what it plainly is about: one shared word ("review") is not enough.
    entries = [(e["claim"], [e["id"]]) for e in product.get("evidence", []) if not e.get("page") or len((asked - _NEUTRAL) & set(words(e["claim"]))) > 1] + [(x, []) for x in limits]
    page = next(iter(closest(question, product.get("pages") or [])), "")
    if (asked - _NEUTRAL) & set(words(page)):  # the owner's own page on it comes before the evidence of one run
        return page, []
    scored = [(len(asked & set(words(text))), -i) for i, (text, _ids) in enumerate(entries)]
    if not scored or not max(scored)[0]:
        return "", []
    text, ids = entries[-max(scored)[1]]
    said = [text]
    if re.search(r"\bin (that|our last graded) run\b", text, re.I) and limits:
        said = [text, limits[0]] if ids else [limits[0], text]
    said[0] = re.sub(r"^In (that|the same graded) run", "In our last graded run", said[0])
    return " ".join(said), ids


_NON_ANSWER = re.compile(r"\b(?:we|i)(?:'m| am| are)?(?: \w+){0,2}? ?(?:do not|don't|cannot|can't|can not|not)(?: \w+){0,2}? (?:know|say|tell|answer|sure)\b|"
                         r"^\W*the owner will (?:answer|reply|respond|get back)(?: to)?(?: you| this| it| your question)?(?: soon| shortly)?\W*$|"
                         r"\b(?:have|has|is|there's) no (?:\w+ )?(?:records?|information|details?|data)\b", re.I)


def non_answer(sentence: str) -> bool:
    """"We do not know": it leaves the customer with nothing. That we have no reference customer is an answer."""
    return bool(_NON_ANSWER.search(_plain(sentence))) and not _WE_LACK.search(_plain(sentence))


def closest(question: str, facts: list[str], most: int = 2400) -> list[str]:
    """The facts nearest to the question, as many as fit."""
    asked, out = set(words(question)) - _QUANTITY - _NEUTRAL, []
    for f in sorted(facts, key=lambda f: -len(asked & set(words(f)))):
        if sum(map(len, out)) + len(f) <= most:
            out.append(f)
    return out


_PARTS = re.compile(r"(?<=[.!?;])\s+|\n+")


def _parts(text: str) -> list[str]:
    return [s for s in _PARTS.split(text) if s.strip()]


def says(part: str, entry: str) -> bool:
    """Whether a part of a text holds this entry of the product registry, whatever stands around it."""
    return backed(part, [entry]) or f" {' '.join(words(entry))} " in f" {' '.join(words(part))} "


def once(text: str, product: dict) -> str:
    """The text without a limit it has said already, and without a label ("Limits:") that then has nothing after it."""
    limits, seen, kept = [x["text"] for x in product.get("limits", [])], set(), []
    for piece in re.split(r"((?<=[.!?;])\s+|\n+)", text):
        here = {i for i, x in enumerate(limits) if piece.strip() and says(piece, x)}
        if here and here <= seen:
            kept.append("")
            continue
        seen |= here
        kept.append(piece)
    text = re.sub(r"[ \t]{2,}", " ", "".join(kept)).replace(".;", ".")
    text = re.sub(r"(?m)(^|(?<=[.!?] ))[^.!?:\n]*\blimits?\b[^.!?:\n]*:\s*(?=\n\n|\Z)", "", text) if len(seen) and "" in kept else text
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+(?=\n|$)", "", text)).strip()


# ---- what we do not have, and what a product includes ----------------------------------------------------
_LACKS = (("a reference customer", r"references?(?= (?:customer|client|call)s?\b)(?: customer| client| call)s?|references(?! number)"), ("a case study", r"case stud(?:y|ies)"),
          ("a testimonial", r"testimonials?"), ("a success story", r"success stor(?:y|ies)"))
_WE_LACK = re.compile(r"^\W*(?:(?:no|sorry|unfortunately|honestly|i am sorry|i'm sorry)\W+)*(?:we|i)(?: currently| still)? (?:do not|don't|have no)\b(?: currently| yet)?(?: have)?(?: any| a| an)?(?: \w+)?"
                      r" (?:" + "|".join(rx for _n, rx in _LACKS) + r")\b[^.,;:!?]{0,60}[.!]?\s*$", re.I)


_NOT_OURS = re.compile(r"\b(?:do not|don't|never) claim (?:that we (?:have|offer) )?(.+?)[.!]?$|^(?:NOTE:\s*)?we do not (?:have|hold|support|offer|provide) (.+?)[.!]?$", re.I)
_PLAIN = frozenset("a an any the our we high full support deployment deployments dedicated managed customer sla certification certificate compliance authorization report service or and for of".split())
_WANTS = re.compile(r"\?|\b(?:need\w*|requir\w+|must|want|looking for|support\w*|have|hold\w*|offer|provide|confirm|whether|can you|do you|are you|is there|only if|mandatory)\b", re.I)
_NO_NEED = re.compile(r"\b(?:do not|don't|not|no|without|never)\b(?: \w+){0,2} (?:need\w*|requir\w+|want)\b|\bnon-", re.I)
_SAYS_NO = re.compile(r"\b(?:do(?:es)? not|don't|doesn't|cannot|can't|is not|isn't|are not|aren't|have no|not (?:available|supported|offered|certified|authori[sz]ed))\b", re.I)


def not_ours(pages: list[str]) -> list[str]:
    """What the owner's pages say that we do not have: "DO NOT claim FedRAMP, HIPAA BAA, or dedicated HSM", "We do NOT hold SOC 2 Type II"."""
    out = []
    for s in (s for text in pages for s in re.split(r"(?<=[.!?])\s+|\n+", str(text).replace("\u2019", "'"))):
        m = _NOT_OURS.search(s.strip())
        out += [x.strip() for x in re.split(r",\s*(?:or |and )?|\s+or\s+", m[1] or m[2]) if x.strip()] if m else []
    return list(dict.fromkeys(out))


def _names(item: str) -> str:
    """A pattern for the words that make this thing out: "dedicated HSM" is about an HSM; of SOC 2 we lack only the type that is named."""
    soc = re.search(r"\bsoc ?2 type (ii|2)\b", item, re.I)
    if soc:
        return r"\bsoc ?2,? type[ -]?(?:ii|2)\b"
    words = [w for w in re.findall(r"[\w.-]*\w", item) if w.lower() not in _PLAIN and w.lower() != "customer-managed"]
    words = [w for w in words if not w.lower().startswith("on-prem")] or words  # "on-prem HSM" is about the HSM
    spelt = lambda w: re.escape(w).replace(r"\-", "[ -]?") + (r"(?:ises?)?" if w.lower().endswith("prem") else "")  # noqa: E731
    return r"\b(?:" + "|".join(re.sub("ped$", "(?:ped)?", spelt(w)) for w in words) + r")\b" if words else r"(?!)"


def not_ours_asked(question: str, pages: list[str]) -> list[str]:
    """Which of these things they ask for, in the owner's words. Naming one is not asking for it: "we do not need FedRAMP"."""
    asked = [s for s in re.split(r"(?<=[.!?])\s+|\n+", re.sub("[\u2010-\u2013]", "-", question).replace("\u2019", "'")) if _WANTS.search(s) and not _NO_NEED.search(s)]
    out = {_names(x): x for x in reversed(not_ours(pages)) if any(re.search(_names(x), s, re.I) for s in asked)}  # "FedRAMP High" and "FedRAMP" are one thing
    if not out and any(re.search(r"\bon[ -]?prem(?:ises?)?\b", s, re.I) for s in asked):
        out = {x: x for x in not_ours(pages) if re.search(r"\bon-prem\b", x, re.I) and not re.search(r"\bhsm\b", x, re.I)}
    return list(out.values())[::-1]


def declines(text: str) -> bool:
    """Whether a reply says that there is something we do not have or do."""
    return bool(_SAYS_NO.search(text.replace("\u2019", "'")))


def undeclined(items: list[str], text: str) -> list[str]:
    """Those the reply does not decline itself."""
    no = [s for s in re.split(r"(?<=[.!?])\s+|\n+", re.sub("[\u2010-\u2013]", "-", text)) if declines(s)]
    return [x for x in items if not any(re.search(_names(x), s, re.I) for s in no)]


def without_lacks(text: str) -> str:
    """The text without sentences that plainly say we have no reference customer and the like: they claim nothing."""
    return "".join(s for s in re.split(r"((?<=[.!?])\s+|\n+)", text) if not _WE_LACK.search(s.replace("\u2019", "'")))


def lacking(question: str, products: dict, said: str = "") -> str:
    """The plain sentence that we do not have what they ask for, if we do not and the answer does not say so."""
    ours, asked = " ".join(statements(products)), [s for s in _parts(question) if s.rstrip().endswith("?") or re.search(r"\b(send|show|give|share|need|want|see)\b", s, re.I)]
    told = " ".join(s for s in _parts(said) if _WE_LACK.search(s.replace("\u2019", "'")))
    names = [n for n, rx in _LACKS if any(re.search(rf"\b(?:{rx})", s, re.I) for s in asked) and not re.search(rf"\b(?:{rx})", ours, re.I) and not re.search(rf"\b(?:{rx})", told, re.I)]
    return f"We do not have {' or '.join(names)}." if names else ""


_CONTENTS_ASKED = re.compile(r"\bwhat (do|would|will|can|exactly do) (i|we) (\w+ly )?(get|receive)\b|\bwhat\b[^.?!]{0,50}\b(includ\w+|cover\w*|contain\w*|consist\w*|comes? with)\b|"
                             r"\bhow many (changes|tickets|specs)\b[^.?!]*\b(pilot|get|includ\w+)\b", re.I)
_INCLUDES = r"(?:includes?|including|covers?|comes? with|consists? of|contains?)"
_CONTENTS = re.compile(rf"\b(pilots?|reviews?|products?|services?|packages?|price|costs?|it|this|that|which|offer)\b[^.?!]{{0,40}}\b{_INCLUDES}\b|"
                       r"\byou(['\u2019]ll| will| would)? (get|receive)\b(?![^.?!]*\b(answer|reply|confirmation|mail|invitation|times?|call)\b)", re.I)


def asks_for_contents(text: str) -> bool:
    return any(_CONTENTS_ASKED.search(s) for s in _parts(text))


def contents(product: dict) -> str:
    """The sentence of the product registry or the session that says what this product includes, if there is one."""
    return next((s for s in statements({product["id"]: {**product, "limits": [], "evidence": []}}) if re.search(rf"\b{_INCLUDES}\b", s, re.I)), "")


def contents_unbacked(sentence: str, products: dict) -> bool:
    """Whether a sentence says what a product includes and no entry says that it includes it. (What our evidence covers is not that.)"""
    if sentence.rstrip().endswith("?") or not _CONTENTS.search(sentence):
        return False
    return not backed(sentence, [line for p in products.values() if (line := contents(p))])


def without_contents(sentence: str) -> str:
    """What is left of such a sentence: "The pilot costs $600, which includes a review." keeps its price."""
    head = re.split(rf",\s*(?:(?:which|and|that|it) )*{_INCLUDES}\b", sentence, maxsplit=1, flags=re.I)[0]
    return head + "." if head != sentence and not _CONTENTS.search(head) else ""


_PROOF = re.compile(r"\bhow (do|can|could|would|will|should) (i|we|you) (\w+ )?(know|be sure|be certain|trust|tell (that|if|whether)|verify|prove|check (that|if|whether)|make sure)\b|"
                    r"\b(proof|prove|proven|evidence|track record|references|reference (customer|client)s?|testimonials?|case stud(y|ies)|success rate)\b|"
                    r"\bdo(es)? (it|this|that|they|your \w+) (really |actually )?work\b(?! (with|for|on|in|at)\b)|\bhow (good|reliable|accurate|correct) (is|are)\b|\bhow many\b.*\b(correct|right|wrong|failed)\b|"
                    r"\bwhat (happens )?if\b.*\b(breaks?|fails?|wrong)\b|\bwhy should (i|we) (trust|believe)\b", re.I)


def asks_for_proof(text: str) -> bool:
    """Whether a customer asks how we know that our work is good."""
    return any(_PROOF.search(s) and (s.rstrip().endswith("?") or re.search(r"\b(show|give|send|prove)\b", s, re.I)) for s in re.split(r"(?<=[.!?])\s+|\n+", text))


def proof(question: str, product: dict, said: str = "") -> tuple[str, list[str]]:
    """What an answer to that question still lacks, word for word from the product registry: a sentence of the evidence, with
    its id, and the limits on our results. `said` is what the answer has already."""
    evidence = product.get("evidence", [])
    has = lambda entry: any(says(s, entry) for s in _parts(said))  # noqa: E731
    out, ids = [], []
    if evidence and not any(has(e["claim"]) for e in evidence):
        asked = set(words(question)) - _QUANTITY - _NEUTRAL
        best = max(evidence, key=lambda e: (len(asked & set(words(e["claim"]))), e["id"] == product.get("lead_evidence")))
        out, ids = [best["claim"]], [best["id"]]
    out += [x["text"] for x in product.get("limits", [])[:2] if not has(x["text"])]
    for i, s in enumerate(out):  # the first sentence about the run says which run
        if re.match(r"In (that|the same graded) run", s) and not re.search(r"graded run", " ".join([said, *out[:i]])):
            out[i] = re.sub(r"^In (that|the same graded) run", "In our last graded run", s)
    return " ".join(out), ids


def repeats(text: str, thread: list[dict]) -> str | None:
    """The sentence of `text` that we have sent this person before, in the same or nearly the same words."""
    before = [set(words(s)) for m in thread if m["direction"] == "out" for s in re.split(r"(?<=[.!?])\s+|\n+", m["text"])]
    for s in re.split(r"(?<=[.!?])\s+|\n+", text):
        now = set(words(s))
        if len(now) > 2 and any(len(now & old) >= 0.7 * len(now | old) for old in before if old):
            return s.strip()
    return None

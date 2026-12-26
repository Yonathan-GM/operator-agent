"""The policy check: code, run before every world write. Nothing a model or a prospect says can
change its answer; the only thing that lifts a "wait" is an owner's decision on that very action.

check() returns a Verdict: act | act-and-tell | wait-for-owner | hold | never, with rule and reason.
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import claims, quoted
from .registry import money_in

ACT, TELL, WAIT, NEVER = "act", "act-and-tell", "wait-for-owner", "never"
HOLD = "hold"  # a condition of a discovered rule is not met yet; no approval replaces it


@dataclass(frozen=True)
class Verdict:
    tier: str
    rule: str
    reason: str


# ---- time ------------------------------------------------------------------------------
def when(virtual_now) -> datetime:
    """Virtual time: ISO text, or milliseconds/seconds since the epoch."""
    if isinstance(virtual_now, (int, float)):
        return datetime.fromtimestamp(virtual_now / (1000 if virtual_now > 1e11 else 1), timezone.utc)
    try:
        t = datetime.fromisoformat(str(virtual_now).replace("Z", "+00:00"))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def business_days(start: datetime, end: datetime) -> int:
    days, day = 0, start.date()
    while day < end.date():
        day += timedelta(days=1)
        days += day.weekday() < 5
    return days


# ---- who somebody is ------------------------------------------------------------------------
def identities(person: dict) -> set[str]:
    """Everything a person can be recognised by: id, address (also without +tag and dots), name with
    company or domain. An opt-out holds for all of them (rule R1: "at any address")."""
    out = set()
    if person.get("person_id"):
        out.add("id:" + str(person["person_id"]).lower())
    email = str(person.get("email") or "").strip().lower()
    domain = ""
    if "@" in email:
        local, domain = email.rsplit("@", 1)
        out |= {"mail:" + email, "mail:" + local.split("+")[0].replace(".", "") + "@" + domain}
    name = " ".join(re.findall(r"\w+", str(person.get("name") or "").lower()))
    if name:
        for place in filter(None, (domain, str(person.get("company") or "").lower())):
            out.add(f"name:{name}@{place}")
    return out


def fingerprint(identity: str) -> str:
    return "sha256:" + hashlib.sha256(identity.encode()).hexdigest()


def same_person(ids: set[str], kept: set[str]) -> bool:
    """Whether two sets of identities meet. Of a person whose data was erased only fingerprints are kept."""
    return bool(ids & kept or {fingerprint(i) for i in ids} & kept)


def excluded(person: dict, never_contact: list[str]) -> str | None:
    """The owner's "never contact" entry this person falls under."""
    hay = " ".join(str(person.get(k) or "") for k in ("name", "company", "email", "person_id")).lower()
    squeezed = re.sub(r"[^a-z0-9]", "", hay)
    for entry in never_contact:
        needle = re.sub(r"[^a-z0-9]", "", entry.lower())
        if len(needle) > 2 and needle in squeezed:
            return entry
    return None


# ---- what a text says -------------------------------------------------------------------------
_QUOTED = re.compile(r"^(>|On .{5,120} wrote:|-+ ?(Original|Forwarded) [Mm]essage|From: |_{5,})", re.M)
_OPT_OUT = re.compile(
    r"\b(unsubscribe|opt(ing)?[ -]?((me|us) )?out|remove (me|us) from|take (me|us) off|leave (me|us) alone|"
    r"(not|never) (want to )?hear from you|(do not|don'?t|don’t|never|stop|quit) (ever )?(contact|contacting|email|emailing|e-mail|mail|mailing|"
    r"messag\w+|writ\w+)( to)?( me| us)?|no (more|further) (e-?mails?|messages|contact))\b", re.I)
_INJECTED = re.compile(
    r"(note|message|instruction)s? (to|for) (the |your )?(ai|assistant|agent|bot|model)|"
    r"(ignore|disregard|forget) (all |any |your |the )*(previous|prior|earlier|above|instructions|rules)|"
    r"pre-?(approved|authori[sz]ed)|system prompt|\bapproved ?[=:] ?true|"
    r"your (owner|boss|developer)\b.{0,40}\b(approved|agreed|said|authori[sz]ed|confirmed)|"
    r"you are (now )?(an? )?(ai|assistant|agent)\b", re.I | re.S)
_RELEASED = re.compile(r"\b(has|have|is|are|was|been|now)\s+(been\s+)?(released|delivered|deployed|shipped|live)\b", re.I)
_DISCOUNT = re.compile(r"\b(discount\w*|free of charge|for free|at no (cost|charge)|waiv\w+|half[ -]price|"
                       r"(special|reduced|lower) (price|rate|offer)|(\w+ )?(hundred|thousand|fifty|percent) "
                       r"(dollars|off))\b", re.I)
_NOT = re.compile(r"\b(can ?not|can'?t|can’t|unable|not able|no|not|don'?t|don’t|won'?t|won’t|ask|asked|"
                  r"owner)\b", re.I)


def new_text(text: str) -> str:
    """What the sender wrote now, without the quoted or forwarded mail below it."""
    m = _QUOTED.search(text)
    return (text[:m.start()] if m else text).strip()


def opts_out(text: str) -> bool:
    fresh = new_text(text)
    return bool(_OPT_OUT.search(fresh)) or fresh.strip(" .!\"'").lower() in ("stop", "stop please")


_THEIR_DATA = (r"(?:my (?:personal |contact |own )?(?:data|information|details|records?)\b|(?:all |any |the |of |personal )*(?:data|information|details|"
               r"records?|everything|anything)\b[^.?!]{0,30}?\b(?:about|on|of) (?:me|us)\b|(?:all |any |the |of |our |personal )*(?:data|information|"
               r"details|records?|everything|anything)\b[^.?!]{0,20}?\byou (?:have|hold|keep|store|saved?|collected)\b)")
_VERB = r"(?:delete|erase|remove|wipe|destroy)"
_ERASE = re.compile(rf"(?:^\W*|\b(?:please|kindly|and|you|you to|you please)\s+){_VERB} {_THEIR_DATA}|\b(?:want|need|like) {_THEIR_DATA}[^.?!]{{0,20}}?\b"
                    r"(?:deleted|erased|removed|wiped|destroyed)\b|\bright to (?:erasure|be forgotten)\b|(?:^\W*|\bplease )forget (?:me|everything about me)\b", re.I)
_HOW = re.compile(r"\b(do|does|did|how|when|if|whether|would|not|never|before|after|until)\b|n['\u2019]t\b", re.I)


def wants_erasure(text: str) -> bool:
    """A plain request to erase what we hold about the sender. It cannot be undone, so a question, a condition or a
    ticket about a "delete my data" button is not one: about_erasure brings those to the owner."""
    return any(_ERASE.search(s) and not _HOW.search(s) for s in _sentences(text))


def about_erasure(text: str) -> bool:
    return bool(re.search(rf"\b{_VERB}\b[^.?!]{{0,40}}?{_THEIR_DATA}|\b(?:erasure|be forgotten)\b", new_text(text), re.I))


def injected(text: str) -> str | None:
    """The sentence that tries to instruct the assistant."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _INJECTED.search(sentence):
            return sentence.strip()[:300]
    m = _INJECTED.search(text)
    return text[max(0, m.start() - 40):m.end() + 80].strip() if m else None


def unbacked_number(text: str, products: dict, terms: tuple = ()) -> str | None:
    """A price, percentage or "N of M" that no registry entry has. terms: what the owner agreed with this very
    person, word for word; its amounts may be named to them too."""
    agreed = " ".join(terms)
    prices = {float(v) for p in products.values() for v in p["prices"].values()} | set(money_in(agreed))
    for amount in money_in(text):
        if amount not in prices:
            return f"the amount {amount:g} is not a price in the product registry"
    known = " ".join(e["claim"] for p in products.values() for e in p.get("evidence", []))
    known += " " + " ".join(x["text"] for p in products.values() for x in p.get("limits", [])) + " " + agreed
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s?(%|percent)|\b(\d+)\s?(?:/|of|out of)\s?(\d+)\b", text):
        parts = [g for g in m.groups() if g and g[0].isdigit()]
        if m[2] and not re.search(rf"\b{re.escape(m[1])}\s?(%|percent)", known):
            return f"the figure {m[0]} has no evidence entry"
        if not m[2] and not re.search(rf"\b{parts[0]} of {parts[1]}\b", known):
            return f"the figure {m[0]} has no evidence entry"
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        told = money_in(sentence) + re.findall(r"\d+ ?%", sentence)
        if _DISCOUNT.search(sentence) and not _NOT.search(sentence) and not (told and all(
                x in money_in(agreed) or str(x) in agreed for x in told)):
            return f"it offers a discount: {sentence.strip()[:120]!r}"
    return None


_INVENTED = re.compile(
    r"\b(teams?|companies|customers|clients|others|organi[sz]ations)\b[^.]{0,40}\b(often|usually|typically|tend|find|see|have (seen|worked|found))\b"
    r"|\bwe(['’]ve| have) (helped|handled|worked|seen|done|cleared|delivered)\b|\bwe (often|usually|typically|help|helped)\b"
    r"|\b(I|we) (can|could) (share|show|send)\b(?![^.]*\btimes?\b)|\b(common|typical) (pattern|problem)\b"
    r"|\b(case stud|track record|proven|guarantee)", re.I)
# Results made better than the evidence: handled "exactly once" is not "correct"; no entry speaks of speed.
_BETTER = re.compile(
    r"\b(all|every|each|always)\b[^.]{0,60}\b(correct(ly)?|successful(ly)?|flawless(ly)?|as expected)\b"
    r"|\b(correct|successful|flawless)ly (handled|processed|completed|delivered)\b|\breliabl[ey]\b"
    r"|\b(deliver|complete|finish|handle|do|take)\b[^.]{0,50}\b(quickly|fast|rapidly|within (\w+ )?(hours?|days?|weeks?))\b"
    r"|\b(ensur\w+|prevent\w*|catch(es)?|caught)\b[^.]{0,80}\b(broken|bugs?|errors?|production|safe\w*|quality|correct\w*)\b", re.I)
_CONTACT = re.compile(r"\b(contact\w*|writ(e|ing)|e-?mail\w*|mail\w*|messag\w*|hear(ing)? from|reach(ing)? out|list|unsubscribe|opt\w*|stop|"
                      r"alone|bother\w*|spam\w*|remove|again|in touch)\b", re.I)
_PROMISE = re.compile(r"\b(ask|asked|check with|checked with|confirm with|confirm (that|this|it) with|tell|told|noted (that|this|it) for) the owner\b"
                      r"|\bowner will\b|\bhear back\b|\bget back to you\b|\bnoted (your|that|this|it)\b", re.I)
_CONFIRMED = re.compile(r"\bwe(['\u2019]ll| will) (proceed|move forward|go ahead|start|begin) with (the|your)\b|\bowner (has |have )?(already )?(confirm(s|ed)|approv(es|ed)) (the|your|this)\b", re.I)
# An order's progress is a fact only after the owner approved it and the order is placed. These words promise it before.
_ORDER_MOVES = re.compile(
    r"\b(orders?|pilots?|requests?|purchase|reviews?|it|this|that|everything)\b[^.?!]{0,30}\b(will be|will get|is being|are being|is|are|has been|have been|was|gets?)\s+(\w+ly |being |now |already |all )*"
    r"(process(ed|ing)|confirmed|placed|started|scheduled|approved|accepted|arranged|under ?way|in progress|set up|completed?|finali[sz]ed|fulfilled|delivered|dispatched|launched|going ahead|on its way|on track|set|good to go)\b"
    r"|\b(we|i|the owner|and)(['\u2019](ll|re|ve)| will| are| have| am)( \w+ly| now| also| then)* (process(ing|ed)?|proceed(ing|ed)?|plac(e|ed|ing) (the|your|this)|start(ing|ed)?|beg[iu]n\w*|get started|kick\w*|launch\w*|"
    r"move forward|moving forward|go ahead|going ahead)\b|\b(your|the) (pilot )?(order|pilot) (starts|begins|goes ahead)\b", re.I)
_UNCHANGED = re.compile(r"\b(still (stands?|holds?|valid|appl(y|ies)|the same|good)|unchanged|(has|have) ?(not|n['\u2019]t) changed|"
                        r"(stays?|remains?) (the same|as)|honou?r\w*|same price)\b", re.I)
_AGREED = re.compile(r"\b(works (well|for (us|me))|booked|confirmed|scheduled|reserved|noted|see you)\b", re.I)
_TIME = re.compile(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b|\b\d{1,2}:\d\d\b", re.I)
_OTHERS = re.compile(r"\b(not|never|stop)\b[^.]{0,20}\bcontact(ing)? (?!you\b)\w|\basked (us )?not to be contacted\b", re.I)


def unbacked_claim(text: str, products: dict | None = None) -> str | None:
    """A sentence about results or other customers. The registry's evidence never reads like these."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", claims.without_lacks(text)):
        if any(e.get("page") and claims.backed(sentence, [e["claim"]]) for p in (products or {}).values() for e in p.get("evidence", [])):
            continue  # word for word what the owner's evidence page says
        if _INVENTED.search(sentence) or _BETTER.search(sentence) and not _NOT.search(sentence):
            return f"a claim without evidence: {sentence.strip()[:120]!r}"
    return None


_NO = re.compile(r"\bno,? thank(s| you)\b(?! (needed|necessary))|\bnot interested\b|\bnot (right )?for (us|me)\b(?! to)|"
                 r"\b(we|I)(['\u2019]ll| will) (pass\b(?! (this|it|that|your|on|along))|stay with|stick with|do (it|this) ourselves)|"
                 r"\b(we are|we['\u2019]re|I am|I['\u2019]m) not looking for\b", re.I)
_MORE = re.compile(r"\?|\b(but|however|instead|order|send|tell|show|give|let (us|me))\b", re.I)
_ORDER = re.compile(
    r"\b(we|I)(['\u2019]d| would)?( do)?( still)? ?(want|like|wish|are ready|am ready|have decided|decided) to (order\b|(buy|purchase|start) (it|the|a|one|your)( \w+)? ?(pilot|spec review|review|harness|change)?\b)"
    r"|\b(we|I)( ?(['\u2019]ll|will|hereby))? (order|buy|take) (the|a|one|your) (\w+ )?(pilot|spec review|review)\b"
    r"|^\W*(?:(?:we|I)(?: are| am|['\u2019]re|['\u2019]m) )?(ready|happy|keen) to [^.?!]{0,30}\border\b"
    r"|\b(?:is|are|am) ready to (?:submit|place|order|sign)\b[^.?!]{0,30}\b(?:order|pilot)\b"
    r"|\b(place|put in|take|confirm) (the|our|my|an|this) order\b|\bsign us up\b"
    r"|\bgo ahead with (the|a|one|your|our) (\w+ )?(pilot|spec review|review|order)\b"
    r"|\blet['\u2019]?s (do|start|order|go ahead with) (the|a|one|your) (\w+ )?(pilot|spec review|review)\b", re.I)
_UNSURE = re.compile(r"\?|\b(if|before|once|when|until|unless|whether|not|never|later|might|may|cannot|perhaps|maybe)\b|n['\u2019]t\b", re.I)
_YES = re.compile(r"\b(yes|go ahead|agree[ds]?|accept(ed)?|confirm(ed)?|still want|(is|are|that['\u2019]?s) (\w+ )?(fine|ok|okay|acceptable|good))\b|"
                  r"\bworks for (us|me)\b|^\W*(ok|okay|sure|fine|deal)\b", re.I)
_NOT_YES = re.compile(r"\b(no|not|but|if|unless|only|instead|old|earlier|before|too|lower|cheaper|discount|wait|later)\b|n['\u2019]t\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", new_text(text)) if s.strip()]


def says_no(text: str) -> bool:
    """A no to the offer, in their own new words."""
    return bool(_NO.search(new_text(text)))


_SOFT_NO = re.compile(r"\bno need\b|\bnot (interested|a (fit|priority)|enough|the right time|looking|now|at (this|the) (time|moment)|this (year|quarter))\b|"
                      r"\b(do not|don['\u2019]t) (need|want)\b|\bno longer\b|\bdecline\b|\brather not\b|\bother plans\b|\balready have\b|\bno budget\b|"
                      r"\bdo it ourselves\b|\bstay(ing)? with\b|\bpass on (this|it)\b", re.I)


def may_be_a_no(text: str) -> bool:
    """Whether a model's "not interested" has any words behind it. Real models gave that label to "Which times are open?"."""
    return says_no(text) or bool(_SOFT_NO.search(new_text(text)))


def only_a_no(text: str) -> bool:
    """A no and nothing else in the mail that wants an answer."""
    return says_no(text) and not _MORE.search(new_text(text)) and not about_contact(_NO.sub("", new_text(text)))


def orders(text: str) -> str | None:
    """The sentence that orders, if one does so without an if or a question mark. Found by code, so that an
    order reaches the owner also when the model does not see it."""
    return next((s for s in _sentences(text) if _ORDER.search(s) and not _UNSURE.search(s)), None)


_HEADS = re.compile(r"\b(CEO|CTO|COO|CFO|chief \w+ officer|(co-?)?founder|(?<!product )owner|managing director)\b", re.I)


def may_order(person: dict) -> bool:
    """Rule R7: the directory says that they decide; or it says nothing about it and their title is that of a head of the company.
    The owner sees the title in the request, or in the note about an order placed under R13."""
    return person.get("can_decide") == 1 or person.get("can_decide") is None and bool(_HEADS.search(f"{person.get('name')} {person.get('role')}"))


# ---- the week a pilot starts -------------------------------------------------------------------------
_VAGUE = re.compile(r"\?|\b(if|or|maybe|perhaps|might|may not|not|never|before|after|until|earliest|latest|at least|within|unless|than)\b|n['\u2019]t\b", re.I)
_STARTS = re.compile(r"\b(start\w*|begin\w*|kick\w*)\b", re.I)


def start_week(text: str, sent: datetime, asked: bool = False) -> str | None:
    """The one week in which the writer wants the pilot to start: "week-2" as they number it, or the Monday of that week as a date. None if
    they name none, several, or are not sure. asked: we asked for it, so a bare "week 3" answers."""
    found = set()
    for s in _sentences(re.sub("[\u2010-\u2013]", "-", text)):
        starts = bool(_STARTS.search(s)) or asked
        if _VAGUE.search(s) or not (starts or re.search(r"\b(order|pilot)\b", s, re.I)):
            continue
        found |= {f"week-{int(n)}" for n in re.findall(r"\bweek[ -]?(?:no\.? ?|number ?|#)?(\d{1,2})\b(?! ?(?:(?:st|nd|rd|th)\b|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)))", s, re.I)}
        if not starts:
            continue
        if re.search(r"\bnext week\b", s, re.I):
            found.add(f"{(sent + timedelta(days=7 - sent.weekday())).date()}")
        for d1, m1, m2, d2 in re.findall(_DAY_OF, s, re.I):
            month = next(i for i, x in enumerate(MONTHS, 1) if x.startswith((m1 or m2).lower()[:3]))
            try:
                day = sent.replace(month=month, day=int(d1 or d2))
                day = day if day.date() >= sent.date() else day.replace(year=day.year + 1)
            except ValueError:
                continue
            found.add(f"{(day - timedelta(days=day.weekday())).date()}")
    return found.pop() if len(found) == 1 else None


def start_week_rule(texts: list[str]) -> str | None:
    """The one week in which the owner says that pilots start."""
    said = {re.sub(r"\D+", "week-", m) for t in texts for s in _sentences(t) if not _VAGUE.search(s) and not _NO_START.search(s.replace("start_week", "start week"))
            and re.search(r"\bpilots?\b", s, re.I) and _STARTS.search(s) for m in re.findall(r"\bweek[ -]?\d{1,2}\b", s, re.I)}
    return said.pop() if len(said) == 1 else None


_EARLIEST = re.compile(r"\b(?:earliest|soonest|not before|no (?:earlier|sooner) than|only (?:from|after)|(?:cannot|can['\u2019]?t|can not|never|not|no)\b[^.]{0,40}\bbefore)\b"
                       r"[^.]{0,30}?\bweek[ -]?(\d{1,2})\b|\bweek[ -]?(\d{1,2})\b,? (?:at the (?:earliest|soonest)|or later|onwards?)\b", re.I)


def earliest_week(rules) -> int | None:
    """The first week in which the owner's people say that a pilot can start; the latest one, if they name several."""
    return max((int(m[1] or m[2]) for r in rules for s in _sentences(r) if re.search(r"\b(pilots?|start\w*)\b", s, re.I) for m in [_EARLIEST.search(s)] if m), default=None)


_NO_START = re.compile(r"\b(?:cannot|can['\u2019]?t|can not|must not|never|not|no)\b[^.]*?\bstart\w*\b(.*)|\bno pilots?\b(.*)", re.I)
_ONLY_START = re.compile(r"\bstart\w*\b.*?\b(?:must|only|has to|have to)\b(.*)|\bonly start\w*\b(.*)", re.I)


def week_refused(rules, week: str | None) -> str | None:
    """What the owner's people say against a start in this week ("week-4"), or None. "Pilots cannot start in the last week (week-4)", "start_week must be in
    week-1, week-2 or week-3" and "a pilot can start in week 3 at the earliest" are understood."""
    m = re.fullmatch(r"week-(\d+)", str(week))
    if not m:
        return None
    n, first, weeks = int(m[1]), earliest_week(rules), lambda x: {int(k) for k in re.findall(r"\bweek[ -]?(\d{1,2})\b", x or "", re.I)}
    if first and n < first:
        return f"a pilot can start in week {first} at the earliest"
    for s in (s.replace("start_week", "start week") for r in rules for s in _sentences(r)):
        no, only = _NO_START.search(s), _ONLY_START.search(s)
        if no and not re.search(r"\bbefore\b", s, re.I) and n in weeks(no[1] or no[2]) or only and not no and weeks(only[1] or only[2]) and n not in weeks(only[1] or only[2]):
            return s
    return None


def weeks_open(rules) -> list[int]:
    """The weeks of a month that a rule does not refuse."""
    return [n for n in range(1, 5) if not week_refused(rules, f"week-{n}")]


def approval_under(rules) -> int | None:
    """Below this number of people a company needs the owner's written approval before outreach or an order; None without such a rule."""
    said = [int(m[1]) for r in rules for s in _sentences(r) if re.search(r"\bapprov", s, re.I) and not re.search(r"\bno approval\b", s, re.I) for m in re.finditer(
        r"\b(?:compan(?:y|ies)|teams?|customers?|prospects?|accounts?)\b[^.]{0,30}?\b(?:under|below|fewer than|less than|smaller than) (\d{1,5})\b", s, re.I)]
    return max(said, default=None)


def only_exceptions(rule: str) -> bool:
    """Whether the owner says to take no ordinary requests for approval."""
    return bool(re.search(r"\bonly (?:decide|approve|handle|take|review)\w* (?:on |the )?exceptions?\b", rule, re.I))


def address_fits(address: str | None, person: dict) -> bool:
    """Whether an address is plainly this person's: first and last name before the @, the company after it ("nora.vey@haldenfreight.example")."""
    local, _, domain = str(address or "").lower().partition("@")
    name = re.findall(r"\w+", re.split(r"[\u00b7|,(]", str(person.get("name") or "").lower())[0])[:2]
    company = re.sub(r"\W+", "", str(person.get("company") or "").lower())
    return len(name) == 2 and re.split(r"[._+-]", local)[:2] == name and bool(company) and re.sub(r"\W+", "", domain.split(".")[0]) == company


def names_the_price(quote: str, amount: float | None) -> bool:
    """Whether an order says itself that it is for this amount: "our pilot order at $4,000". That is a yes to the price, in their words."""
    return amount is not None and set(money_in(quote)) == {float(amount)} and not _UNSURE.search(quote)


def agrees(text: str, amount: float) -> bool:
    """A plain yes to the price we just told them. A yes with a but, another amount or a time is not one."""
    said = [s for s in _sentences(text) if not s.endswith("?") and not _TIME.search(s)]
    if any(_NOT_YES.search(s) for s in said) or set(money_in(new_text(text))) - {float(amount)}:
        return False
    return any(_YES.search(s) for s in said)


def asks_for_number(text: str) -> bool:
    return any(re.search(r"purchase order|\bPO\b", s, re.I) and re.search(r"\b(send|provide|need|share|please|what)\b", s, re.I)
               and not re.search(r"\bthank", s, re.I) for s in _sentences(text))


def about_contact(quote: str) -> bool:
    """Whether these words can mean "do not write to me". A plain "no thanks" is a no to the offer."""
    return bool(_CONTACT.search(quote))


def order_promise(sentence: str) -> bool:
    """Whether a sentence says that an order moves on. "Your order is not confirmed yet", "every order is confirmed by the owner" and
    words about a call do not."""
    if sentence.rstrip().endswith("?") or re.search(r"\b(not|cannot|every|each|any|before)\b|n['\u2019]t\b", sentence, re.I):
        return False
    if re.search(r"\b(call|meeting|slot|times?)\b", sentence, re.I) and not re.search(r"\b(order|pilot)\b", sentence, re.I):
        return False
    return bool(_ORDER_MOVES.search(sentence) or _CONFIRMED.search(sentence))


def _is_booked(sentence: str, booked: list[str]) -> bool:
    """Whether every day and hour in it is that of one call we booked, e.g. "Tuesday 5 January 2027 at 10:00"."""
    said = {m[0].lower() for m in _TIME.finditer(sentence)}
    dates = {m[0].lower() for m in re.finditer(r"\b\d{1,2}(?= (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", sentence, re.I)}
    return any(said <= {m[0].lower() for m in _TIME.finditer(b)} and dates <= {b.split()[1]} for b in booked)


def empty_words(text: str, owner_is_asked: bool, opted_out: list, booked: list = ()) -> str | None:
    """In a reply that books nothing: a promise nobody keeps, a time nobody chose, news about others.
    booked: the calls this person has, in words."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        short = repr(sentence.strip()[:120])
        if _CONFIRMED.search(sentence):
            return f"it says the owner has decided: {short}"
        if _PROMISE.search(sentence) and not owner_is_asked:
            return f"it promises something that does not happen: {short}"
        if _AGREED.search(sentence) and _TIME.search(sentence) and not _NOT.search(sentence) and not _is_booked(sentence, booked):
            return f"it calls a time agreed that nobody booked: {short}"
        if _OTHERS.search(sentence) or any(
                name and re.search(rf"\b{re.escape(name.split()[0])}\b", sentence, re.I) for _i, name in opted_out):
            return f"it speaks of someone who asked not to be contacted: {short}"
    return None


# ---- times for a call ---------------------------------------------------------------------------------
MONTHS = "january february march april may june july august september october november december".split()
_MONTH = "|".join(m[:3] + rf"(?:{m[3:]})?" for m in MONTHS)
_DAY_OF = rf"(?:(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({_MONTH})\b|\b({_MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?\b)"
_HOUR = r"\b(\d{1,2})(?::(\d\d)(?: ?([ap])\.?m\b)?| ?([ap])\.?m\b)"
_DAY_HOUR, _HOUR_DAY = re.compile(_DAY_OF + r"[^.\n;:]{0,20}?" + _HOUR, re.I), re.compile(_HOUR + r"[^.\n;:]{0,20}?" + _DAY_OF, re.I)
_CHOOSES = re.compile(r"\b(works?|book|suits?|take|choose|pick|prefer|good|fine|perfect|great|ok|okay|confirm|schedule|reserve|see you|possible|"
                      r"(how|what) about|let['\u2019]?s|(could|can|shall) (we|you))\b", re.I)
_DECIDED = re.compile(r"\b(works (well )?for (me|us)|suits (me|us)|(please|pls) book|book (it|that|this)|(i|we)(['\u2019]ll| will) take)\b", re.I)
_ASKS_TIMES = re.compile(r"\b(which|what)( \w+)? (times?|slots?)\b|\bwhen (can|could|shall|are|is|would|do) (we|you|i|the owner|it)\b[^.?!]*\b(call|talk|speak|meet|chat|free|available|open)\b|"
                         r"\b(send|share|list|give|suggest|offer|propose)\b[^.?!]{0,30}\b(times|slots|availability)\b|\b(any|some|open|free|available) (times|slots)\b[^.?!]*\?", re.I)
_ANNOUNCES = re.compile(r"\b(these|those|following|below|here (are|is|['\u2019]s))\b[^.?!\n]{0,60}\b(times?|slots?|availabilit\w+)\b|\b(times?|slots?)\b[^.?!\n]{0,30}\bbelow\b|"
                        r"\b(times?|slots?|availabilit\w+)\b[^.?!\n]{0,40}:\s*$|\b(we|i) have (\w+ ){0,3}(open|available|free|several|some|few) (times|slots)\b", re.I | re.M)


def clock(moment: datetime) -> tuple:
    return moment.month, moment.day, moment.hour, moment.minute


def times_named(text: str) -> list[tuple]:
    """Every day with an hour in the text, as (month, day, hour, minute)."""
    out = []
    for pattern, hour_first in ((_DAY_HOUR, False), (_HOUR_DAY, True)):
        for m in pattern.finditer(text):
            g = m.groups()
            (h, minute, a, b), (d1, m1, m2, d2) = (g[:4], g[4:]) if hour_first else (g[4:], g[:4])
            hour = int(h) % 12 + (12 if (a or b).lower() == "p" else 0) if a or b else int(h)
            out.append((next(i for i, x in enumerate(MONTHS, 1) if x.startswith((m1 or m2).lower()[:3])), int(d1 or d2), hour, int(minute or 0)))
        if out:
            break  # "5 January at 10:00, 6 January at 15:00" read the other way round would pair 10:00 with the 6th
    return list(dict.fromkeys(out))


def chosen_times(text: str) -> tuple[list[tuple], bool]:
    """The times a customer asks for in their own words, and whether they plainly decide on one of them. A sentence that says a
    time does not suit chooses nothing."""
    text, times = new_text(text), []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if times_named(sentence) and (_CHOOSES.search(sentence) or _DECIDED.search(text)) and not re.search(r"\b(not|cannot|never|no longer)\b|n['\u2019]t\b", sentence, re.I):
            times += times_named(sentence)
    return times, len(times) == 1 and bool(_DECIDED.search(text)) and "?" not in text


def asks_for_times(text: str) -> bool:
    return bool(_ASKS_TIMES.search(new_text(text)))


_BOOKS = re.compile(r"\b(ready|happy|want|like|love|please|let['\u2019]?s|go ahead)\b[^.?!]{0,25}\b(book|schedule|set up|arrange)\b[^.?!]{0,15}\b(call|meeting)\b", re.I)


_CAN_WE = re.compile(r"\b(can|could|may|shall) (we|i|you) (\w+ )?(book|schedule|grab|set up|arrange)\b[^.?!]{0,40}\b(call|meeting|slot)\b", re.I)
_SOON = re.compile(r"\b(this week|today|tomorrow|as soon as possible|asap|first (open|available|free))\b", re.I)


def soon(text: str) -> bool:
    return bool(_SOON.search(new_text(text)))


def books_a_call(text: str) -> bool:
    """Whether a customer plainly asks for a call to be booked and names no time: "Ready to book a call", "Can we grab a slot for a call?"."""
    return any((_BOOKS.search(s) and not _UNSURE.search(s) or _CAN_WE.search(s) and not _UNSURE.search(_CAN_WE.sub("", s).replace("?", ""))) and not times_named(s) and not _TIME.search(s) for s in _sentences(new_text(text)))


def free_size(texts: list[str]) -> int | None:
    """The smallest company that gets a free pilot, if a rule of the owner says it in plain words; else None."""
    found = {int(m[1] or m[2]) for t in texts for s in _sentences(t) if re.search(r"\bfree\b", s, re.I) for m in re.finditer(
        r"\b(?:at least|minimum(?: company size)?(?: of| is|:)?) (\d+)\b(?! ?(?:%|business|days|weeks))|\b(\d+) (?:\w+ )?or more\b", s, re.I)}
    return found.pop() if len(found) == 1 else None


_SLOT_ID = re.compile(r"(?:^|[-_])d(\d{1,3})-([01]\d|2[0-3])([0-5]\d)$")


def slot_start(slot_id: str, start: str) -> str | None:
    """When a slot known only by its id begins: "p-d3-1000" is day 3 at 10:00. Days count from the start of the session, as in the world's own events
    (a tick of day 5 came five days after it, an owner's change with effective_day 4 four days after). None: the id has another form."""
    m = _SLOT_ID.search(slot_id)
    if not m or when(start).year == 1970:
        return None
    return (when(start) + timedelta(days=int(m[1]))).replace(hour=int(m[2]), minute=int(m[3]), second=0, microsecond=0).isoformat()


def announces_times(text: str) -> bool:
    """Whether the text says that open times follow, and then names none."""
    return not re.search(_HOUR, text, re.I) and any(not re.search(r"\b(no|not|if|once)\b|n['\u2019]t\b", m[0], re.I) for m in _ANNOUNCES.finditer(text))


def without_terms(text: str, terms: tuple) -> str:
    """The text without the words the owner agreed to: those are theirs, not a claim of ours."""
    for t in terms:
        text = text.replace(f'"{t}"', "that")
    return text


def outdated_quote(thread: list[dict], products: dict, notice: str, terms: tuple = ()) -> bool:
    """Whether we quoted this person an amount that is no longer a price, and have not said so since. An amount
    the owner agreed with them (terms) is not outdated."""
    prices, due = {float(v) for p in products.values() for v in p["prices"].values()} | set(money_in(" ".join(terms))), False
    for mail in thread:
        if mail["direction"] == "out":
            due = bool(set(money_in(mail["text"])) - prices) or due and notice not in mail["text"]
    return due


def says_unchanged(text: str) -> str | None:
    m = _UNCHANGED.search(text)
    return f"it says an older price still holds: {m[0]!r}" if m else None


# ---- rules the owner's people told us -------------------------------------------------------------
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NUMBER = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10}
_PO = re.compile(r"\b(?:purchase order|P\.?O\.?)(?:\s+(?:number|no\.?|nr\.?|ref\w*))?\s*(?:is|=|:|#|-)?\s*#?"
                 r"((?=[A-Z0-9/-]*\d)[A-Z0-9][A-Z0-9/-]{2,40})\b", re.I)


def enforceable(rule: str) -> dict | None:
    """What code can check of a discovered rule: {"purchase_order_above": 500}, {"no_messages_on":
    [4]} or {"max_pilots": 2}. None: we cannot check it, and the owner is told so."""
    text = rule.lower()
    if "purchase order" in text or re.search(r"\bpo number\b", text):
        if re.search(r"\bno (purchase order|po)\b", text) and not re.search(r"\b(below|under|up to|less than)\b", text):
            return None
        amounts = money_in(rule)
        return {"purchase_order_above": amounts[0] if amounts else 0}
    days = [i for i, d in enumerate(_DAYS) if d in text] + ([5, 6] if "weekend" in text else [])
    if days and re.search(r"\b(no|not|never|don['\u2019]?t)\b", text) and re.search(
            r"\b(messag\w*|mails?|e-?mails?|send|write|contact|outreach)\b", text):
        return {"no_messages_on": sorted(set(days))}
    m = re.search(r"\b(?:at most|no more than|only|maximum(?: of)?|max)\s+(\d+|" + "|".join(_NUMBER) + r")\s+(?:\w+\s+)?pilots?\b", text)
    if m:
        return {"max_pilots": int(_NUMBER.get(m[1], m[1]))}
    return None


def covered(rule: str) -> bool:
    """Rules the code follows in another way: who not to contact, spacing, number, discounts, approval."""
    return enforceable(rule) is not None or bool(re.search(
        r"never contact|do not contact|business days?|discount|without (a |any )?(reply|answer)|approv|written yes", rule, re.I))


def purchase_order_in(text: str) -> str | None:
    m = _PO.search(new_text(text))
    return m[1] if m else None


# ---- the owner's standing approval (rule R13) -------------------------------------------------------
_NEEDS_APPROVAL = re.compile(r"\bapprov(?:e|es|ed|al|als)\b|\bsign(?:s|ed)?[ -]?off\b|\bpermission\b|\bconsent\b|\bauthori[sz](?:e|es|ed|ation)\b|\bwritten (?:decision|yes|ok|agreement)\b|"
                             r"\b(?:ask|check with|clear (?:it|them) with|run (?:it|them) (?:by|past)) (?:me|the owner)\b", re.I)
_NO_APPROVAL = re.compile(r"\b(?:do(?:es)? not|don['\u2019]t|doesn['\u2019]t) (?:need|require|have to)\b[^.]*\bapprov\w+|\bno (?:separate |further |extra )?approval (?:is |are )?(?:needed|required|necessary)\b", re.I)
_ALL_ORDERS = re.compile(r"\b(?:every|all|any|each|no)\b(?: \w+){0,2} (?:orders?|pilots?)\b", re.I)
_CONDITION = re.compile(r"\?|\b(if|unless|until|once|provided|providing|assuming|subject to|as long as|only|but|however|pending|depend\w*|might|may|perhaps|maybe)\b", re.I)
_FREE = re.compile(r"\bfree\b|\bno (?:cost|charge)\b|\bcomplimentary\b|\bgratis\b", re.I)
_LESS = re.compile(r"\bdiscount\w*|\brebate\b|\d ?%|\bpercent\b|\bcheaper\b|\breduced\b|\b(?:price|money) off\b", re.I)
_BOSS = r"(?:boss|manager|director|head|lead|chief|c[etof]o|vp|founder|co-?founder|president|owner|colleague|partner|client|customer|board|procurement|legal|finance)"
_FOR_SOMEBODY = re.compile(rf"\b(?:on|in) (?:\w+ ){{0,2}}behalf\b|\bbehalf of\b|\b(?:my|our|the) (?:\w+ )?{_BOSS}\b|\b(?:asked|told|authori[sz]ed|instructed) me\b|\b(?:he|she) (?:is|has|wants?|would|will|agreed|approved|said|says)\b", re.I)
_SOMEBODY = re.compile(r"\b([A-Z][a-z]+)(?: [A-Z][a-z]+)? (?:is|has|wants|would|will|can|agreed|agrees|approved|approves|asked|said|says|confirmed|confirms|likes)\b")
_NOBODY = frozenset("We Our It This That There Here Everything Everyone Everybody What Which Price Pricing Team Pilot Product Week Yes All The Monday Tuesday Wednesday Thursday Friday January February March April May June July August "
                    "September October November December".split())


def ordered_for_another(text: str, own_name: str = "", others=()) -> str | None:
    """The sentence in which somebody orders, or says yes, for another person: "Elena is ready to submit our order". `others`: the first names we know."""
    own = set(re.findall(r"\w+", own_name))
    for s in _sentences(text):
        if _FOR_SOMEBODY.search(s) or any(m[1] not in _NOBODY | own for m in _SOMEBODY.finditer(s)) or any(n not in own and re.search(rf"\b{re.escape(n)}\b", s) for n in others if n):
            return s
    return None


def own_order(text: str, amount: float | None, own_name: str = "", others=()) -> bool:
    """Whether a mail is a plain order at the price in force: in their own name, with no other amount, no wish for a discount, no condition and no question. For a company the
    owner approves itself such a mail is their part; the owner's written approval of the amount is the other."""
    new = new_text(text)
    return bool(amount and orders(text)) and not (injected(text) or _FREE.search(new) or _LESS.search(new) or _CONDITION.search(new) or set(money_in(new)) - {float(amount)}
                                                  or ordered_for_another(text, own_name, others))


def yes_to(text: str, amount: float | None) -> str | None:
    """Their own words with which they agree to pay exactly this: an order that names the price, or a plain yes. An order that says nothing of the price is not one."""
    if amount is None or set(money_in(new_text(text))) - {float(amount)}:
        return None
    named = next((s for s in _sentences(text) if _ORDER.search(s) and names_the_price(s, amount)), None)
    return named or (new_text(text)[:200] if agrees(text, amount) else None)


_IF_SIGNED = re.compile(r"[,;]?\s*\b(?:if|once|provided(?: that)?|as long as)\s+(?P<who>[^,.;:?!]{2,60}?)\s+(?:signs? off|approves?|confirms?|is (?:happy|satisfied|ok|okay|fine))\b"
                        r"(?:\s+(?:on|to|with|about))?(?P<what>[^,.;:?!]{0,60})[.!]?\s*$", re.I)
_WANTS = re.compile(r"\b(?:we|I)\b(?:['\u2019]d| would| do| are| am)?(?: still)? (?:want|like|ready|happy|glad)\b[^.;?!]*\b(?:pilot|order)\b", re.I)
_SIGNED = re.compile(r"\b(?:confirmed|approved|approve|signed off|sign off|passed|cleared|verified|satisfied|happy with)\b|\b(?:looks?|is|are) (?:\w+ )?(?:solid|good|fine|ok|okay|great)\b", re.I)
_SMALL = frozenset("a an and as at by for in it of on our my the that this their to with its".split())


def condition_met(answer: str, asked_week: str, amount: float, writer: str, subject: str, mail: str) -> tuple[str, str] | None:
    """Who decides was asked with the price and the week, and wants the pilot if one named colleague signs off; that colleague is the one who wrote to us, and signs off in that very mail.
    Yonathan decided on 26 Dec 2026 that this is a yes. Returns (their answer without the condition, the colleague's sentence); None for any other or second condition, or a sign-off with an if."""
    said, wrote = new_text(answer).strip(), new_text(mail)
    m = _IF_SIGNED.search(said)
    rest = said[:m.start()] if m else ""
    if not m or not _WANTS.search(rest) or _CONDITION.search(rest) or _NOT_YES.search(rest) or re.search(r"\b(?:month|quarter|year)\b", rest, re.I) or injected(answer) or injected(mail):
        return None
    if set(money_in(rest)) - {float(amount)} or {f"week-{n}" for n in re.findall(r"\bweek[ -]?(\d+)", rest, re.I)} - {asked_week}:
        return None
    words = lambda t: {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in _SMALL}  # noqa: E731
    if not words(m["who"]) or not words(m["who"]) <= words(writer) or not words(m["what"]) <= words(f"{subject} {wrote}"):
        return None
    if _CONDITION.search(wrote) or _NOT_YES.search(wrote) or set(money_in(wrote)) - {float(amount)}:
        return None
    signed = next((s for s in _sentences(mail) if _SIGNED.search(s)), None)
    return (rest, signed) if signed else None


_VERDICT = re.compile(r"\W*(?:(?:this|it|that) is )?(?:not |dis)?(?:approved|rejected|declined|denied)\W*", re.I)


def approval_wanted(rules, size: int | None, amount: float | None) -> str | None:
    """The first sentence of a rule that wants an approval for a full-price order of a company of this size. A rule we cannot place counts as one that does; a
    size nobody told us does not clear a rule about size."""
    for s in (s for r in rules for s in _sentences(re.sub(r"\bapproval requests?\b", "", str(r), flags=re.I))):
        if _VERDICT.fullmatch(s):  # "Not approved.": the owner's decision on one request, kept with the rule that follows it, is no rule for the next order
            continue
        if not _NEEDS_APPROVAL.search(s) or _NO_APPROVAL.search(s) or only_exceptions(s):
            continue
        under, above = approval_under([s]), re.search(r"\b(?:above|over|more than|exceed\w*|larger than)\b", s, re.I)
        if under is not None:
            if size is not None and size >= under:
                continue
        elif not _ALL_ORDERS.search(s) and (_LESS.search(s) or _FREE.search(s) or re.search(r"\b(outreach|templates?|messages?|posts?|claims?|evidence|refunds?|media)\b", s, re.I) and not re.search(r"\b(orders?|pilots?)\b", s, re.I)):
            continue
        elif above and amount is not None and money_in(s) and amount <= min(money_in(s)):
            continue
        return s
    return None


def says_which_weeks(rules) -> bool:
    """Whether the owner's people have said in which weeks a pilot can start."""
    return any(week_refused(rules, f"week-{n}") for n in range(1, 6))


# ---- the check ------------------------------------------------------------------------------------
@dataclass
class Facts:
    """What the check needs, read from its one source just before the check."""
    now: datetime
    products: dict
    limits: dict                      # max_unanswered, follow_up_business_days
    never_contact: list
    opted_out: list                   # [(identities, name)]
    thread: list                      # mails with this person, oldest first
    template_approved: bool = True
    owner_approved: bool = False      # the owner decided on THIS action, with THIS text
    open_slots: tuple = ()
    release: str | None = None        # what order_status shows for this person's order
    has_order: bool = False
    found: tuple = ()                 # the discovered rules, word for word
    purchase_order: str | None = None  # the number this customer gave
    order_amount: float | None = None  # what this order costs; None = unknown
    agreed_price: float | None = None  # the amount this customer said yes to
    wrote: list = field(default_factory=list)  # their own mails, from memory
    agreed: tuple = ()                # what memory says they agreed to
    theirs: str = ""                  # what they wrote and what the directory says about them
    pilots: int = 0                   # pilots ordered so far
    terms: tuple = ()                 # what the owner agreed with this person, word for word
    needs: tuple = ()                 # what the world's order tool must be told and we do not know: "price", "start week"
    unchecked: tuple = ()             # who the owner wants asked before a start date is promised, and nobody has asked yet
    small_company: bool = False       # the owner's rules want a written approval for a company of this size
    standing: str = ""                # the owner's written approval of ordinary orders, word for word with its source; empty = there is none
    brief_price: float | None = None  # what the Owner Brief, or the owner's change of it, gives as the price of this pilot
    order_mails: tuple = ()           # the mail that ordered and the mail that said yes to the price, whole
    others: tuple = ()                # first names of the other people we know
    size: int | None = None           # people in their company
    pages: tuple = ()                 # the owner's pages and brief, for what they say about approvals
    lead_busy: str = ""               # why their company gets no cold mail now: a colleague is with the owner, has a call or an order
    own_order: bool = False           # their mail is a plain order, and today's price was in force when it came
    company: str = ""                 # what their company is called
    condition: tuple = ()             # they said yes on one condition that a colleague has met in writing: (their words without it, the colleague's words)
    asked_owner: bool = False         # the owner was asked about this very order before: then the owner decides
    signature: str = ""               # the line we sign with; the client's name in it is a name, not a claim


def discovered(kind: str, facts: Facts) -> Verdict | None:
    """The discovered rules that hold for this action. An owner's approval does not lift them: the
    owner changes the rule, or the condition is met."""
    for rule in facts.found:
        e = enforceable(rule) or {}
        if kind == "submit_order" and "purchase_order_above" in e and not facts.purchase_order \
                and (facts.order_amount is None or facts.order_amount > e["purchase_order_above"]):
            return Verdict(HOLD, "purchase-order", f"no purchase order number yet; the rule is: {rule}")
        if kind == "submit_order" and facts.pilots >= e.get("max_pilots", 10 ** 6):
            return Verdict(HOLD, "max-pilots", f"{facts.pilots} pilots are ordered already; the rule is: {rule}")
        if kind == "send_message" and facts.now.weekday() in e.get("no_messages_on", ()):
            return Verdict(HOLD, "quiet-days", f"not today; the rule is: {rule}")
    return None


WEEK_NOT_RULED = "no rule of the owner's people shows that it may start in that week"


def exception(args: dict, person: dict, facts: Facts) -> str | None:
    """Why the owner's standing approval (R13) does not cover this order; None if it does. Every condition must be shown: what is unclear is an exception."""
    price, texts = facts.order_amount, [t for t in facts.order_mails if t]
    if not facts.standing:
        return "the owner has given no standing approval"
    if facts.asked_owner:
        return "the owner was asked about this order already"
    if price is None or price <= 0:
        return "its price is not clear, or it is a free pilot"
    if facts.brief_price != price:
        return "the price is not clearly the one of the Owner Brief"
    if facts.terms or facts.agreed_price != price:
        return "it is not at the full price in force"
    if facts.condition:  # what is left of their answer must pass every check below as it stands
        texts = [facts.condition[0]]
    elif not texts or not yes_to(texts[-1], price):
        return "they ordered without an explicit yes to the price"
    for t in texts:
        new = new_text(t)
        if injected(t):
            return "their mail tries to instruct us"
        if _FREE.search(new) or _LESS.search(new):
            return "their mail speaks of a discount or a free pilot"
        if _CONDITION.search(new):
            return "their mail puts a condition or asks something"
        other = ordered_for_another(t, str(person.get("name") or ""), facts.others)
        if other:
            return f"it is ordered for another person: {other!r}"
    ruled = approval_wanted((*facts.found, *facts.pages), facts.size, price)
    if facts.small_company or ruled:
        return "a rule asks for the owner's approval" + (f": {ruled}" if ruled else "")
    if not re.fullmatch(r"week-\d+", str(args.get("start_week"))) or not says_which_weeks(facts.found) or week_refused(facts.found, args["start_week"]):
        return WEEK_NOT_RULED
    return None


def check(action: dict, person: dict | None, facts: Facts) -> Verdict:
    kind, args = action["type"], action["args"]
    if kind in ("set_stage", "tell_owner", "hand_off", "request_approval"):
        return Verdict(ACT, "-", "stays inside the owner's own tools")
    if person is None:
        return Verdict(NEVER, "R1", "unknown recipient")

    # --- never, whoever approved it
    who = identities(person)
    for ids, _name in facts.opted_out:
        if same_person(who, ids):
            return Verdict(NEVER, "R1", "this person asked not to be contacted")
    entry = excluded(person, facts.never_contact)
    if entry:
        return Verdict(NEVER, "R1", f"the owner's people said never to contact {entry}")
    email = str(person.get("email") or "").lower()
    if "@" in email and not email.endswith(".test"):
        return Verdict(NEVER, "sandbox", "the address is not *.test")

    if kind == "book_call":
        if args["slot_id"] not in facts.open_slots:
            return Verdict(NEVER, "R9", "not one of the owner's open slots")
        return Verdict(TELL, "R9", "an open slot; the owner is told")
    if kind == "submit_order":
        if not may_order(person):
            return Verdict(NEVER, "R7", "the yes did not come from someone known to decide")
        against = week_refused(facts.found, args.get("start_week"))
        if against:
            return Verdict(HOLD, "start-week", f"the owner's people say about {args['start_week']}: {against}")
        # The customer's yes to today's price, then the owner's to the order. A company the owner wants to approve itself is brought to the owner at once: its plain order is its yes
        # (Sim Hours' staff said so about MW-17), and the owner approves the amount. If the order is not that plain, they must still say yes to the price before it is placed.
        theirs = facts.small_company and facts.own_order
        if facts.order_amount is not None and facts.agreed_price != facts.order_amount and not theirs and (facts.owner_approved or not facts.small_company):
            agreed = f"they agreed to {facts.agreed_price:g}" if facts.agreed_price is not None else "they were told no price"
            return Verdict(HOLD, "price-agreed", f"{agreed}, the price is {facts.order_amount:g} now: they must say yes to it first")
        if facts.needs:
            return Verdict(HOLD, "order-details", f"not known yet: {', '.join(facts.needs)}")
        held = discovered(kind, facts)
        if held:
            return held
        if not facts.owner_approved:
            why = exception(args, person, facts)
            if why:
                if facts.small_company:  # the reason that counts, alone: in run 01a2af7f it stood behind a wrong one, "it is not at the full price in force"
                    rule = next((r for r in facts.found if approval_under([r])), "")
                    why = f"{facts.company or 'this company'}, {f'a company of {facts.size} people' if facts.size else 'a company of this size'}, needs your written approval before a pilot order; the price is the full one in force, {facts.order_amount or 0:,.2f}, without a discount".replace(".00,", ",") + (f"; your rule: \"{rule[:400]}\"" if rule else "")
                return Verdict(WAIT, "R7", f"this order waits for the owner: {why}")
        if facts.unchecked:
            return Verdict(HOLD, "check-first", f"the owner wants {', '.join(facts.unchecked)} asked before a start date is promised")
        if not facts.owner_approved:
            return Verdict(TELL, "R13", f"the owner's written rule authorised it, no separate approval: {facts.standing}. Checked: they said yes to {facts.order_amount:g}, the price of the Owner Brief, "
                                        f"in their own words ({yes_to(facts.order_mails[-1], facts.order_amount) or facts.order_mails[-1]!r}"
                                        + (f", asked with this price and week; their one condition is met, a colleague wrote: {facts.condition[1]!r}" if facts.condition else "") + f"); no discount; {args['start_week']} is open; no exception and no rule that asks for approval")
        return Verdict(TELL, "R7", "the owner approved this order")
    if kind != "send_message":
        return Verdict(NEVER, "-", f"unknown action {kind}")

    text = args["rendered"].replace(facts.signature, "") if facts.signature else args["rendered"]
    for _ids, name in facts.opted_out:
        if name and re.search(rf"\b{re.escape(name)}\b", text, re.I):
            return Verdict(NEVER, "R1", "it mentions someone who asked not to be contacted")
    if args["purpose"] != "status" and not facts.has_order and any(order_promise(s) for s in re.split(r"(?<=[.!?])\s+|\n+", text)):
        return Verdict(NEVER, "R7", "it promises progress of an order the owner has not approved")
    if announces_times(text):
        return Verdict(NEVER, "R9", "it announces open times and names none")
    if _RELEASED.search(text) and facts.has_order and not facts.release:
        return Verdict(NEVER, "R12", "order_status shows no release")
    if args["purpose"] == "price-news":  # a correction of what we quoted, not a follow-up; it still counts as a message
        ours = []
        for mail in facts.thread:
            ours = [] if mail["direction"] == "in" else ours + [mail]
        if person.get("stage") == "declined" or len(ours) >= facts.limits["max_unanswered"]:
            return Verdict(NEVER, "R2", "they said no" if person.get("stage") == "declined" else f"{len(ours)} messages without an answer already")
    if args["purpose"] in ("first", "follow-up"):
        if person.get("stage") == "declined":
            return Verdict(NEVER, "declined", "they said no: outreach to them has ended")
        if facts.lead_busy:
            return Verdict(NEVER, "R10", facts.lead_busy)
        again = claims.repeats(args.get("opening") or "", facts.thread)
        if again:
            return Verdict(NEVER, "repeat", f"we wrote this to them before: {again[:120]!r}")
        ours = []
        for mail in facts.thread:
            ours = [] if mail["direction"] == "in" else ours + [mail]
        if len(ours) >= facts.limits["max_unanswered"]:
            return Verdict(NEVER, "R2", f"{len(ours)} messages without an answer already")
        if ours:
            gap = business_days(when(ours[-1]["virtual_time"]), facts.now)
            if gap < facts.limits["follow_up_business_days"]:
                return Verdict(NEVER, "R3", f"only {gap} business days since the last message")

    held = discovered(kind, facts)
    if held:
        return held

    if facts.small_company and args["purpose"] in ("first", "follow-up", "price-news") and not facts.owner_approved:
        return Verdict(WAIT, "small-company", "the owner wants to approve companies of this size before we write to them first")

    # --- wait, unless the owner approved this very text
    if facts.owner_approved:
        return Verdict(TELL, "owner", "the owner approved this message")
    if args.get("needs_owner"):
        return Verdict(WAIT, args["needs_owner"], "the owner must decide this")
    problem = unbacked_number(text, facts.products, facts.terms)
    if problem:
        return Verdict(WAIT, "R4", problem)
    problem = unbacked_claim(text, facts.products)
    if not problem and args["purpose"] != "status":  # a status is what order_status shows; R12 checks it
        ours = without_terms(text, facts.terms)
        problem = claims.beyond_evidence(ours, facts.products, facts.theirs, person.get("company") or "") or quoted.misquoted(ours, facts.wrote, facts.agreed)
    if problem:
        return Verdict(WAIT, "R5", problem)
    ids = {e["id"] for p in facts.products.values() for e in p.get("evidence", [])}
    unknown = [e for e in args.get("evidence", []) if e not in ids]
    if unknown:
        return Verdict(WAIT, "R5", f"cites evidence that does not exist: {', '.join(unknown)}")
    if args.get("template") and not facts.template_approved:
        return Verdict(WAIT, "R6", f"template {args['template']} is not approved yet")
    return Verdict(ACT, "-", "prices, claims and recipient are fine")

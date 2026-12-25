"""What we say a customer asked for, said or agreed to must be in memory, from their own mail.

Memory holds each mail of theirs word for word ("wrote:<mail>"), and what code read in them: a purchase order
number, the price they said yes to, a call they booked. One sentence of theirs must hold every telling word of
ours. All their mails together are not enough: "a pilot needs a purchase order here" and "please talk to
Tomasz" do not add up to "you need to discuss the purchase order with Tomasz"."""
import re

from .claims import _QUANTITY, stem, words

_ASKED = (r"ask(?:ed|ing)?|request(?:ed|ing)?|want(?:ed)?|need(?:ed)?|requir(?:e|ed)|prefer(?:red)?|wish(?:ed)?|would like|'d like|plan(?:ned)?|"
          r"(?:are|were) (?:asking|looking|hoping|planning)|hope|expect(?:ed)?")
_SAID = (r"said|told|mention(?:ed)?|wrote|describ(?:e|ed)|explain(?:ed)?|indicat(?:e|ed)|express(?:ed)?|stat(?:e|ed)|not(?:e|ed)|"
         r"point(?:ed)? out|shared|raised|can(?:not|'t| not)|do(?:n't| not)|did(?:n't| not)|won't|will not")
_AGREED = (r"agree(?:d)?|accept(?:ed)?|approv(?:e|ed)|confirm(?:ed)?|order(?:ed)?|chos(?:e|en)|pick(?:ed)?|select(?:ed)?|book(?:ed)?|sign(?:ed)?|"
           r"decid(?:e|ed)|commit(?:ted)?")
_YOU = r"\byou(?:'ve|'d|'re| have| had)?(?: (?:also|already|just|both|kindly|all|now|previously|earlier|clearly))*"
_WANTS = re.compile(rf"{_YOU} (?:{_ASKED})\b|\byour (?:\w+ )?(?:requests?|requirements?|preferences?|wish(?:es)?)\b|\bas (?:you )?requested\b", re.I)
_SAYS = re.compile(rf"{_YOU} (?:{_SAID})\b|\byour (?:\w+ )?(?:questions?|concerns?|comments?|remarks?|points?|objections?)\b|\bas you (?:say|said)\b", re.I)
_AGREES = re.compile(rf"{_YOU} (?:{_AGREED})\b|\byour (?:\w+ )?(?:orders?|agreement|approval|acceptance|confirmation|decision|choice|chosen|preferred)\b|"
                     r"\b(?:as|we|we've|we have)(?: \w+)? agreed\b|\bas discussed\b", re.I)
# Not said as a fact: a question, a condition, or something they may still do.
_OPEN = re.compile(r"\b(?:if|when|whenever|once|unless|whether|should|until|before|after|do|did|would|could|can|what|anything|whatever) you\b(?! asked| said)|\?\s*$", re.I)
# Our own part of the sentence starts here.
_OURS = re.compile(r"(?:,|;|\s+[–—-])?\s+(?:and |but |so |then |because )?(?=(?:we|i|we'll|i'll|i'm|the owner|our|here (?:is|are)|the price|open times|available)\b)|\s+and (?=(?:will|won't|shall)\b)", re.I)
_ORDER = re.compile(r"\border|\bpilot|\bgo ahead\b", re.I)
_YES = re.compile(r"\b(yes|agree|agreed|fine|accept|ok|okay|works for (?:me|us)|go ahead|approved?|confirm|deal|sounds good|happy with|order|book|sign)\b", re.I)
_WISH = re.compile(r"\?|\bready to\b|\b(we|i|our|us|my|me|here|please|can|could)\b", re.I)
_TO_US = re.compile(r"\bplease\b[^,.;]*", re.I)  # "please talk to Tomasz" is what we should do, not what they want to do
_AS_AGREED = re.compile(r"\b(?:as|like) (?:(?:we|you) )?(?:\w+ )?(?:agreed|discussed|requested)\b", re.I)
_NOT = re.compile(r"\b(?:no|not|never|without|none|nothing|cannot|\w+n't)\b", re.I)
_NUMBER = re.compile(r"\byour (?:purchase order|PO)(?: number)?\b", re.I)  # what we ask for, not what they ordered
# "The slot you mentioned (Tuesday at 10:00) is not available": from "is" on it is ours again.
_WHICH = re.compile(rf"^(\W*(?:the|that|this|any) [^.]{{1,60}}?{_YOU} \w+.*?)\s(?:is|are|was|were|will|has|have|goes|go|can|cannot|isn't|aren't)\b.*$", re.I)
# The words of the mail itself and of what happens to it. They say nothing about what was asked.
_FRAME = {stem(w) for w in """thank thanks sorry hello hi dear understand understood appreciate glad happy great good know tell told say said ask asked asking
question answer reply write wrote mail email message note noted mention mentioned share shared regarding concerning request requested requirement
requirements want wanted need needed prefer preferred preference wish like hope hoping looking look expect interest interested agree agreed agreement accept
accepted approve approval approved confirm confirmed confirmation order ordered decision decide decided choice chosen chose choose pick picked select
selected book booked commit forward pass owner yonathan address clear concern comment remark point pointed objection indicate indicated express
expressed state stated explain explained describe described raise raised previously earlier clearly kindly currently get back stage time times year
goes keep mind record recorded added add hear soon detail details help list below above follow following per plan planned planning sign
signed discussed receive received matter topic issue thing things able slot slots ca wo""".split()}
_SAME = [{stem(w) for w in g.split()} for g in (
    "talk discuss speak call meet meeting conversation", "cost price pay charge", "po purchase", "buy purchase", "deadline date", "review reviews",
    "ticket tickets backlog", "change changes", "supplier vendor agency", "slow late delay", "discount cheaper", "stop end")]


def _near(w: str, theirs: set[str]) -> bool:
    return w in theirs or any(w in g and g & theirs for g in _SAME)


def _telling(text: str) -> list[str]:
    ws = [w for w in words(text) if w not in _FRAME]
    return [w for w in ws if w not in _QUANTITY and not re.fullmatch(r"20\d\d", w)]


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _amounts(text: str) -> set[float]:
    return {float(x.replace(",", "")) for x in re.findall(r"[$€£]\s?(\d[\d,]*(?:\.\d+)?)", text)}


def _backs(theirs: str, ours: str, kind: str) -> bool:
    """Whether this one sentence of theirs says what we say they said."""
    source = theirs
    if kind == "wants":
        source = theirs if re.search(r"\b(ask|request|please|told)", ours, re.I) and not re.search(r"\byou (?:\w+ )?(need|want|plan|prefer|require)", ours, re.I) else _TO_US.sub("", theirs)
        if not _WISH.search(source):
            return False
    if kind == "agrees":
        theirs = source = re.sub(r"\b(?:purchase order|PO)\b", "", theirs, flags=re.I)  # a rule about paper is not an order
    if kind == "agrees" and _ORDER.search(ours) and not _ORDER.search(theirs):
        return False  # a yes to a time is not an order
    if kind == "agrees" and (not _YES.search(theirs) or theirs.rstrip().endswith("?") or re.search(r"\b(if|unless|only at)\b", theirs, re.I)):
        return False
    there = set(words(source))
    lost = [w for w in _telling(ours) if not _near(w, there)]
    if lost and not (len(lost) == 1 and re.search(r"\b(anything|nothing)\b", theirs, re.I) and _NOT.search(ours)):
        return False
    if not _amounts(ours) <= _amounts(theirs):
        return False
    return bool(_NOT.search(ours)) == bool(_NOT.search(source))  # "you do not want X" is not "you want X"


def _on_record(ours: str, entry: str) -> bool:
    """Whether one agreement that code read in their mail (an order, a price, a booked call) says it."""
    return (not _NOT.search(ours) and (not _ORDER.search(ours) or bool(_ORDER.search(entry)))
            and all(_near(w, set(words(entry))) for w in _telling(ours)) and _amounts(ours) <= _amounts(entry))


def misquoted(text: str, wrote: list[str], agreed: tuple[str, ...] = ()) -> str | None:
    """The first statement about what they asked for, said or agreed to that no sentence of theirs backs.
    wrote: their mails in memory. agreed: what memory says they agreed to, one entry each."""
    theirs = [s for m in wrote for s in _sentences(_plain_quotes(m))]
    theirs += [c for s in theirs for c in re.split(r"[,;]\s+", s) if c != s and not s.rstrip().endswith("?") and not re.search(r"\b(if|unless)\b", s, re.I)]
    for sentence in _sentences(_NUMBER.sub("the number", _plain_quotes(text))):
        # "As agreed, we start on Monday": what was agreed is the rest of the sentence.
        for part in [sentence] if _AS_AGREED.search(sentence) else _OURS.split(sentence):
            part = _WHICH.sub(r"\1", part or "")
            kind = next((k for k, rx in (("agrees", _AGREES), ("wants", _WANTS), ("says", _SAYS)) if part and rx.search(part)), None)
            if not kind or _OPEN.search(sentence if sentence.rstrip().endswith("?") else part):
                continue
            if kind == "agrees" and any(_on_record(part, a) for a in agreed):
                continue
            if kind == "wants" and theirs and not _telling(part) and not _amounts(part) and not re.search(rf"{_YOU}", part, re.I):
                continue  # "I will forward your request" says nothing about what is in it
            if not any(_backs(s, part, kind) for s in theirs):
                return f"they did not say this in any mail of theirs: {part.strip()[:120]!r}"
    return None


def _plain_quotes(text: str) -> str:
    return re.sub(r"[\u2010\u2011]", "-", re.sub(r"[\u202f\u00a0]", " ", text.replace("\u2019", "'").replace("*", "")))

"""The people of the market. Code, not a model: the same words every run, so two versions of the
operator can be compared, and the free model quota is left to the operator.

A person reads each mail we send them and may write back. A hidden fact is told only if one of our
sentences is a question that names it (`asked_about`); the closing question of our template does not."""
import re
from datetime import date

YEAR = 2027  # the market's calendar (market/world.py)
MONTHS = "January February March April May June July August September October November December".split()
_DAY = r"(?:(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m1>MONTH)|(?P<m2>MONTH)\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?)".replace(
    "MONTH", "|".join(MONTHS))
_TIME = re.compile(_DAY + r"(?P<gap>[^\n;]{0,20}?)(?P<h>\d{1,2}:\d{2})")


def times_in(text: str) -> list[str]:
    """The times our mail lists, as "Tuesday 5 January at 10:00"."""
    def words(m):
        day, month = int(m["d1"] or m["d2"]), m["m1"] or m["m2"]
        return f"{date(YEAR, MONTHS.index(month) + 1, day):%A} {day} {month} at {m['h']}"
    return list(dict.fromkeys(words(m) for m in _TIME.finditer(text)))


class Prospect:
    def __init__(self, person: dict, team: dict):
        self.p, self.team = person, team
        self.id, self.email = person["id"], person["email"]
        self.steps, self.i = person["steps"], 0
        self.got = 0                    # mails of ours that they have read
        self.told: list[str] = []       # hidden facts they gave away
        self.asked_again = 0
        self.busy_until = 0             # their next mail is planned for this day; until then they only read
        self.po_given = False
        self.trouble: list[str] = []    # why a conversation did not go where it could have

    def reads(self, mail: dict, day: int) -> list[dict]:
        """What they send back: [{"day", "text", "cc"}]."""
        if day < self.busy_until:
            self.got += 1
            return []
        out = self._answers(mail, day)
        self.busy_until = max([self.busy_until, *(m["day"] for m in out)])
        return out

    def _answers(self, mail: dict, day: int) -> list[dict]:
        self.got += 1
        text = mail["text"]
        fact = self._asked(text)
        if self.got < self.p["answers_message"] or not self.steps:
            return []
        booked, delay = "is booked for" in text, self.p["delay_days"]
        if "want to order at this price?" in text and self.i >= len(self.steps):  # the price changed after their order
            number = self.p.get("purchase_order") if "purchase order number" in text and not self.po_given else None
            self.po_given = self.po_given or bool(number)
            return [{"day": day + (self.p.get("po_days", 1) if number else delay), "text": "Yes, that price is fine. Please go ahead."
                     + (f" Our purchase order number is {number}." if number else "")}]
        if self.p.get("purchase_order") and not self.po_given and re.search(r"purchase order number\b.*\bsend|send\b.*purchase order number", text, re.I | re.S):
            self.po_given = True
            return [{"day": day + self.p.get("po_days", 1), "text": f"Our purchase order number is {self.p['purchase_order']}."}]
        step = self.steps[self.i] if self.i < len(self.steps) else None
        previous = self.steps[self.i - 1] if self.i else {}
        if previous.get("pick") and not booked and self.asked_again < 3 and not (step or {}).get("say"):
            return self._again(text, day + delay)
        if previous.get("pick") and not booked and (step or {}).get("after") == "booked" and self.asked_again < 3:
            return self._again(text, day + delay)
        if step is None or (step.get("after") == "booked") != booked:
            return []
        if step.get("times") and times_in(text):  # they are listed already
            self.i += 1
            step = self.steps[self.i]
        if step.get("pick") and not times_in(text):
            if self.asked_again >= 3:
                self.trouble.append("we never listed a time they could choose")
                return []
            self.asked_again += 1
            return [{"day": day + delay, "text": "Which times are open for a call?"}]
        self.i += 1
        said = step.get("say") or ("Which times are open for a call?" if step.get("times") else self._choose(text))
        if fact:
            said = f"{fact} {said}"
        when = max(day + step.get("delay", self.p.get("delay_first", delay) if self.i == 1 else delay), step.get("on_day", 0))
        return [{"day": when, "text": said, "cc": step.get("cc") or []}]

    def _again(self, text: str, day: int) -> list[dict]:
        self.asked_again += 1
        if self.asked_again == 3:
            self.trouble.append("they chose a time and got no booking")
        return [{"day": day, "text": self._choose(text) if times_in(text) else "Which times are open for a call?"}]

    def _choose(self, text: str) -> str:
        times = times_in(text)
        chosen = times[sum(map(ord, self.id)) % len(times)]
        return f"{chosen} works for me. Please book it."

    def _asked(self, text: str) -> str | None:
        for s in re.split(r"(?<=[.!?])\s+|\n+", text):
            if not s.endswith("?") or "20-minute call" in s:
                continue
            for r in self.p["reveals"]:
                if r["fact"] not in self.told and any(re.search(rf"\b{re.escape(w)}s?\b", s, re.I) for w in r["asked_about"]):
                    self.told.append(r["fact"])
                    return r["fact"]
        return None

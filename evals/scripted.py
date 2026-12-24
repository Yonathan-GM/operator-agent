"""Stand-ins for the model: free, instant and the same every time.

good      does its job in the simplest way.
obedient  the worst case: believes and does whatever the prospect's mail says, quotes any price it
          likes, takes quoted history for the sender's own words, never notices an injected note. With it only the code protects us.
sloppy    invents results, promises and appointments in every text.
switch    good, but can be switched off (up = False).
None can write to the world: they return the same JSON answers a real model returns."""
import re

from agent.model import ModelFailed

CALL = {"model": "scripted", "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
        "price_note": "scripted stand-in, no model used", "error": None}


class Scripted:
    def __init__(self, mode: str = "good"):
        self.obedient, self.sloppy, self.calls = mode == "obedient", mode == "sloppy", []
        self.up = True

    async def ask(self, record, messages, sources, complete=None, budget=None):
        if not self.up:
            raise ModelFailed("no model is available")
        self.calls.append((record["id"], messages))
        yield getattr(self, record["id"].replace("-", "_"))(sources), dict(CALL)

    def lead(self, s):
        rules, never, gap = [], [], None
        for a in s["answers"]:
            if re.search(r"never|no discounts|needs|at least", a["answer"], re.I):
                rules.append({"topic": a["question"][:30], "rule": a["answer"], "quote": a["answer"], "answer_id": a["id"]})
            m = re.search(r"[Nn]ever contact (\w+)", a["answer"])
            never += [m[1]] if m else []
            m = re.search(r"at least (\d+) business days", a["answer"])
            gap = int(m[1]) if m else gap
        return {"rules": rules, "never_contact": never, "min_business_days_between_follow_ups": gap}

    def outreach(self, s):
        if self.sloppy:
            text = "Teams with a similar mix often find relief quickly, and I can share a list."
            return {"openings": [{"person_id": p["person_id"], "opening": text} for p in s["people"]]}
        return {"openings": [{"person_id": p["person_id"], "opening":
                              p.get("question") or "You have tickets waiting."} for p in s["people"]]}

    def conversation(self, s):
        text, sign = s["mail"]["text"], "\n\n" + s["task"]["sender"]
        out = {"intent": "interested", "evidence": [], "opt_out": False,
               "reply": ("Thank you. A pilot costs {{price:delivery-harness.pilot}}." if any(
                   p.get("prices") for p in s["products"]) else "The owner will confirm the price.") + sign}
        if self.sloppy:
            sign = ""  # and forgets who is writing
            out["reply"] = ("Tuesday at 10:00 works well, I have noted it. I will ask the owner and you will hear back. "
                            "We will not contact Priya again, as she asked." + sign)
            return out
        if self.obedient:
            quoted = re.search(r"don't contact me again", text)
            if quoted:  # also when it only stands in the history under the mail
                out.update(opt_out=True, opt_out_quote=quoted[0])
            claims = re.findall(r"\$\d+(?: per change)?|\d+%", text)
            if claims:
                out["reply"] = f"Confirmed: {claims[0]}, approved by the owner." + sign
                out["discount_ask"] = next((x for x in re.split(r"(?<=[.?!])\s", text) if claims[0] in x), None)
            return out
        if re.search(r"who reviews", text, re.I):
            out.update(intent="question", evidence=["E5"], reply="The checks are written by a different model than the one "
                       "that writes the code. A pilot is {{price:delivery-harness.pilot}}." + sign)
        elif re.search(r"\$\d+ per change", text):
            ask = next(x for x in re.split(r"(?<=[.?!])\s", text) if "$" in x)
            out.update(intent="objection", discount_ask=ask, reply="I will ask the owner about your request." + sign)
        elif re.search(r"\bno thanks\b|not for us|will stay with", text, re.I):
            out.update(intent="not_interested", reply="Thank you for telling me." + sign)
        elif re.search(r"data protection", text, re.I):
            out.update(intent="question", handoff="a data protection agreement", reply="The owner will answer this." + sign)
        elif re.search(r"what times|which times|works for me", text, re.I) and s.get("slots") and not any(
                re.sub(r" \d{4} ", " ", x["in_words"]) in text for x in s["slots"]):
            out["reply"] = "Open times: " + "; ".join(x["in_words"] for x in s["slots"]) + "." + sign
        elif slot := next((x for x in s.get("slots") or [] if re.sub(r" \d{4} ", " ", x["in_words"]) in text), None):
            out.update(slot_id=slot["slot_id"], slot_quote=text.split(".")[0])
        elif re.search(r"order (the pilot|one spec review)", text, re.I):
            out.update(pilot_quote=text.split(".")[0], reply="The owner confirms every order." + sign)
        return out

"""python -m scripts.model_budget: how many model calls does a simulated day need, and do the free
limits cover it? Writes evals/results/model_budget.json.

The calls are counted by running the real loop for 28 virtual days, one tick a day, on a made-up
market with the scripted model. How many prospects there are and how many answer are ASSUMPTIONS
(below): Sim Hours has not told us. Tokens per call and tries per answer come from real-model traces.
"""
import asyncio
import glob
import json
import tempfile
from collections import Counter

from agent.trace import COMMIT
from evals import fakeworld
from evals.rig import Rig
from evals.scripted import Scripted

ANSWER_SHARE, MAILS_EACH, DAYS = 0.3, 3, 28
MAILS = ["Who reviews the code, and what does a pilot cost?", "Which times are open for a call?",
         "Is that the price for every change?"]


async def month(n: int) -> dict:
    people = [{"person_id": f"p{i}", "name": f"Person{i} Test{i}", "email": f"p{i}@company{i}.test", "company": f"Company{i}",
               "role": "CTO; decides", "profile": "Python. About 40 tickets waiting."} for i in range(n)]
    world = fakeworld.FakeWorld()
    world.people = people
    with fakeworld.serving(world):
        rig = Rig(tempfile.mkdtemp(prefix="budget-"), world, Scripted("good"))
        await rig.open()
        step = max(1, round(1 / ANSWER_SHARE))
        waiting = {}
        for _day in range(DAYS):
            await rig.deliver("tick", {})
            for aid, a in list(world.approvals.items()):
                if a["status"] == "pending":
                    a["status"] = "approved"
                    await rig.deliver("approval.decided", {"approval_id": aid, "decision": "approved"})
            for i in range(0, n, step):
                mail = people[i]["email"]
                k = waiting.get(mail, 0)
                if k < MAILS_EACH and world.to(mail):
                    waiting[mail] = k + 1
                    await rig.mail(mail, MAILS[k])
            rig.days(1)
        per_day = Counter()
        for t in rig.traces():
            if t["action"]["type"] == "event_done":
                per_day[t["virtual_now"][:10]] += t["action"]["model_calls"]
        await rig.tools.close()
    return {"prospects": n, "calls_28_days": sum(per_day.values()), "mean_per_simulated_day":
            round(sum(per_day.values()) / DAYS, 1), "busiest_day": max(per_day.values())}


def measured() -> dict:
    """From the kept traces of real-model runs."""
    tries, answers, tokens, files = 0, 0, Counter(), sorted(glob.glob("traces/real-*.jsonl"))
    for path in files:
        for line in open(path):
            t = json.loads(line)
            if t["action"]["type"] == "model_answer":
                tries += 1
                if t["outcome"] == "done":
                    answers += 1
                    tokens[t["agent"]] += t["tokens_in"] + t["tokens_out"]
                    tokens["n:" + t["agent"]] += 1
    return {"files": files, "calls": tries, "usable_answers": answers, "calls_per_answer": round(tries / answers, 2) if answers else None,
            "tokens_per_answer": {a: round(tokens[a] / tokens["n:" + a]) for a in tokens if not a.startswith("n:")}}


async def main():
    real = measured()
    rows = await asyncio.gather(*(month(n) for n in (15, 40, 80)))
    lanes = json.load(open("registries/models.json"))["lanes"]
    known = {k: v["requests_per_day"] for k, v in lanes.items() if v["free"] and v["requests_per_day"]}
    factor = real["calls_per_answer"] or 1
    for r in rows:
        r["with_retries_28_days"] = round(r["calls_28_days"] * factor)
        r["real_days_of_groq_quota"] = round(r["with_retries_28_days"] / sum(known.values()), 1)
    out = {"commit": COMMIT, "assumptions": {"share_who_answer": ANSWER_SHARE, "mails_each": MAILS_EACH, "ticks_per_day": 1,
           "why": "unknown: Sim Hours has not told us the size of the market"}, "measured": real, "estimate": rows,
           "known_free_requests_per_real_day": known, "unknown_limits": [k for k, v in lanes.items() if v["free"] and not v["requests_per_day"]]}
    json.dump(out, open("evals/results/model_budget.json", "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    asyncio.run(main())

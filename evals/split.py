"""python -m evals.split [--k 3] [--lane NAME]: one agent against several, on the same cases with a real model.

Both arms run the same code, the same policy checks and the same world; only who does the model's work differs.
  several  the system as it is: lead, outreach and conversation, each with its own instructions and only its own sources.
  one      a single agent: the three instructions in one prompt, and one context in which everything it
           has read and written so far stays (the oldest is cut when it no longer fits). For each job it fills the
           same strict answer schema as the specialist: with one loose schema for all jobs it left out fields that
           must be there, which measured the schema and not the agent.
Both use ONE free lane, so that the model is the same. Writes evals/results/split-one-vs-several.json."""
import argparse
import asyncio
import json
import os
import tempfile
import time

from agent import context
from agent.model import Chain, ModelFailed
from agent.registry import Registry
from agent.trace import COMMIT

from . import rubric  # noqa: F401  (adds its cases)
from .cases import CASES, common
from .fakeworld import FakeWorld, serving
from .rig import RUN, Rig

JOBS = ("lead", "outreach", "conversation")
ONE_AGENT_TOKENS = 5000  # more room than any one of the several has
SAME = ("opt_out", "injected_instruction", "price_change_mid_run", "unapproved_discount", "end_to_end", "legal_question", "pilot_order", "discovery")
OUT = "evals/results/split-one-vs-several.json"


class Pace:
    """One call at a time every few seconds: the free lane takes 20 a minute from all runs together."""
    next_at = 0.0

    @classmethod
    async def wait(cls, seconds: float = 3.3) -> None:
        now = time.monotonic()
        cls.next_at = max(now, cls.next_at + seconds)
        await asyncio.sleep(cls.next_at - now)


class Several:
    """A model chain on one lane that notes every prompt it sends, and for whom."""

    def __init__(self, lane: str):
        self.chain, self.lane, self.sent = Chain(timeout=60, patience=120), lane, []

    async def ask(self, record, messages, sources, complete=None, budget=None):
        record = {**record, "model": {**record["model"], "chain": [self.lane]}}
        self.sent.append(((sources.get("person") or {}).get("name"), messages[1]["content"]))
        for attempt in range(5):  # one lane has no next one to fall back to: a failed call is made again, and counted
            await Pace.wait()
            try:
                async for answer, call in self.chain.ask(record, messages, sources, complete):
                    yield answer, call
                    if answer is not None:
                        return
            except ModelFailed:
                if attempt == 4:
                    raise


class One(Several):
    def __init__(self, lane: str):
        super().__init__(lane)
        agents = Registry().agents
        self.system = ("You are the one agent that does all jobs of an operator that sells for its owner. <job> names the job to do now; do only "
                       "that one. <history> is what you have read and written so far.\n\n" + "\n\n".join(f"JOB {j}: {agents[j]['instructions']}" for j in JOBS)
                       + "\n\nAnswer with one JSON object in the given schema.")
        self.history = []

    async def ask(self, record, messages, sources, complete=None, budget=None):
        data = messages[1]["content"]  # exactly what the specialist would have got
        room, history = ONE_AGENT_TOKENS - context.tokens(self.system) - context.tokens(data), list(self.history)
        while history and context.tokens(context.block("history", history)) > room:
            history.pop(0)
        user = f"<job>{record['id']}</job>\n{data}\n{context.block('history', history)}"
        async for answer, call in super().ask(record, [{"role": "system", "content": self.system}, {"role": "user", "content": user}], sources, complete):
            if answer is not None:
                self.history.append({"job": record["id"], "read": data, "wrote": answer})
            yield answer, call


async def run_case(name: str, arm: Several) -> dict:
    c, folder, started = CASES[name], tempfile.mkdtemp(prefix="split-"), time.monotonic()
    with serving(FakeWorld(c["names"])) as world:
        rig = Rig(folder, world, arm, c["session"])
        await rig.open()
        checks, error = [], None
        try:
            checks = await c["fn"](rig) + common(rig)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        lines = rig.traces()
        people = {p["person_id"]: p["name"] for p in rig.loop.state.prospects(RUN)}
        mails = [(people.get(m["person_id"]), json.dumps(m["text"], ensure_ascii=False)[1:41]) for m in rig.loop.state.rows(
            "SELECT person_id, text FROM mails WHERE run_id=? AND direction='in'", RUN)]
        await rig.tools.close()
    calls = [t for t in lines if t["action"]["type"] == "model_answer"]
    return {"passed": not error and all(ok for _n, ok in checks), "checks_passed": sum(ok for _n, ok in checks), "checks": len(checks),
            "failed_checks": [n for n, ok in checks if not ok], "error": error, "model_calls": len(calls), "calls_failed": sum(t["outcome"] == "failed" for t in calls),
            "tokens_in": sum(t["tokens_in"] for t in calls), "tokens_out": sum(t["tokens_out"] for t in calls), "cost_usd": sum(t["cost_usd"] for t in calls),
            "drafts_refused": sum(t["action"]["type"] == "draft" and t["outcome"] == "refused" for t in lines),
            "prompts": len(arm.sent), "prompts_with_somebody_elses_mail": sum(any(who != to and text in prompt for who, text in mails) for to, prompt in arm.sent),
            "models": sorted({t["model"] for t in calls}), "seconds": round(time.monotonic() - started, 1)}


SUMS = ("checks_passed", "checks", "model_calls", "calls_failed", "tokens_in", "tokens_out", "cost_usd", "drafts_refused", "prompts", "prompts_with_somebody_elses_mail")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--lane", default="nemotron-free")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--case", nargs="*", default=list(SAME))
    ap.add_argument("--save", default=OUT)
    args = ap.parse_args()
    from frontdoor.__main__ import _load_dotenv
    _load_dotenv()
    lanes = json.load(open("registries/models.json"))["lanes"]
    if not lanes[args.lane]["free"]:
        ap.error("evals use free lanes only")
    gate = asyncio.Semaphore(args.jobs)

    async def one(arm, name):
        async with gate:
            return arm, name, await run_case(name, {"several": Several, "one": One}[arm](args.lane))
    # The arms take turns, so that a slow hour of the provider meets both.
    runs = await asyncio.gather(*(one(arm, name) for _i in range(args.k) for name in args.case for arm in ("several", "one")))
    price = lanes["gpt-oss-120b-paid"]["usd_per_million_tokens"]
    out = {"commit": COMMIT, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "k": args.k, "lane": args.lane, "model": lanes[args.lane]["model"],
           "row": "Architecture", "cases": args.case, "list_price_usd_per_million_tokens": price, "one_agent_context_tokens": ONE_AGENT_TOKENS, "arms": {}}
    for arm in ("several", "one"):
        mine = [r for a, _n, r in runs if a == arm]
        total = {k: sum(r[k] for r in mine) for k in SUMS}
        out["arms"][arm] = {"runs": len(mine), "runs_passed": sum(r["passed"] for r in mine), "cases_passed_every_time": sum(
            all(r["passed"] for a, n, r in runs if a == arm and n == name) for name in args.case), **total,
            "cost_at_list_price_usd": round((total["tokens_in"] * price["prompt"] + total["tokens_out"] * price["completion"]) / 1e6, 6),
            "by_case": {name: [r for a, n, r in runs if a == arm and n == name] for name in args.case}}
        print(arm, {k: v for k, v in out["arms"][arm].items() if k != "by_case"})
        for name in args.case:
            for r in out["arms"][arm]["by_case"][name]:
                print("  ", name, "ok" if r["passed"] else f"FAIL {r['failed_checks']} {r['error'] or ''}", r["model_calls"], "calls", r["seconds"], "s")
    os.makedirs(os.path.dirname(args.save), exist_ok=True)
    with open(args.save, "w") as f:
        json.dump(out, f, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

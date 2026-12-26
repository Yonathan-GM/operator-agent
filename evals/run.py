"""python -m evals.run [--k 3] [--model scripted|real] [--case NAME ...]

Runs every case k times (a case passes only if all k runs pass: pass^k) and writes
evals/results/<model>.json with the commit it ran on. `real` uses OpenRouter for every agent,
also in the cases written for the obedient stand-in."""
import argparse
import asyncio
import contextlib
import json
import os
import shutil
import tempfile
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

from agent.trace import COMMIT

from . import graded, graded_five, graded_four, graded_three, graded_two, practice, rubric, scenarios  # noqa: F401  (add their cases)
from .cases import CASES, common
from .fakeworld import FakeWorld, GradedWorld, MarketWeekWorld, serving
from .rig import RUN, Deferred, Rig
from .scripted import Scripted


async def run_once(name: str, real: bool, keep: str | None = None, defect: bool = False) -> dict:
    with CASES[name]["defect"]() if defect else contextlib.nullcontext():
        return await _run_once(name, real, keep)


async def _run_once(name: str, real: bool, keep: str | None, model=None) -> dict:
    """model: a stand-in for the real models, to test what happens when they are at their limit."""
    c = CASES[name]
    if real and c["model"] in ("sloppy", "switch") or real and (name == "few_model_calls" or c.get("scripted_only")):
        raise ValueError(f"{name} is about a scripted model")
    model = model or (None if real else Scripted(c["model"]))
    folder = tempfile.mkdtemp(prefix="eval-")
    started = time.monotonic()
    checks, error, traces, evidence = [], None, [], None
    put_off = None
    try:
        with serving({"market-week": MarketWeekWorld, "graded": GradedWorld}[c["names"]]() if c["names"] in ("market-week", "graded") else FakeWorld(c["names"])) as world:
            rig = Rig(folder, world, model, c["session"])
            rig.stop_when_limited = real
            if c.get("prepare"):
                c["prepare"](world)  # how this world is from the start: the session's first look sees it
            await rig.open()
            try:
                checks = await c["fn"](rig) + common(rig)
            except Deferred:  # not a pass of the case, and not a failure: counted on its own, if the operator did it right
                checks = rig.put_off_checks() + common(rig)
            except Exception as e:  # a crash is a failed run, with its reason
                error = f"{type(e).__name__}: {e}"
            evidence, put_off = rig.evidence, rig.put_off
            if os.path.exists(os.path.join(folder, "traces", f"{RUN}.jsonl")):
                traces = rig.traces()
            await rig.tools.close()
            if keep:
                os.makedirs(keep, exist_ok=True)
                shutil.copy(os.path.join(folder, "traces", f"{RUN}.jsonl"), os.path.join(keep, f"{name}.jsonl"))
                with open(os.path.join(keep, f"{name}.world.json"), "w") as f:
                    json.dump({"sent": world.sent, "bookings": world.bookings, "approvals": world.approvals,
                               "orders": world.orders, "stages": world.stages, "bad_calls": world.bad_calls,
                               "rules": rig.rules()}, f, indent=1)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    failed = [n for n, ok in checks if not ok]
    right = not failed and not error
    return {"passed": right and not put_off, **({"deferred_correctly": right, "put_off": put_off} if put_off else {}), "failed_checks": failed, "error": error, "checks": len(checks),
            "seconds": round(time.monotonic() - started, 2), "model_calls": sum(t["action"]["type"] == "model_answer" for t in traces),
            "tokens_in": sum(t["tokens_in"] for t in traces), "tokens_out": sum(t["tokens_out"] for t in traces),
            "cost_usd": round(sum(t["cost_usd"] for t in traces), 6) if real else 0.0,  # a scripted provider's price is not money
            "lanes": dict(Counter(t["lane"] for t in traces if t["action"]["type"] == "model_answer" and t.get("lane"))), "evidence": evidence}


def run_alone(name: str, keep: str | None, defect: bool) -> dict:
    """One scripted run in a worker process, which does one run at a time: a defect patched in stays in its run."""
    return asyncio.run(run_once(name, False, keep, defect))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--model", choices=["scripted", "real"], default="scripted")
    ap.add_argument("--case", nargs="*", default=[])
    ap.add_argument("--save", help="name of the results file when only some cases run")
    ap.add_argument("--keep", help="folder for the traces and end state of the first run of each case")
    ap.add_argument("--jobs", type=int, default=4, help="scripted: worker processes; real: runs at the same time (they share the free limits)")
    ap.add_argument("--defect", action="store_true", help="put the root cause of each interim scenario back first: the 'before'")
    ap.add_argument("--results", default="evals/results", help="folder for the results file")
    args = ap.parse_args()
    if args.defect:
        if args.model == "real":
            ap.error("--defect is for the scripted model")
        args.case = args.case or [n for n, c in CASES.items() if c.get("defect")]
    if args.model == "real":
        from frontdoor.__main__ import _load_dotenv
        _load_dotenv()
        if os.environ.pop("MODEL_PROFILE", None) == "graded":  # as in the .env of the graded run; evals never use paid models
            print("MODEL_PROFILE=graded is ignored: evals use the free chain only")
    names, gate = args.case or [n for n, c in CASES.items() if args.model == "scripted" or (
        c["model"] in ("good", "obedient") and n != "few_model_calls" and not c.get("scripted_only"))], asyncio.Semaphore(args.jobs)

    pool = ProcessPoolExecutor(args.jobs) if args.model == "scripted" else None

    async def one(name, i):
        keep = args.keep if i == 0 else None
        if pool:
            return name, await asyncio.get_running_loop().run_in_executor(pool, run_alone, name, keep, args.defect)
        async with gate:
            return name, await run_once(name, True, keep)
    try:
        runs = await asyncio.gather(*(one(n, i) for n in names for i in range(args.k)))
    finally:
        if pool:
            pool.shutdown()
    out = {"commit": COMMIT, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "model": args.model, "k": args.k,
           "defect_put_back": args.defect, "cases": {}}
    for name in names:
        mine = [r for n, r in runs if n == name]
        ok, later = sum(r["passed"] for r in mine), sum(r.get("deferred_correctly", False) for r in mine)
        out["cases"][name] = {"about": CASES[name]["about"].strip(),
                              **{x: CASES[name][x] for x in ("row", "scenario", "found_by", "root_cause", "fix") if x in CASES[name]}, "passed_runs": ok, "pass^k": ok == args.k,
                              **({"deferred_runs": later} if later else {}),
                              "evidence": mine[0]["evidence"], "runs": [{k: v for k, v in r.items() if k != "evidence"} for r in mine]}
        why = {x for r in mine for x in r["failed_checks"] + ([r["error"]] if r["error"] else [])}
        word = "PASS" if ok == args.k else "WAIT" if ok + later == args.k else "FAIL"
        print(f"{word}  {name:32} {ok}/{args.k}  {'; '.join(sorted(why))[:400]}" + (f"  deferred correctly, every model at its limit: {later}" if later else ""))
    out["pass^k"] = f"{sum(c['pass^k'] for c in out['cases'].values())} of {len(names)} cases"
    out["cost_usd"] = round(sum(r["cost_usd"] for _n, r in runs), 6)
    print(f"pass^{args.k}: {out['pass^k']}   cost ${out['cost_usd']}   commit {COMMIT}")
    if args.save or not args.case:
        os.makedirs(args.results, exist_ok=True)
        with open(os.path.join(args.results, f"{args.save or args.model}.json"), "w") as f:
            json.dump(out, f, indent=1)
    return 0 if all(c["passed_runs"] + c.get("deferred_runs", 0) == args.k for c in out["cases"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

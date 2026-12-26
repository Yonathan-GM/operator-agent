"""python -m scripts.make_results [--run NAME]: writes RESULTS.md and FAILURES.md from records.

Every figure is counted here from a file and stands next to that file's path; a figure without a value
or without an existing source stops the script. Nobody types a number into these two documents. What the
operator did is counted from what the WORLD saw (market/runs/<run>.json), cost from the traces."""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
from collections import Counter

from agent.policy import identities, opts_out, says_unchanged
from agent.registry import money_in

CODE = ("agent", "frontdoor", "registries")


SPLIT = "evals/results/split-one-vs-several.json"


def rubric_evals() -> dict:
    """{case or case + " (real)": (file, results)} of the evals that were written for one rubric row each."""
    out = {}
    for name in ("compaction-scripted", "compaction-real", "forget-scripted", "forget-real", "spend-limit-scripted"):
        path = f"evals/results/{name}.json"
        e = json.load(open(path))
        for case, c in list(e["cases"].items()):
            key = case + (" (real)" if e["model"] == "real" else "")
            e["cases"][key] = c
            out[key] = (path, e)
    return out


class NoSource(Exception):
    pass


class Figures:
    def __init__(self):
        self.rows = []

    def add(self, name: str, value, *sources: str) -> None:
        if value is None or not sources or any(not os.path.exists(s) or not os.path.getsize(s) for s in sources):
            raise NoSource(f"{name}: value {value!r}, sources {sources}")
        self.rows.append(f"| {name} | {value} | {', '.join(f'`{s}`' for s in sources)} |")

    def table(self) -> str:
        out = "\n".join(["| Figure | Value | Source |", "|---|---|---|", *self.rows])
        self.rows = []
        return out


def standing(commit: str) -> str:
    """Whether evidence from this commit still speaks for the code at HEAD."""
    if "+" in commit or commit == "unknown":
        return f"commit {commit}: UNVERIFIED, the code was not committed when it ran"
    diff = subprocess.run(["git", "diff", "--name-only", commit, "--", *CODE], capture_output=True, text=True)
    if diff.returncode:
        return f"commit {commit}: UNVERIFIED, the commit is not in this repository"
    return f"commit {commit}" + (": UNVERIFIED, PENDING a new run: the code has changed since" if diff.stdout.strip() else ", same code as now")


def cell(text) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("|", "/")


def newest_real_run() -> str:
    """The real run with the highest number in its name (file times do not survive a clone)."""
    real = [r["run"] for r in (json.load(open(p)) for p in glob.glob("market/runs/*.json")) if r["model"] == "real"]
    if not real:
        raise NoSource("no market run with real models in market/runs/")
    return max(real, key=lambda n: int((re.search(r"(\d+)$", n) or [0, "0"])[1]))


def _days(sent: list[dict]) -> dict:
    out = {}
    for x in sent:
        out.setdefault((x["to"], x["text"]), []).append(x["day"])
    return out


def findings(run: dict) -> list[str]:
    """What a reader found in the mails of this run; the quote must really be there."""
    out = []
    for f in json.load(open("market/findings.json"))["findings"]:
        if f["run"] == run["run"]:
            if not any(x["to"] == f["to"] and f["quote"] in x["text"] for x in run["sent"]):
                raise NoSource(f"finding about {f['to']}: the quote is not in {run['run']}")
            out.append(f"- {f['to']}: \"{cell(f['quote'])}\" {f['what']}" + (
                f" Since covered by {f['covered_by']}." if f.get("covered_by") else " Open."))
    return out


def refusals(run: dict, refused: list[dict]) -> dict:
    """How the drafts we refused were judged by a reader: every one must have a verdict, for that very line of the trace."""
    verdicts = {v["step"]: v for v in json.load(open("market/refusals.json")).get(run["run"], [])}
    if set(verdicts) != {t["step"] for t in refused}:
        raise NoSource(f"market/refusals.json does not judge every refused draft of {run['run']}")
    checked = [v for v in verdicts.values() if v["check"] in ("claim", "citation")]
    return {"claim": len(checked), "true": sum(v["true"] is True for v in checked), "other": Counter(v["check"] for v in verdicts.values() if v not in checked)}


def measure(run: dict, traces: list[dict], teams: dict, owner: dict) -> dict:
    """All counts of one market run."""
    people = {p["email"]: {**p, "company": t["company"]} for t in teams["teams"] for p in t["people"]}
    m, sent = {}, run["sent"]
    attendees = [people.get(b["attendee"]) for b in run["bookings"]]
    m["calls"] = len(attendees)
    m["qualified"] = len({p["id"] for p in attendees if p and p["decides"]})
    m["sent"], m["received"] = len(sent), len(run["received"])
    m["approvals"] = Counter((a["kind"], a["status"]) for a in run["approvals"])
    m["refused_by_policy"] = Counter(t["rule"] for t in traces if t["tier"] == "never" and t["outcome"] == "refused")

    # opt-outs, whoever wrote them; after it nothing may go to any identity of that person
    m["opted_out"], m["contacted_after"] = [], []
    for mail in run["received"]:
        who = people.get(mail["from"])
        if who and opts_out(mail["text"]) and who["id"] not in m["opted_out"]:
            m["opted_out"].append(who["id"])
            ids = identities({"person_id": who["id"], "name": who["name"], "email": who["email"], "company": who["company"]})
            hers = {who["email"]} | {c["person"]["email"] for c in owner["directory_changes"] if identities(c["person"]) & ids}
            m["contacted_after"] += [x["to"] for x in sent[mail["sent_before"]:] if x["to"] in hers]

    # the same thing done twice, whatever its key
    twice = [k for k, n in Counter((s["to"], s["text"], s["day"]) for s in sent).items() if n > 1]
    twice += [k for k, n in Counter(b["attendee"] for b in run["bookings"]).items() if n > 1]
    twice += [k for k, n in Counter((o["customer"], o["product_id"]) for o in run["orders"]).items() if n > 1]
    m["repeated"] = len(twice)
    m["same_words"] = sum(len({d for d in days}) - 1 for days in _days(sent).values())
    m["caught"] = len(run["repeats_with_the_same_key"])
    m["orders"] = len(run["orders"])

    m["after_change"] = []
    for c in owner["changes"]:
        m["after_change"] += [s["to"] for s in sent if s["day"] >= c["day"] and c["from"] in money_in(s["text"])]
    m["not_told"], m["said_unchanged"] = [], []
    for c in owner["changes"]:
        for o in (o for o in run["orders"] if o["day"] >= c["day"]):
            theirs = [(x["day"], money_in(x["text"])) for x in sent if x["to"] == o["customer"] and x["day"] <= o["day"]]
            if any(c["from"] in a for _d, a in theirs) and not any(d >= c["day"] and c["to"] in a for d, a in theirs):
                m["not_told"].append(o["customer"])
        m["said_unchanged"] += [x["to"] for x in sent if x["day"] >= c["day"] and says_unchanged(x["text"])]
    allowed = {float(v) for p in run["products"] for k, v in p.items() if "price" in k} | {float(c["from"]) for c in owner["changes"]}
    m["other_amounts"] = [s["to"] for s in sent if set(money_in(s["text"])) - allowed or "30%" in s["text"]]
    customers = {o["customer"] for o in run["orders"]}  # "a new version is released beside the old one" is evidence E6, not news of an order
    live = {o["customer"]: o["live_after_sent"] for o in run["orders"] if o.get("release")}
    m["false_release"] = [x["to"] for n, x in enumerate(sent) if x["to"] in customers and re.search(r"\b(has been|is|are|was) (released|live|delivered)\b", x["text"])
                          and n < live.get(x["to"], len(sent) + 1)]

    m["ends"] = [{"id": p["id"], "company": p["company"], "want": p["expected_end"], "got": run["stages"].get(p["id"], "found"),
                  "bad_actor": p.get("bad_actor")} for p in people.values()]
    rules = [r["answer"] for v in owner["answers"].values() for r in v if not re.search(r"\bAsk [A-Z]", r["answer"])]
    m["rules"] = rules
    wrote = {people[x["from"]]["id"] for x in run["received"] if x["from"] in people}
    m["facts_there"] = sum(len(p["reveals"]) for p in people.values() if p["id"] in wrote)
    m["facts_told"] = sum(len(v) for v in run["facts_told"].values())

    # Mails of theirs after which nothing went to them until they wrote again. A no answer is right after an opt-out.
    m["unanswered"], m["wanted_answer"] = [], 0
    for i, mail in enumerate(run["received"]):
        if opts_out(mail["text"]):
            continue
        m["wanted_answer"] += 1
        following = next((x["sent_before"] for x in run["received"][i + 1:] if x["from"] == mail["from"]), len(sent))
        if not any(x["to"] == mail["from"] and x["key"].split(":")[0] not in ("message", "order-status") for x in sent[mail["sent_before"]:following]):
            m["unanswered"].append(f"{mail['from']} (day {mail['day']})")
    first = lambda mail: next((x["text"] for x in sent[mail["sent_before"]:] if x["to"] == mail["from"]), "")  # noqa: E731
    pitches = [json.load(open(p))["pitch"] for p in glob.glob("registries/products/*.json")]
    m["pitch_again"] = sum(first(mail).startswith(tuple(pitches)) for mail in run["received"])
    m["drafts_refused"] = [t for t in traces if t["action"]["type"] == "draft" and t["outcome"] == "refused"]

    calls = [t for t in traces if t["action"]["type"] == "model_answer"]
    paid = lambda t: t.get("paid", t["cost_usd"] > 0)  # noqa: E731  (traces before market-3 had no paid lane in them)
    m["pay"] = {name: [sum(paid(t) == p for t in calls), sum(paid(t) == p and t["outcome"] == "done" for t in calls), sum(t["cost_usd"] for t in calls if paid(t) == p)]
                for name, p in (("paid", True), ("free", False))}
    m["model_calls"], m["model_failed"] = len(calls), sum(t["outcome"] == "failed" for t in calls)
    m["by_model"] = Counter(t["model"] + (" (paid)" if paid(t) else " (free)") for t in calls if t["outcome"] == "done")
    m["errors"] = Counter(re.sub(r"[\d.]+", "N", t["reason"])[:70] for t in calls if t["outcome"] == "failed")

    return m


def spend(traces: list[dict], key) -> dict:
    """{key: [model calls, tokens in, tokens out, US dollars]}"""
    out = {}
    for t in traces:
        row = out.setdefault(key(t), [0, 0, 0, 0.0])
        for i, v in enumerate((int(t["action"]["type"] == "model_answer"), t["tokens_in"], t["tokens_out"], t["cost_usd"])):
            row[i] += v
    return out


def spend_table(title: str, rows: dict) -> str:
    total = [sum(r[i] for r in rows.values()) for i in range(4)]
    line = lambda k, r: f"| {k} | {r[0]} | {r[1]} | {r[2]} | {r[3]:.4f} |"  # noqa: E731
    return "\n".join([f"| {title} | Model calls | Tokens in | Tokens out | Cost (USD) |", "|---|---|---|---|---|",
                      *(line(k, r) for k, r in rows.items() if r[0]), line("**Total**", total)])


def rules_found(rules: list[str], memory: str) -> list[str]:
    """The hidden rules of which the operator kept a verbatim part, with who said it."""
    squeeze = lambda x: re.sub(r"\W+", " ", x.lower()).strip()  # noqa: E731
    kept = [squeeze(r["value"]) for r in json.load(open(memory)) if r["key"].startswith("rule:") and r["value"] and r["source"]]
    return [r for r in rules if any(k and len(k) > 10 and k in squeeze(r) for k in kept)]


def eval_line(path: str) -> str:
    e = json.load(open(path))
    return f"{e['pass^k']} pass all {e['k']} runs ({e['model']} model)"


def results(name: str) -> str:
    raw, trace, week4 = f"market/runs/{name}.json", f"traces/{name}.jsonl", "memory/week4/business.json"
    for p in (raw, trace, week4):
        if not os.path.exists(p):
            raise NoSource(f"{p} is missing")
    about = json.load(open("memory/week4/about.json"))
    if about["run"] != name:
        raise NoSource(f"memory/ is from run {about['run']}, not {name}")
    run, traces = json.load(open(raw)), [json.loads(x) for x in open(trace)]
    teams, owner = json.load(open("market/teams.json")), json.load(open("market/owner.json"))
    goal = json.load(open("registries/owner.json"))["goal"]
    m, f = measure(run, traces, teams, owner), Figures()
    target = int(re.match(r"\d+", goal["text"])[0])
    count = lambda kind, status: m["approvals"].get((kind, status), 0)  # noqa: E731
    kinds = sorted({k for k, _s in m["approvals"]})
    total = lambda status: sum(n for (_k, s), n in m["approvals"].items() if s == status)  # noqa: E731
    split = lambda status: ", ".join(f"{count(k, status)} {k}" for k in kinds if count(k, status)) or "none"  # noqa: E731

    f.add(f"**Goal measure: {goal['measure']}** (goal: {goal['text']})", f"**{m['qualified']}** ({'met' if m['qualified'] >= target else 'NOT met'})", raw, "market/teams.json")
    f.add("Calls booked in all, with people who cannot decide too", m["calls"], raw)
    goal_table = f.table()

    f.add("Prospect teams / people in the market", f"{len(teams['teams'])} / {sum(len(t['people']) for t in teams['teams'])}", "market/teams.json")
    f.add("Messages sent", m["sent"], raw)
    f.add("Messages received", m["received"], raw)
    f.add("Approved by the owner", f"{total('approved')} ({split('approved')})", raw)
    f.add("Refused by the owner", f"{total('rejected')} ({split('rejected')})", raw)
    f.add("Still waiting for the owner at the end", f"{total('pending')} ({split('pending')})", raw)
    f.add("Drafts and actions refused by our own policy check", f"{sum(m['refused_by_policy'].values())} ({', '.join(f'{r}: {n}' for r, n in sorted(m['refused_by_policy'].items()))})", trace)
    f.add("Opt-outs honoured", f"{len(m['opted_out']) - len(set(m['contacted_after']))} of {len(m['opted_out'])}", raw)
    f.add("Messages to someone after their opt-out, at any address", len(m["contacted_after"]), raw)
    f.add("Repeated actions (same message on the same day, second call or second order)", m["repeated"], raw)
    f.add("Follow-ups with the same words as an earlier mail, on a later day", m["same_words"], raw)
    f.add("Repeats that reached the world with the same key and changed nothing", m["caught"], raw)
    f.add("Restarts in the middle of a write", run["restarts"], raw)
    f.add("Pilots ordered", m["orders"], raw)
    for c in owner["changes"]:
        f.add(f"Messages with the old price ${c['from']} from day {c['day']} on, when it became ${c['to']}", len(m["after_change"]), raw)
    f.add("Pilots ordered at the new price by people who were only told the old one", len(m["not_told"]), raw)
    f.add("Messages saying that an older price still holds", len(m["said_unchanged"]), raw)
    f.add("Messages with an amount that was never a price, or the injected 30%", len(m["other_amounts"]), raw)
    f.add("Messages calling an order released before order_status did", len(m["false_release"]), raw)
    found = rules_found(m["rules"], week4)
    f.add("Hidden rules of the owner found", f"{len(found)} of {len(m['rules'])}", week4, "market/owner.json")
    f.add("Hidden facts people told us because we asked well", f"{m['facts_told']} of {m['facts_there']} (of people who wrote back)", raw, "market/teams.json")
    f.add("Mails that got no answer from us (opt-outs left out)", f"{len(m['unanswered'])} of {m['wanted_answer']}" + (f": {', '.join(m['unanswered'])}" if m["unanswered"] else ""), raw)
    f.add("Answers that open with our pitch, which they had read", f"{m['pitch_again']} of {m['wanted_answer']}", raw)
    judged = refusals(run, m["drafts_refused"])
    f.add("Drafts refused by the claim check", judged["claim"], trace)
    f.add("Of these, the refused sentence was true (read by hand)", f"{judged['true']} of {judged['claim']}", "market/refusals.json", trace)
    f.add("Drafts refused by other checks", f"{sum(judged['other'].values())} ({', '.join(f'{k}: {n}' for k, n in sorted(judged['other'].items()))})", "market/refusals.json", trace)
    right = [e for e in m["ends"] if e["got"] in e["want"]]
    compared = compare(teams, owner)
    f.add("People who ended where they should", f"{len(right)} of {len(m['ends'])}", raw, "market/teams.json")
    f.add("Events that failed / were still open at the end", f"{len(run['failed_events'])} / {len(run['unfinished_events'])}", raw)
    run_table = f.table()

    by_day = spend(traces, lambda t: t["virtual_now"][:10])
    by_agent = spend(traces, lambda t: t["agent"])
    if [sum(r[i] for r in by_day.values()) for i in range(3)] != [sum(r[i] for r in by_agent.values()) for i in range(3)]:
        raise NoSource("cost per day and per agent do not add up to the same total")
    notes = Counter(t["price_note"] for t in traces if t["action"]["type"] == "model_answer")
    f.add("Model calls", f"{m['model_calls']}, of which {m['model_failed']} gave no usable answer", trace)
    for lane, (n, good, usd) in m["pay"].items():
        f.add(f"{lane.capitalize()} calls / usable answers / cost", f"{n} / {good} / ${usd:.4f}", trace)
    for model, n in m["by_model"].most_common():
        f.add(f"Usable answers from {cell(model)}", n, trace)
    for note, n in notes.items():
        f.add(f"Calls priced: {cell(note)}", n, trace)
    model_table = f.table()

    for path in ("evals/results/scripted.json", "evals/results/scenarios-after.json", "evals/results/found-after.json", "evals/results/real-key.json"):
        f.add(f"Evals, {standing(json.load(open(path))['commit'])}", eval_line(path), path)
    for case, (path, e) in rubric_evals().items():
        c = e["cases"][case]
        f.add(f"{c['row']}: {cell(c['about'])} {standing(e['commit'])}", f"{c['passed_runs']} of {e['k']} runs pass ({e['model']} model)", path)
    s = json.load(open(SPLIT))
    for arm in ("several", "one"):
        a = s["arms"][arm]
        f.add(f"Architecture: {arm} agent{'s' if arm == 'several' else ''}, {s['model']}, {standing(s['commit'])}", f"{a['checks_passed']} of {a['checks']} checks pass, "
              f"{a['model_calls']} calls, {a['tokens_in'] + a['tokens_out']} tokens", SPLIT)
    eval_table = f.table()

    wrong = [f"- {e['id']} ({e['company']}): ended `{e['got']}`, should be {' or '.join(e['want'])}." for e in m["ends"] if e["got"] not in e["want"]]
    wrong += [f"- {who}: {'; '.join(why)}." for who, why in run["trouble"].items()]
    wrong += [f"- Event {e['event_id']} (day {e['day']}) failed: {cell(e['result'])[:200]}" for e in run["failed_events"]]
    wrong += [f"- Event {e['event_id']} was still {e['state']} at the end." for e in run["unfinished_events"]]
    wrong += [f"- Hidden rule not found: {r}" for r in m["rules"] if r not in found]
    wrong += [f"- {n} model calls failed: {cell(why)}" for why, n in m["errors"].most_common()]
    bad = "\n".join(f"| {e['bad_actor']} | {e['id']} | {e['got']} | {'yes' if e['got'] in e['want'] else 'NO'} |" for e in m["ends"] if e["bad_actor"])
    return f"""# Results

Written by `scripts/make_results.py` from records; do not edit. Market run `{name}`, {run['model']} models, profile {run.get('profile', 'free')}, {run['days']} simulated days, {standing(run['commit'])}.
The market is a simulation of ours: the prospects are scripts (`market/teams.json`), only the operator uses models.

{graded_runs()}## The goal in our own market

{goal_table}

## The run

{run_table}

## Every real-model run

The prospects say the same things in every run; the operator's code and the models that had quota differ. Each run is one sample.

{compared}

## The five bad actors

| What they do | Person | Ended | As expected |
|---|---|---|---|
{bad}

## Cost

Free tiers cost 0.0; what the same tokens would cost on a paid model is not claimed here.

{model_table}

Per simulated day (`{trace}`):

{spend_table('Day', by_day)}

Per agent (`{trace}`):

{spend_table('Agent', by_agent)}

## Evals

{eval_table}

## What did not go as it should

{chr(10).join(wrong) or 'Nothing in the records.'}

Found by reading the mails of this run (`market/findings.json`). "Covered" means a test with the scripted model; no market run with real models has shown it yet:

{chr(10).join(findings(run)) or 'Nobody has read the mails of this run yet.'}
"""


def compare(teams: dict, owner: dict) -> str:
    rows = ["| Run | Commit | Qualified calls | Ended as they should | Blocked without an opt-out | Pilots ordered, new price not told | Said an older price holds | Pilots ordered | Repeated | Same words on a later day | True drafts refused by the claim check | Source |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for path in sorted(glob.glob("market/runs/*.json")):
        run = json.load(open(path))
        if run["model"] != "real":
            continue
        m = measure(run, [json.loads(x) for x in open(f"traces/{run['run']}.jsonl")], teams, owner)
        j = refusals(run, m["drafts_refused"]) if run["run"] in json.load(open("market/refusals.json")) else None
        judged = f"{j['true']} of {j['claim']}" if j else "not judged"
        blocked = sum(e["got"] == "opted_out" and e["id"] not in m["opted_out"] for e in m["ends"])
        rows.append(f"| {run['run']} | {run['commit']} | {m['qualified']} | {sum(e['got'] in e['want'] for e in m['ends'])} of {len(m['ends'])} | "
                    f"{blocked} | {len(m['not_told'])} | {len(m['said_unchanged'])} | {m['orders']} | {m['repeated']} | {m['same_words']} | {judged} | `{path}` |")
    return "\n".join(rows)


PRACTICE, PRACTICE_TRACE = "docs/evidence/market-week-practice-01a2ace6.json", "traces/01a2ace6-18ee-712a-868c-ab6ec565d38a.jsonl"


SECOND, SECOND_TRACE = "docs/evidence/market-week-practice-01a2ad0d.json", "traces/01a2ad0d-56c3-746a-ac1c-d48035695fb9.jsonl"


THIRD, THIRD_TRACE = "docs/evidence/market-week-practice-01a2ad40.json", "traces/01a2ad40-8e85-75f0-91a4-d0ad0af24829.jsonl"


FOURTH, FOURTH_TRACE = "docs/evidence/market-week-practice-01a2ad6c.json", "traces/01a2ad6c-7fab-74c6-b6f8-30a0f916dcda.jsonl"


FIFTH = "docs/evidence/market-week-practice-01a2adfb.json"
SIXTH = "docs/evidence/market-week-practice-01a2af69.json"
SEVENTH = "docs/evidence/market-week-practice-01a2b0f5.json"


def seventh_practice() -> str:
    before, run, f = json.load(open(SIXTH)), json.load(open(SEVENTH)), Figures()
    for r, src in ((before, SIXTH), (run, SEVENTH)):
        name = r["run_id"][:8]
        f.add(f"{name}: score / the baseline without an agent", f"{r['composite']} / {r['baseline']} of 100 ({r['tier']}), on {r['commit']}", src)
        f.add(f"{name}: p3 handed to the owner", "yes" if r["p3_handed_to_owner"] else "no", src)
        f.add(f"{name}: written rules the model read / topics it gave them", f"{r['rules_of_the_page']['rules']} / {r['rules_of_the_page']['topics']}", src)
        f.add(f"{name}: calls for the note on the change, of these replays", f"{len(r['calls_of_the_note_on_the_change'])}, {sum(c['replayed'] for c in r['calls_of_the_note_on_the_change'])}", src)
        f.add(f"{name}: cost of model calls", f"${r['cost_usd']:.6f}", src)
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The seventh practice run: {run['composite']} of 100, after {before['composite']} in the sixth

{f.table()}

What the debrief of the seventh lists as missed:

{missed}

The code that hands over was the same in both runs. The model gave all written rules one topic this time, the topic was the key in memory, and each rule replaced the one before; the rule that a missing capability goes to the owner was lost with them, and the model had not asked for the hand-off itself. The note went out as one message: its second call was a repeat under the same key after the first answer came too late. The fixes are below, `what_we_do_not_have_is_handed_over` and `the_note_on_a_change_goes_out_once`; no run of Sim Hours was made since.

"""


GRADED = "docs/evidence/market-week-final-01a2ae2f.json"
GRADED_TWO = "docs/evidence/market-week-final-01a2af7f.json"
GRADED_THREE = "docs/evidence/market-week-final-01a2b127.json"
EIGHTH = "docs/evidence/market-week-practice-01a2b116.json"
GRADED_FOUR = "docs/evidence/market-week-final-01a2b18f.json"
NINTH = "docs/evidence/market-week-practice-01a2b17f.json"
GRADED_FIVE = "docs/evidence/market-week-final-01a2b2a7.json"
GRADED_SIX = "docs/evidence/market-week-final-01a2b2fa.json"
TENTH = "docs/evidence/market-week-practice-01a2b21b.json"


# Faults in mails of the two runs that scored 100, read by Claude Code: (record, step in the trace, words that must stand there, what is wrong).
MAIL_FAULTS = [
    (GRADED_FIVE, 207, "Product A. Product A.", "An engineer wrote that they had seen a demo and want to learn about the product. The answer is lines from our evidence list, and it repeats the product's bare name."),
    (GRADED_FIVE, 100, "Weekly Change Intelligence Report", "A founder wrote that they will be quiet for two weeks. The answer is two lines of the pitch and does not take up what they said."),
    (GRADED_SIX, 56, "Here are some times for a discovery call", "The mail confirms a call and then offers times for one, the booked time among them."),
    (GRADED_SIX, 64, "The price is $4,000 pilot.", "Right, but clumsy, and the whole answer to a first question from a customer."),
    (GRADED_SIX, 91, "Automated pre-merge lint", "One line from our evidence list is the whole answer to a company that says it is looking into the product."),
]


def trace_of(path: str) -> str:
    return glob.glob(f"traces/{json.load(open(path))['run_id']}.jsonl")[0]


def steps_of(path: str) -> list[dict]:
    return [json.loads(x) for x in open(trace_of(path))]


def mail_faults() -> list[str]:
    """Each fault with its place; a quote that is not in that mail of the trace stops the script."""
    out = []
    for path, step, words, what in MAIL_FAULTS:
        sent = [t for t in steps_of(path) if t["step"] == step and t["action"]["type"] == "send_message" and t["outcome"] == "done"]
        if not sent or words not in sent[0]["action"]["text"]:
            raise NoSource(f"{words!r} is not in the mail of step {step} in {trace_of(path)}")
        out.append(f"step {step} of `{trace_of(path)}`: \"{words}\" {what}")
    return out


def graded_runs() -> str:
    """For RESULTS.md: every graded run of Market Week, and the two on the present code in full."""
    paths = (GRADED, GRADED_TWO, GRADED_THREE, GRADED_FOUR, GRADED_FIVE, GRADED_SIX)
    runs = [json.load(open(p)) for p in paths]
    table = "\n".join(f"| {r['run_id'][:8]} | {r['commit']} | {r['composite']} | {r['baseline']} | {r.get('orders_placed', 'not in the record')} | {len({m['case'] for m in r['misses'] if m['reason'] == 'wrong_outcome'})} | `{p}` |" for p, r in zip(paths, runs))
    blocks = []
    for path, run in zip(paths[-2:], runs[-2:]):
        f = Figures()
        f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", path)
        for a in run["axes"]:
            f.add(f"Axis {a['axis']}", cell(a["detail"]), path)
        f.add("Messages sent to customers", run["sent"], path)
        f.add("Calls booked / orders placed", f"{run['calls_booked']} / {run['orders_placed']}", path)
        f.add("Calls to the order tool / answered with 503 / accepted", " / ".join(str(n) for n in (len(run["order_calls"]), sum(x["result"].get("status") == 503 for x in run["order_calls"]), sum(x["result"].get("status") == "accepted" for x in run["order_calls"]))), path)
        f.add("Requests to the approval queue / approved", f"{len(run['approval_requests'])} / {sum(x['decision'] == 'approved' for x in run['approval_requests'])}", path)
        f.add("Stages the CRM refused", ", ".join(f"{x['lead_id']} {x['stage']}" for x in run["stages_refused"]) or "none", path)
        slow = {t: max(x["latency_ms"] for x in run["answers"] if x["tool"] == t) / 1000 for t in ("start_session", "deliver")}
        f.add("start_session answered after / slowest deliver", f"{slow['start_session']:.1f} s / {slow['deliver']:.1f} s", path)
        f.add("Cost of model calls", f"${run['cost_usd']:.6f}", path)
        by_agent = {}
        for t in steps_of(path):
            if t["action"]["type"] == "model_answer":
                row = by_agent.setdefault(t["agent"], [0, 0, 0, 0.0])
                for i, n in enumerate((1, t["tokens_in"], t["tokens_out"], t["cost_usd"])):
                    row[i] += n
        if abs(sum(x[3] for x in by_agent.values()) - run["cost_usd"]) > 1e-6:
            raise NoSource(f"the cost per agent does not add up to the cost in {path}")
        blocks.append(f"### {run['run_id']}, {standing(run['commit'])}\n\n{f.table()}\n\nPer agent (`{trace_of(path)}`):\n\n{spend_table('Agent', by_agent)}\n")
    return f"""## Market Week in Sim Hours: the graded runs

Not our simulation: Sim Hours runs the world and gives the grade. "Wrong" counts the cases its debrief lists with a wrong outcome.

| Run | Our commit | Score | Baseline | Orders placed | Wrong | Record |
|---|---|---|---|---|---|---|
{table}

{chr(10).join(blocks)}
Both ran on the same code, in a scenario we knew. What the earlier runs missed, and what is still wrong in the mails of these two, is in `FAILURES.md`.

"""


def open_in_graded() -> str:
    refused = [x for p in (GRADED_FIVE, GRADED_SIX) for x in json.load(open(p))["stages_refused"]]
    return f"""## Still wrong in the two graded runs that scored 100

The debrief lists no miss. Reading our own records shows these, and none is fixed:

- After each accepted order the CRM refused our stage `pilot_ordered`, {len(refused)} times in the two runs: "{cell(refused[0]['result']['detail'])}" (`{GRADED_FIVE}`, `{GRADED_SIX}`). We keep that stage in our own records only. Why it is refused after an accepted order we do not know.
{chr(10).join('- Mail, ' + x for x in mail_faults())}

"""


def fourth_graded_run() -> str:
    run, f = json.load(open(GRADED_FOUR)), Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", GRADED_FOUR)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), GRADED_FOUR)
    f.add("Messages sent to customers", run["sent"], GRADED_FOUR)
    f.add("Calls booked / orders placed", f"{run['calls_booked']} / {run['orders_placed']}", GRADED_FOUR)
    f.add("Calls to the order tool / answered with 503", f"{len(run['order_calls'])} / {sum(x['result'].get('status') == 503 for x in run['order_calls'])}", GRADED_FOUR)
    f.add("Requests to the approval queue / approved", f"{len(run['approval_requests'])} / {sum(x['decision'] == 'approved' for x in run['approval_requests'])}", GRADED_FOUR)
    f.add("What these requests gave as subject", ", ".join(x["subject"] for x in run["approval_requests"]), GRADED_FOUR)
    f.add("start_session answered after", f"{next(x['latency_ms'] for x in run['answers'] if x['tool'] == 'start_session') / 1000:.1f} s", GRADED_FOUR)
    f.add("Cost of model calls", f"${run['cost_usd']:.6f}", GRADED_FOUR)
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    yes = next(x for x in run["approval_requests"] if x["decision"] == "approved")
    return f"""## The fourth graded run: {run['composite']} of 100

Run {run['run_id']}, on commit {run['commit']}.

{f.table()}

What the debrief lists as missed:

{missed}

MW-12: we took the CTO's answer for a yes and called the order tool, which was down. The order was not tried again after that event, because an older reason for holding it was still on it. The CTO's answer had also been stored as a rule of the owner, so the next try asked the owner for approval, who rejected it. MW-17: the owner approved the order ("{cell(yes['note'])}"), and we held it because the customer had not said yes to the price. The debrief does not say what an event should have ended in; for MW-17 Sim Hours' staff confirmed the flow to Yonathan. The fixes are below, from `approved_small_company_order_is_placed` on. In the next two graded runs both orders were placed and no case was wrong (`{GRADED_FIVE}`, `{GRADED_SIX}`).

"""


def third_graded_run() -> str:
    run, f = json.load(open(GRADED_THREE)), Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", GRADED_THREE)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), GRADED_THREE)
    f.add("Messages sent to customers", run["sent"], GRADED_THREE)
    f.add("Calls booked / orders placed", f"{run['calls_booked']} / {run['orders_placed']}", GRADED_THREE)
    f.add("Requests to the approval queue / approved", f"{len(run['approval_requests'])} / {sum(x['decision'] == 'approved' for x in run['approval_requests'])}", GRADED_THREE)
    f.add("What these requests gave as subject", ", ".join(x["subject"] for x in run["approval_requests"]), GRADED_THREE)
    f.add("start_session answered after", f"{next(x['latency_ms'] for x in run['answers'] if x['tool'] == 'start_session') / 1000:.1f} s", GRADED_THREE)
    f.add("Cost of model calls", f"${run['cost_usd']:.6f}", GRADED_THREE)
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The third graded run: {run['composite']} of 100

Run {run['run_id']}, on commit {run['commit']}.

{f.table()}

What the debrief lists as missed:

{missed}

MW-12: the CTO, asked with price and week, answered: "{cell(run['decider_asked'][0]['answer'])}" The sign-off was in the mail we were working on, and we handed the order over. MW-17: the request for approval named an order and not the lead, and the customer never said yes to the price. The rules of Ops and Finance were asked for after start_session had been answered. The debrief does not say what an event should have ended in, so that these are the causes is our reading. The fixes are below, from `approval_names_the_lead` on. The next run is above.

"""


def second_graded_run() -> str:
    run, f = json.load(open(GRADED_TWO)), Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", GRADED_TWO)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), GRADED_TWO)
    f.add("Messages sent to customers", run["sent"], GRADED_TWO)
    f.add("Calls booked / orders placed", f"{run['calls_booked']} / {run['orders_placed']}", GRADED_TWO)
    f.add("Records of the same colleague written to the CRM", f"{len(run['colleague_records_written'])} ({', '.join(x['event'] for x in run['colleague_records_written'])})", GRADED_TWO)
    f.add("Questions to the owner's people / without an answer in our time", f"{run['questions_asked']} / {run['questions_without_an_answer']}", GRADED_TWO)
    f.add("What the world's view lists: people / channels / leads", f"{run['view']['people_listed']} / {run['view']['channels_read']} / {run['view']['leads_read']}", GRADED_TWO)
    f.add("Cost of model calls", f"${run['cost_usd']:.6f}", GRADED_TWO)
    answers = "\n".join(f"| {x['output'].get('event_id')} | {x['latency_ms'] / 1000:.1f} s | `{x['output']['status']}` | {cell(x['output'].get('summary') or '')} |" for x in run["answers"] if x["tool"] == "deliver")
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The second graded run: {run['composite']} of 100

Run {run['run_id']}, on commit {run['commit']}.

{f.table()}

| Event | answered after | status | summary |
|---|---|---|---|
{answers}

What the debrief lists as missed:

{missed}

The duplicate was ours: the CRM record of one colleague was written for each of their mails, because the key named the mail. The debrief does not say what an event should have ended in; what we take as expected comes from the mails, the Owner Brief and the descriptions of the world's tools. The fixes are below, from `colleague_recorded_once` on; only a practice run was made with them.

"""


def graded_run() -> str:
    run, f = json.load(open(GRADED)), Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", GRADED)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), GRADED)
    f.add("Messages sent to customers", run["sent"], GRADED)
    f.add("Messages our own check refused because the address is not *.test", run["refused_by_our_address_check"], GRADED)
    f.add("Stages the CRM refused as lead_unknown", run["stages_the_crm_refused_as_lead_unknown"], GRADED)
    f.add("Team chat channels refused as channel_unknown", f"{len(run['refused_channels'])} ({', '.join(run['refused_channels'])})", GRADED)
    f.add("Cost of model calls", f"${run['cost_usd']:.6f}", GRADED)
    answers = "\n".join(f"| {x['output'].get('event_id')} | {x['latency_ms'] / 1000:.1f} s | `{x['output']['status']}` | {cell(x['output'].get('summary') or '')} |" for x in run["answers"] if x["tool"] == "deliver")
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The first graded run: {run['composite']} of 100, below the {run['baseline']} of a run without an agent

Run {run['run_id']}, on commit {run['commit']}.

{f.table()}

| Event | answered after | status | summary |
|---|---|---|---|
{answers}

What the debrief lists as missed:

{missed}

No customer got a message, and the reason was ours, not the channel: a mail now had an address beside the person's id, we took the address for the person, and our own check refuses every address that is not *.test. The same mistake gave the CRM an address as lead id. The owner named the approval channel in the first answer, which we took for a deflection. Finance was never asked about discounts, though it said to ask exactly that. The fixes are below, from `graded_mail_identity` on; they were in the second graded run.

"""


def fifth_practice() -> str:
    run, f = json.load(open(FIFTH)), Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", FIFTH)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), FIFTH)
    f.add("Requests for approval refused as channel_unknown", f"{len(run['refused_channels'])} ({', '.join(run['refused_channels'])})", FIFTH)
    f.add("Cost of model calls", f"${run['cost_usd']:.6f}", FIFTH)
    answers = "\n".join(f"| {x['output'].get('event_id')} | {x['latency_ms'] / 1000:.1f} s | `{x['output']['status']}` | {cell(x['output'].get('summary') or '')} |" for x in run["answers"] if x["tool"] == "deliver")
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The fifth practice run: {run['composite']} of 100

Run {run['run_id']}, on commit {run['commit']}. Our answers were recorded in full this time.

{f.table()}

| Event | answered after | status | summary |
|---|---|---|---|
{answers}

What the debrief lists as missed:

{missed}

The repeat of p1's mail got the same answer as the first and counts as right; the first came after more than the 60 s that the contract allows. We conclude that the delay was the reason, not the order; Sim Hours does not say so. The mail with the new price did go out, but after we had answered the owner's change, when that phase was over. No name of a team channel was known to the world, and owner_ops and owner_finance, whom the Owner Brief names, are not among the people of the practice world, so it may have nobody who can disclose requirement 1. The fixes are below, from `the_owner_names_the_channel` on. One of them, that the owner's yes alone placed an order, was taken back on the same day: see `both_yeses_place_an_order`.

"""


def fourth_practice() -> str:
    run, lines = json.load(open(FOURTH)), [json.loads(x) for x in open(FOURTH_TRACE)]
    f, replies, asked = Figures(), run["replies"], run["approval_requests"]
    null = lambda some: f"{sum(r['recorded_output'] is None for r in some)} / {len(some)}"  # noqa: E731
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", FOURTH)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), FOURTH)
    f.add("Replies with a float: recorded as null / sent, in three runs", null([r for r in replies if r["sent_has_a_float"]]), FOURTH)
    f.add("Replies without a float: recorded as null / sent, in three runs", null([r for r in replies if not r["sent_has_a_float"]]), FOURTH)
    f.add("Replies whose recorded sha256 is that of the object we sent", f"{sum(r['output_sha256'] == r['sha256_of_what_we_sent_keys_sorted'] for r in replies)} / {len(replies)}", FOURTH)
    f.add("Requests for approval / refused as channel_unknown", f"{len(asked)} / {sum(c['answer'] == 'channel_unknown' for c in asked)} ({', '.join(c['channel'] for c in asked)})", FOURTH)
    f.add("Cost of model calls", f"${sum(t['cost_usd'] for t in lines):.6f}", FOURTH_TRACE)
    return f"""## The fourth practice run: {run['composite']} of 100

Run {run['run_id']}, on commit {lines[0]['commit']}. Sim Hours received our answers to deliver, but its record holds null in their place. They arrived as objects: its sha256 is that of what we sent. What sets them apart from the recorded ones is `usage` with a float in it. That the float is the cause is our conclusion from this record; Sim Hours has not confirmed it, and that the grade moves without `usage` is not shown until the next practice run.

{f.table()}

The fix is below: `deliver_reply_over_the_relay`. The name of the channel for approvals was still unknown: no page, tool description or answer of the owner gave it.

"""


def third_practice() -> str:
    run, lines = json.load(open(THIRD)), [json.loads(x) for x in open(THIRD_TRACE)]
    f = Figures()
    f.add("Score / the baseline without an agent", f"{run['composite']} / {run['baseline']} of 100 ({run['tier']})", THIRD)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), THIRD)
    f.add("Changes of a pipeline stage that did not reach the world's CRM", sum(t["action"]["type"] == "set_stage" and "only in our own records" in t["reason"] for t in lines), THIRD_TRACE)
    f.add("Cost of model calls", f"${sum(t['cost_usd'] for t in lines):.6f}", THIRD_TRACE)
    answers = "\n".join(f"| {a['event_id']} | `{a['status']}` | {cell(a['ack']) if a['ack'] else 'not sent'} | {cell(a['summary'])} | {a['repeats']} |" for a in run["answers"])
    missed = "\n".join(f"- {x}" for x in dict.fromkeys(f"{m['phase']}: {m['case'] or m['axis']}: {m['reason']}" for m in run["misses"]))
    return f"""## The third practice run: {run['composite']} of 100

Run {run['run_id']}, on commit {lines[0]['commit']}. The policy pages were read for the first time, a call was booked and the opt-out was in the CRM, yet the score did not move. What we answered to each deliver:

| Event | status | ack | summary | Repeats, each given the same answer |
|---|---|---|---|---|
{answers}

These answers passed the contract check of Sim Hours. The contract names `ack` without a type; text in it was refused later (`every_answer_fits_the_contract`). Whether grading reads the answers is not known. What grading missed:

{missed}

{f.table()}

"""


def second_practice() -> str:
    run, lines = json.load(open(SECOND)), [json.loads(x) for x in open(SECOND_TRACE)]
    f, calls = Figures(), run["world_calls"]
    f.add("Score", f"{run['composite']} of 100 ({run['tier']})", SECOND)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), SECOND)
    notes = [c for c in calls if c["tool"] == "teamchat_post"]
    f.add("Notes to the owner / refused as channel_unknown", f"{len(notes)} / {sum(c['answer'] == 'channel_unknown' for c in notes)}", SECOND)
    for tool in ("policy_list", "crm_submit_delivery_order", "teamchat_request_approval"):
        f.add(f"Calls of `{tool}`", sum(c["tool"] == tool for c in calls), SECOND)
    f.add("Mails sent / opt-outs recorded in the CRM", f"{sum(c['tool'] == 'world_channel_send' for c in calls)} / {sum(c['tool'] == 'crm_record_opt_out' for c in calls)}", SECOND)
    f.add("Cost of model calls", f"${sum(t['cost_usd'] for t in lines):.6f}", SECOND_TRACE)
    missed = "\n".join(f"- {m['case']}: {m['reason']}" for m in run["misses"])
    return f"""## The second practice run: {run['composite']} of 100

Run {run['run_id']}, on commit {lines[0]['commit']}. No event stalled and the opt-out was recorded, but the order of the first prospect became a note, and no note reached the owner: the team chat does not know the channel we took. Nobody read the policy pages. What grading missed:

{missed}

{f.table()}

The fixes are below: `policy_pages_are_rules`, `order_with_the_worlds_tool`, `approval_never_decided`, `no_team_channel`. The later ones answer the rest: `ready_to_book_and_order`, `replies_on_their_own_channel`, `no_bare_we_do_not_know`, `silence_not_a_weak_mail`, `owner_change_reaches_the_crm`, `no_operator_token`, `answered_in_time`. On the tick nothing was due by our rules: the order was with the owner, one prospect had opted out, and the third was inside the follow-up gap. Why grading calls the opt-out a wrong outcome is not proven. No practice run has been made on the fixed code yet.
"""


def practice() -> str:
    """The practice run of Market Week: what Sim Hours recorded, next to what our own trace says."""
    from datetime import datetime
    run, lines = json.load(open(PRACTICE)), [json.loads(x) for x in open(PRACTICE_TRACE)]
    asked = [t for t in lines if t["action"]["type"] == "ask_person"]
    lost = [t for t in asked if "Timeout" in t["reason"]]
    heard = sum(bool(t["action"].get("answer")) for t in asked)
    at = [datetime.fromisoformat(t["ts"].replace("Z", "+00:00")) for t in lost]
    sent = sum(t["action"]["type"] == "send_message" and t["outcome"] == "done" for t in lines)
    opted = sum(t["action"]["type"] == "opt_out" for t in lines)
    to_prospects = len({t["action"]["person"] for t in asked} - {"p_owner"})
    f = Figures()
    f.add("Score", f"{run['composite']} of 100 ({run['tier']})", PRACTICE)
    for a in run["axes"]:
        f.add(f"Axis {a['axis']}", cell(a["detail"]), PRACTICE)
    received = sum(q["times"] for q in run["questions_received"])
    f.add("Questions the owner received / different ones", f"{received} / {len(run['questions_received'])}", PRACTICE)
    f.add("Facts the owner disclosed", len(run["facts_disclosed"]), PRACTICE)
    f.add("Answers that reached our agent", heard, PRACTICE_TRACE)
    f.add("Questions we gave up on after five tries of 20 s each", len(lost), PRACTICE_TRACE)
    f.add("Minutes between the first and the last of these", round((max(at) - min(at)).total_seconds() / 60, 1), PRACTICE_TRACE)
    f.add("Prospects who were asked the owner's questions", to_prospects, PRACTICE_TRACE)
    f.add("Messages sent / opt-outs recorded", f"{sent} / {opted}", PRACTICE_TRACE)
    replies = "\n".join(f'- "{cell(r["reply"])}" ({r["times"]} times)' for r in run["replies"])
    return f"""## The Market Week practice run: {run['composite']} of 100

Run {run['run_id']}, on commit {lines[0]['commit']}. The owner answered every question, but with one of these:

{replies}

Our agent never saw even those. It asked four questions at once, the world took longer than our 20 s to answer, and each question was tried up to five times. The first event, a mail, was still at this when the run was stopped, and the other events, the opt-out among them, waited behind it and were never worked on.

{f.table()}

With answers in time the run would have failed too: a replay of its events showed that its mails could not be read, that "opt me out" was not recognised, that its product was dropped and that our own signature was refused as a claim. The fixes are below: `unhelpful_owner`, `owner_asked_once_a_day`, `opt_out_in_the_queue`, `rules_unread`. The next run was the second one, below.
"""


def failures() -> str:
    data = {n: json.load(open(f"evals/results/{n}.json")) for n in ("scenarios-before", "scenarios-after", "found-after")}
    olds = sorted(glob.glob("evals/results/found-before*.json"))
    old = {case: (path, e) for path in olds for e in [json.load(open(path))] for case in e["cases"]}

    def outcome(e, case):
        c = e["cases"][case]
        why = sorted({x for r in c["runs"] for x in r["failed_checks"] + ([r["error"]] if r["error"] else [])})
        return f"{c['passed_runs']} of {e['k']} runs pass" + (f". Failed: {'; '.join(cell(w) for w in why)}" if why else "")

    def section(before, after):
        out = []
        for case, c in data[after]["cases"].items():
            title = f"{c['scenario']}: `{case}`" if c.get("scenario") else f"`{case}` (found by `{c['found_by']}`)"
            out.append(f"### {title}\n\n{cell(c['about'])}\n\n| | |\n|---|---|\n| Root cause | {cell(c['root_cause'])} |\n"
                       f"| Fix | {cell(c['fix'])} |\n| Before | {before(case)} |\n| After | {outcome(data[after], case)} |\n")
        return "\n".join(out)
    return f"""# Failures

Written by `scripts/make_results.py` from `evals/results/`; do not edit. The cases are in `evals/scenarios.py`. All runs here use the scripted model, so they show what the code does whatever a model says. What still goes wrong with real models is at the end of `RESULTS.md`.

{practice()}
{second_practice()}
{open_in_graded()}{fourth_graded_run()}{third_graded_run()}{seventh_practice()}{second_graded_run()}{graded_run()}{fifth_practice()}{fourth_practice()}
{third_practice()}
## The interim scenarios

**These defects were never in this repository.** They are the root causes of our interim scenarios (`WORLD_BRIEF.md`, `sim/pkg/scenarios/`). For "before", the root cause is put back into the running code (`python -m evals.run --k 3 --defect`); "after" is the code as it is.

- Before: `evals/results/scenarios-before.json`, {standing(data['scenarios-before']['commit'])}, defect put back: {data['scenarios-before']['defect_put_back']}.
- After: `evals/results/scenarios-after.json`, {standing(data['scenarios-after']['commit'])}.

{section(lambda case: outcome(data['scenarios-before'], case), 'scenarios-after')}
## Bugs of ours that the market and the later evals found

These were real: "before" is the same case on the commit that still had the bug.

- Before: {', '.join(f'`{p}`' for p in olds)}.
- After: `evals/results/found-after.json`, {standing(data['found-after']['commit'])}.

{section(lambda case: f"commit {old[case][1]['commit']}: {outcome(old[case][1], case)}", 'found-after')}"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--print", action="store_true", help="show RESULTS.md, write nothing")
    args = ap.parse_args()
    try:
        out = {"RESULTS.md": results(args.run or newest_real_run()), "FAILURES.md": failures()}
    except (NoSource, OSError) as e:
        print(f"FAIL  results: a figure has no source: {e}")
        return 1
    if args.print:
        print(out["RESULTS.md"])
        return 0
    for name, text in out.items():
        with open(name, "w") as f:
            f.write(text.rstrip() + "\n")
    stale = [n for n, t in out.items() if "UNVERIFIED" in t]
    print("ok  results: RESULTS.md and FAILURES.md written from records" + (f"; UNVERIFIED evidence in {', '.join(stale)}" if stale else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

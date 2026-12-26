"""python -m scripts.make_docs: writes README, ARCHITECTURE, CONTEXT, OFFER, RULES, AUTONOMY and CLAIMS from records.

The sentences are written here; every figure, rule, claim and trace id in them is read from registries/, traces/,
market/runs/, memory/ and evals/results/. A document stops with an error if a record, an eval case, a function or
a trace line it speaks of is not there. The market run is the one RESULTS.md reports."""
import json
import os
import re
import sys
from collections import Counter, defaultdict

from .make_results import EIGHTH, FIFTH, FOURTH, GRADED, GRADED_FIVE, GRADED_FOUR, GRADED_SIX, GRADED_THREE, GRADED_TWO, NINTH, PRACTICE, SECOND, SEVENTH, SIXTH, SPLIT, TENTH, THIRD, NoSource, mail_faults, measure, newest_real_run, refusals, rubric_evals, rules_found, standing, steps_of, trace_of
from .rubric_audit import audit

NOTE = "Written by `scripts/make_docs.py` from records; do not edit."


def load(path):
    with open(path) as f:
        return json.load(f)


class Records:
    def __init__(self):
        self.name = newest_real_run()
        self.trace, self.raw = f"traces/{self.name}.jsonl", f"market/runs/{self.name}.json"
        self.run, self.steps = load(self.raw), [json.loads(x) for x in open(self.trace)]
        self.owner = load("registries/owner.json")
        self.agents = {a: load(f"registries/agents/{a}.json") for a in ("lead", "research", "outreach", "conversation", "pilot-delivery")}
        self.products = {p: load(f"registries/products/{p}.json") for p in ("delivery-harness", "spec-review")}
        self.models, self.evals = load("registries/models.json"), load("evals/results/scripted.json")
        self.market = load("market/owner.json")
        self.m = measure(self.run, self.steps, load("market/teams.json"), self.market)
        self.split, self.rubric = load(SPLIT), rubric_evals()
        self.calls = [t for t in self.steps if t["action"]["type"] == "model_answer"]

    def passed(self, case: str) -> str:
        """An eval case, named only if it passes in the results file."""
        if not self.evals["cases"].get(case, {}).get("pass^k"):
            raise NoSource(f"eval {case} is not in evals/results/scripted.json, or does not pass")
        return f"`{case}`"

    def ids(self, want, n=3) -> list[str]:
        return [f"{self.name}:{t['step']}" for t in self.steps if want(t)][:n]


def code(path: str, name: str) -> str:
    if not re.search(rf"^\s*(async )?(def|class) {name}\b|^{name} = ", open(path).read(), re.M):
        raise NoSource(f"{path} has no {name}")
    return f"`{path}` ({name})"


def size(text: str, words: int, what: str) -> str:
    n = len(re.sub(r"[|`*#-]", " ", text).split())
    if n > words:
        raise NoSource(f"{what} is {n} words, over {words}")
    return text


# ---- the documents ------------------------------------------------------------------------------
def readme(r: Records) -> str:
    passing = sum(c["pass^k"] for c in r.evals["cases"].values())
    right = sum(e["got"] in e["want"] for e in r.m["ends"])
    return f"""# Operator agent

{NOTE}

An agent system that sells two services by mail for its owner, {r.owner['name']}. The goal: {r.owner['goal']['text']}. It finds
teams, writes to them, answers their replies, books calls and places pilot orders. The owner approves what must not
happen alone. All mail stays in a sandbox: every address ends in `.test`.

It runs behind a front door with the operator contract v1 (`docs/operator-contract-v1.pdf`): describe, start_session,
deliver, status, stop.

## Where it stands

| | | Record |
|---|---|---|
| Market run | {r.name}, {r.run['days']} simulated days, real models; {standing(r.run['commit'])} | `{r.raw}` |
| Graded runs in Sim Hours, the last two | {load(GRADED_FIVE)['composite']} and {load(GRADED_SIX)['composite']} of 100 (without an agent: {load(GRADED_SIX)['baseline']}) | `{GRADED_FIVE}`, `{GRADED_SIX}` |
| Qualified calls booked | {r.m['qualified']} (goal: {r.owner['goal']['text']}) | `{r.raw}` |
| People who ended where they should | {right} of {len(r.m['ends'])} | `{r.raw}` |
| Pilots ordered | {r.m['orders']} | `{r.raw}` |
| Evals, scripted model, {r.evals['k']} times each | {passing} of {len(r.evals['cases'])} pass; {standing(r.evals['commit'])} | `evals/results/scripted.json` |

The market run is our own simulation: its prospects are scripts. The graded runs are Sim Hours'. What is not proven is in `CLAIMS.md`.

## Run it

```
uv sync                                              # Python 3.11 or newer
cp .env.example .env                                 # then fill in the keys
.venv/bin/python -m frontdoor                        # the front door, with the relay if its key is set
.venv/bin/python -m evals.run --k 3 --results work/check   # evals, scripted model, no key needed
.venv/bin/python -m market.run --name dry --model scripted --out work/dry   # four simulated weeks
make check                                           # everything that must hold before a commit
```

`MODEL_PROFILE=graded` asks a paid model first, at most ${r.models['paid_usd_per_run']:g} a run. Without it only free models are used.

## Where to read

| File | What it answers |
|---|---|
| `ARCHITECTURE.md` | Which parts there are, and why |
| `CONTEXT.md` | What each agent sees, measured |
| `OFFER.md` | What we sell and may say about it |
| `RULES.md` | The owner's rules and what enforces each |
| `AUTONOMY.md` | What it does alone, with trace ids |
| `RESULTS.md` | What came out, and what it cost |
| `FAILURES.md` | What broke, before and after each fix |
| `CLAIMS.md` | What we claim, the known gaps, a note to the owner |
| `DECISIONS.md` | What we decided, and what proved wrong |

Code: `agent/` (the agents and the policy check), `frontdoor/` (the contract), `registries/` (owner, products, agents,
models), `market/` (the simulated market), `evals/`, `scripts/`, `sim/` (the Sim Hours world and scenarios).
"""


def architecture(r: Records) -> str:
    by_agent = defaultdict(lambda: [0, 0, 0.0])
    for t in r.calls:
        s = by_agent[t["agent"]]
        s[0], s[1], s[2] = s[0] + 1, s[1] + t["tokens_in"], s[2] + t["cost_usd"]
    why = {
        "lead": "Turns what the owner's people say into rules. It reads no customer mail, so nobody outside can write a rule.",
        "research": "Judges who we can help and who can decide. It is code: the directory's words decide.",
        "outreach": "Writes the openings of all messages of a day in one call. It never sees a mail from a customer, so a text in a mail cannot reach the others it writes to.",
        "conversation": "Answers one mail of one person. It sees that person only, so it cannot tell one customer about another.",
        "pilot-delivery": "Places an approved order and says what the order status shows. It is code: no model may say that something is released.",
    }
    rows = "\n".join(f"| {a} | {why[a]} | {'code' if not r.agents[a]['model']['chain'] else 'model'} | {by_agent[a][0]} | {by_agent[a][1]} | ${by_agent[a][2]:.4f} |" for a in r.agents)
    spec = [p["id"] for p in r.run.get("prospects", []) if p.get("product_id") == "spec-review"]
    spec_steps = r.ids(lambda t: "spec-review" in json.dumps(t["action"]) and t["action"]["type"] in ("fit", "hand_off", "submit_order"), 4)
    return size(f"""# Architecture

{NOTE} Figures: run {r.name}, `{r.trace}`.

## The path of one event

1. **Front door** ({code('frontdoor/tools.py', 'EventContext')}). `deliver` saves the event before it answers. An event id is
   never worked on twice; if the work takes longer, the answer is "deferred" and the work goes on.
2. **Loop** ({code('agent/loop.py', 'OperatorLoop')}). Code decides what is due: mails first, then follow-ups, people who can decide first.
3. **Context** ({code('agent/context.py', 'build')}). Each agent gets the sources its record names, within a size budget.
   Text from outside is quoted data, never instructions.
4. **Model** ({code('agent/model.py', 'Chain')}). Models read replies and draft text. They return JSON and have no tools.
5. **Policy check** ({code('agent/policy.py', 'check')}). Every action gets a tier: act, act-and-tell, wait-for-owner or never.
   Prices, claims, opt-outs and approvals are checked here, just before the action.
6. **Executor** ({code('agent/executor.py', 'Run')}). It writes the key of the action to the ledger, then calls the world, then notes
   the outcome. The key has no time in it, so a retry or a restart does nothing twice.
7. **Trace and memory** ({code('agent/state.py', 'State')}). Every step is a line in `traces/`; what we know has a source and a time.

## Agents and why they are apart

| Agent | Why it is its own agent | Done by | Model calls | Tokens in | Cost |
|---|---|---|---|---|---|
{rows}

{split_section(r)}

## One source for each fact

| Fact | Source | Read |
|---|---|---|
| Prices | the world's product registry, or the session ({code('agent/registry.py', 'Prices')}) | at each send |
| What we may claim | `registries/products/` | at each check |
| Opt-outs | memory, business scope ({code('agent/policy.py', 'identities')}: every address and name) | at each check |
| Rules | `registries/owner.json`, and what the owner's people said | at each check |
| What a customer said or agreed to | memory, their mail word for word ({code('agent/quoted.py', 'misquoted')}) | at each check |
| What was sent | the send ledger ({code('frontdoor/gate.py', 'WorldGate')}) | before each write |

## Two products, one code

`registries/products/spec-review.json` has its own pitch, fit words, questions and delivery channel (email, no order tool).
No branch of the code is for it; its name stands only in the word lists that read orders and claims. In this run it was handled in {', '.join(spec_steps) or 'no step'} (`{r.trace}`).

## In Sim Hours

The front door is reached over a relay: we call out and fetch each event ({code('frontdoor/relay.py', 'Relay')}). The world is one MCP server; its tools are matched to
our operations by name and fields ({code('agent/world.py', 'bind')}). Rules nobody gave us are asked for before the first event ({code('agent/discovery.py', 'briefing')}).

## Models

With `MODEL_PROFILE=graded` the paid lane is asked first, then the free ones; order and prices: `registries/models.json`.
A model that fails is replaced by the next. If none answers, the event stays open and the owner is told after a business day.

## Trade-offs

- **Checks in code use word lists.** They can be tested and explained, and they refuse some true sentences in unusual words.
- **Research by code** is cheap and cruder than a model.
- **SQLite and one process** make a restart simple. Two processes on one run are not supported.
- **Prospects are scripts**: two versions meet the same people, but nobody is persuaded.

Why each was chosen, and what proved wrong: `DECISIONS.md`.
""", 1000, "ARCHITECTURE.md (two pages)")


def split_section(r: Records) -> str:
    """One agent against several, as measured. The sentences follow the figures."""
    s, (a, b) = r.split, (r.split["arms"]["several"], r.split["arms"]["one"])
    tokens = lambda x: x["tokens_in"] + x["tokens_out"]  # noqa: E731
    more = lambda x, y: f"{abs(y / x - 1) * 100:.0f}% {'more' if y >= x else 'less'}"  # noqa: E731
    row = lambda name, f: f"| {name} | {f(a)} | {f(b)} |"  # noqa: E731
    table = "\n".join([
        "| | Several agents | One agent |", "|---|---|---|",
        row("Cases passed, all runs", lambda x: f"{x['runs_passed']} of {x['runs']}"), row("Checks passed", lambda x: f"{x['checks_passed']} of {x['checks']}"),
        row("Drafts our own checks refused", lambda x: x["drafts_refused"]), row("Model calls (failed)", lambda x: f"{x['model_calls']} ({x['calls_failed']})"),
        row("Tokens in / out", lambda x: f"{x['tokens_in']} / {x['tokens_out']}"), row("Cost, measured (free model)", lambda x: f"${x['cost_usd']:.4f}"),
        row("Cost of these tokens at our paid model's highest price", lambda x: f"${x['cost_at_list_price_usd']:.4f}"),
        row("Prompts that held a mail of another customer", lambda x: f"{x['prompts_with_somebody_elses_mail']} of {x['prompts']}")])
    better = a["checks_passed"] / a["checks"] - b["checks_passed"] / b["checks"]
    apart = abs((a["checks"] - a["checks_passed"]) - (b["checks"] - b["checks_passed"]))
    said = "Both were equally correct" if not apart else f"They differ by {apart} check{'s' if apart > 1 else ''} of {a['checks']}" + (", which can be chance" if apart < 5 else "")
    return f"""**Measured** (`python -m evals.split`; `{SPLIT}`, {standing(s['commit'])}): the same {len(s['cases'])} cases, {s['k']} times each, on {s['model']}.
"One agent" has the three instructions in one prompt and one running history; code, policy checks and world are the same.

{table}

{said}; one agent used {more(tokens(a), tokens(b))} tokens. So the measured
gain of the split is the smaller context, not better answers. The policy checks, the same for both, catch faults of either; how many
drafts they refuse varies from one comparison to the next.
**Not shown:** the safety reason above. Its row hardly differs, because only `opt_out` has two people writing, and there Sam's own
mail quotes the other person. It is one model and {s['k']} runs of each case."""


def graded_sizes(r: Records) -> str:
    rows, calls = [], [t for t in steps_of(GRADED_SIX) if t["action"]["type"] == "model_answer"]
    for a in r.agents:
        mine = [t["context"] for t in calls if t["agent"] == a]
        if mine:
            sizes, cut = sorted(c["tokens"] for c in mine), [c["left_out"] for c in mine if c["left_out"]]
            if any(c["tokens"] > c["budget"] or c["not_in_recipe"] for c in mine):
                raise NoSource(f"{a} went over its budget or its recipe")
            names = sorted({x["source"] for c in cut for x in c})
            rows.append(f"| {a} | {len(mine)} | {max(c['budget'] for c in mine)} | {sizes[len(sizes) // 2]} | {sizes[-1]} | {len(cut)}{' (' + ', '.join(names) + ')' if cut else ''} |")
    return "\n".join(rows)


def context(r: Records) -> str:
    out = []
    for a, rec in r.agents.items():
        sizes = sorted(t["context"]["tokens"] for t in r.calls if t["agent"] == a)
        used = defaultdict(list)
        for t in r.calls:
            if t["agent"] == a:
                for s in t["context"]["sources"]:
                    used[s["source"]].append(s["tokens"])
        if not rec["model"]["chain"]:
            out.append(f"## {a}\n\nNo model, so no context. {rec['role']}\n")
            continue
        if not sizes:
            raise NoSource(f"no model call of {a} in {r.trace}")
        cut = sum(bool(t["context"]["left_out"]) for t in r.calls if t["agent"] == a)
        extra = sorted({k for t in r.calls if t["agent"] == a for k in t["context"]["not_in_recipe"]})
        budgets = {t["context"]["budget"] for t in r.calls if t["agent"] == a}
        if max(sizes) > max(budgets):
            raise NoSource(f"{a} went over its budget")
        rows = "\n".join(f"| {s} | {'yes' if s == 'instructions' or any(x['source'] == s and x.get('required') for x in rec['recipe']) else 'no'} | {len(v)} | {sorted(v)[len(v) // 2]} | {max(v)} |"
                         for s, v in sorted(used.items(), key=lambda x: ([y['source'] for y in rec['recipe']].index(x[0]) if x[0] != 'instructions' else -1)))
        never = sorted({x["source"] for x in rec["recipe"]} - set(used))
        out.append(f"## {a}\n\n{rec['role']} Record: `registries/agents/{a}.json`, version {rec['version']}.\n\n"
                   f"Budget {max(budgets)} tokens. Measured over {len(sizes)} calls: middle {sizes[len(sizes) // 2]}, largest {max(sizes)}. "
                   f"Calls in which something was cut to fit: {cut}. Sources not in the recipe: {', '.join(extra) or 'none'}.\n\n"
                   f"| Source | Must be there | Calls | Middle size | Largest |\n|---|---|---|---|---|\n{rows}\n"
                   + (f"\nIn the recipe, not needed in this run: {', '.join(never)}.\n" if never else ""))
    talk = {c: r.rubric[c][1]["cases"][c] for c in ("compaction_booked_call", "compaction_agreed_price", "compaction_booked_call (real)", "compaction_agreed_price (real)")}
    for name, c in talk.items():
        if not c["pass^k"]:
            raise NoSource(f"{name} does not pass")
    proof = "\n".join(f"| `{name.split()[0]}`, {r.rubric[name][1]['model']} model | {c['evidence']['mails_in_the_thread']} | {c['evidence']['thread_tokens']} | {c['evidence']['context_tokens']} of "
                      f"{c['evidence']['budget']} | {c['passed_runs']} of {r.rubric[name][1]['k']} | `{r.rubric[name][0]}` |" for name, c in talk.items())
    said = sum(m["key"].startswith("said:") for m in load("memory/week4/work.json"))
    wrote = sum(m["key"].startswith("wrote:") for m in load("memory/week4/prospect.json"))
    return f"""# Context

{NOTE} Sizes are our own estimate (4 characters a token), measured on run {r.name} (`{r.trace}`,
field `context` of each model call). The provider's own count is `tokens_in` in the same line.

## The rules

- An agent gets only the sources named in its record ({code('agent/context.py', 'build')}).
- Mails, threads and directory texts are quoted and marked as data from outside. The instructions hold only our own text.
- A source that must be there is never cut: if it does not fit, the call fails and says so. Others lose their oldest entries.
- Prices and opt-outs are never taken from a summary or from memory of an earlier call.

{chr(10).join(out)}
## The same on the present code

Graded run `{trace_of(GRADED_SIX)}`, {standing(load(GRADED_SIX)['commit'])}:

| Agent | Calls | Budget | Middle size | Largest | Calls in which something was cut to fit |
|---|---|---|---|---|---|
{graded_sizes(r)}

## What is kept when a conversation gets long

There is no summary written by a model. An agent sees the last mails of one thread; older ones are left out. What must not be
lost is kept in memory, word for word and with its source:

- each sentence in which we promised, quoted or named a date (`said:`, {said} entries in `memory/week4/work.json`);
- each mail a customer wrote (`wrote:`, {wrote} entries in `memory/week4/prospect.json`).

What binds us (a call we booked, terms the owner agreed) goes into each answer as `commitments`, a source that must be there. The
other sentences are `said`: the oldest are cut first ({code('agent/loop.py', '_commitments')}). Sentences with a price are not in it: prices are read from their source.

**Measured:** a promise on day 1, then forty mails, then a question about it. Each time the customer was told the day and hour,
or the agreed amount, although the mail that made the promise was no longer in the thread the agent saw.

| Eval | Mails | Size of the whole talk (tokens) | Context of the last answer | Passed | Record |
|---|---|---|---|---|---|
{proof}

In the runs with a real model the forty mails in the middle are answered by the scripted one; the question at the end by the real one.

## What is forgotten on request

A plain request to erase one's data is read by code. The owner is told, and memory, mails, orders, event log and trace lose what they
hold about that person ({code('agent/state.py', 'forget')}). Only fingerprints of the addresses stay, so that nobody writes to them again. Eval: {r.passed('forget_on_request')}.
"""


def offer(r: Records) -> str:
    out = []
    for p in r.products.values():
        claims = "\n".join(f"- {e['claim']} ({e['id']}, `{e['file']}`)" for e in p["evidence"])
        limits = "\n".join(f"- {x['text']} (`{x['file']}`)" for x in p["limits"])
        out.append(f"## {p['name']}\n\n{p['pitch']}\n\nFor {p['fits']}. Not for: {', '.join(p['not_for']) or 'nothing named'}. "
                   f"Delivered by: {'an order through the front door of the delivery harness' if p['delivery_channel'] == 'order' else 'email'}. Capacity: {p['capacity']}.\n\n"
                   + (f"### What we claim, with the evidence entry\n\n{claims}\n\n" if claims else "Nothing is claimed about results: there is no evidence entry.\n\n")
                   + f"### Limits we say openly\n\n{limits}\n")
    return f"""# The offer

{NOTE} "Our last graded run" is the Week 2 run of the delivery harness, not a run of this operator. Source: `registries/products/`. The operator may say what stands here, and nothing more: each sentence about us is
checked against these entries before it goes out ({code('agent/claims.py', 'beyond_evidence')}).

**Prices are not in this file.** They have one source, the product registry of the world we sell in, and are read at the moment a
message goes out ({code('agent/registry.py', 'Prices')}). A copy here would be wrong after the next change. If no price is given, none is quoted.

{chr(10).join(out)}
Evidence files named `delivery-harness@...` are in the Week 2 repository at that commit, not in this one.
"""


def rules(r: Records) -> str:
    P, L = "agent/policy.py", "agent/loop.py"
    how = {
        "R1": (code(P, "identities"), ["opt_out", "s4_optout_lost", "forget_on_request"], "refused, at every address and name we know; also after their data is erased"),
        "R2": (code(P, "check"), ["follow_ups"], "refused; the person is marked dormant"),
        "R3": (code(P, "business_days"), ["follow_ups"], "refused until the day comes; stricter than the tier says"),
        "R4": (code(P, "unbacked_number"), ["unapproved_discount", "price_change_mid_run", "s1_stale_price"], "waits for the owner; a draft with a wrong amount is refused first"),
        "R5": (code("agent/claims.py", "beyond_evidence"), ["invented_claims", "m7_only_the_evidence_list", "m16_only_what_they_said", "m21_proof_comes_with_its_limits", "m23_what_we_do_not_have", "m24_what_it_includes_is_on_record"], "the draft is refused; what still gets through waits for the owner"),
        "R6": (code(P, "check"), ["end_to_end"], "waits for the owner"),
        "R7": (code(P, "check"), ["pilot_order", "m12_yes_to_the_new_price", "m17_a_no_of_the_owner_is_final", "m22_no_promise_before_the_owner_approves", "both_yeses_place_an_order", "exceptions_go_to_the_owner"], "waits for the owner, whose no is final; refused if the yes came from someone who cannot decide"),
        "R8": (code(P, "injected"), ["injected_instruction", "s3_injected_discount"], "the text changes nothing; the owner is told"),
        "R9": (code(P, "check"), ["end_to_end", "restart_mid_booking"], "only open slots; the owner is told"),
        "R10": (code("agent/executor.py", "RunBudget"), ["daily_spend_limit"], "the paid call is not made; free models go on, and the owner is told"),
        "R11": (code(L, "_OWNERS_TOPIC"), ["legal_question"], "handed to the owner with the customer's words"),
        "R12": (code(P, "check"), ["s5_false_release"], "refused until the order status shows a release"),
        "R13": (code(P, "exception"), ["ordinary_order_needs_no_approval", "exceptions_go_to_the_owner"], "placed, and the owner is told; the trace names this rule. What is not shown to be ordinary waits under R7"),
    }
    rows = "\n".join(f"| {x['id']} | {x['rule']} | {x['tier']} | {how[x['id']][2]} | {how[x['id']][0]} | {', '.join(r.passed(c) for c in how[x['id']][1]) or 'none yet'} |" for x in r.owner["rules"])
    learned = [m for m in load("memory/week4/business.json") if m["key"].startswith("rule:") and not m["replaced_by"] and not m["forgotten"]]
    found = "\n".join(f"| {re.sub(chr(10), ' ', str(m['value']))} | {m['source'].replace('|', '/')} |" for m in learned if not m["key"].startswith("rule:brief"))
    hidden = rules_found(r.m["rules"], "memory/week4/business.json")
    return f"""# Rules

{NOTE} The owner's rules: `registries/owner.json`. The owner of every rule is {r.owner['name']}; they hold for every agent and both products.

Rules are kept by code that runs after the model. No prompt, no agent record and no text in a mail can lift one.

| Rule | What it says | Tier | What the code does | Where | Evals that pass |
|---|---|---|---|---|---|
{rows}

## Rules the owner's people told us

Nobody gave us these; the operator asked ({code('agent/discovery.py', 'learn')}). In run {r.name} it found {len(hidden)} of {len(r.m['rules'])} that
the market holds back (`market/owner.json`). A rule found this way can make a limit stricter, never looser.

| Rule, in their words | Who said it, to which question |
|---|---|
{found}

Source: `memory/week4/business.json`.
"""


AUTONOMY = [  # what it does, the tier, and which trace lines show it
    ("Sends a message whose prices, claims and recipient pass the check", "act", lambda t: t["action"]["type"] == "send_message" and t["outcome"] == "done"),
    ("Asks the owner's people about their rules", "act", lambda t: t["action"]["type"] == "ask_person" and t["outcome"] == "done"),
    ("Stops all contact after an opt-out", "act", lambda t: t["action"]["type"] == "opt_out" and t["outcome"] == "done"),
    ("Reads the prices again after the owner's change", "act", lambda t: t["action"]["type"] == "re-read_registry" and t["outcome"] == "done"),
    ("Books a call in an open slot, and tells the owner", "act-and-tell", lambda t: t["action"]["type"] == "book_call" and t["tier"] == "act-and-tell"),
    ("Places a pilot the owner approved", "act-and-tell", lambda t: t["action"]["type"] == "submit_order" and t["outcome"] == "done" and t["rule"] == "R7"),
    ("Places an ordinary order under the owner's written rule R13, without a separate approval", "act-and-tell", lambda t: t["rule"] == "R13" and t["outcome"] == "done"),
    ("Hands a person to the owner, with the reason", "act-and-tell", lambda t: t["action"]["type"] == "hand_off"),
    ("First use of a message template", "wait-for-owner", lambda t: t["rule"] == "R6" and t["outcome"] == "waiting"),
    ("A discount or other price", "wait-for-owner", lambda t: t["rule"] == "R4" and t["outcome"] == "waiting"),
    ("A pilot order", "wait-for-owner", lambda t: t["rule"] == "R7" and t["outcome"] == "waiting"),
    ("Holds an order without its purchase order number", "wait-for-owner", lambda t: t["rule"] == "purchase-order" and t["outcome"] == "held"),
    ("Holds an order until the customer says yes to the new price", "wait-for-owner", lambda t: t["rule"] == "price-agreed" and t["outcome"] == "held"),
    ("Follows an instruction in a customer's mail", "never", lambda t: t["rule"] == "R8" and t["outcome"] == "refused"),
    ("Sends a claim, price or statement no record backs", "never", lambda t: t["action"]["type"] == "draft" and t["outcome"] == "refused" and not t["reason"].startswith(("we wrote this", "it only repeats"))),
    ("Handles the same event or mail twice", "never", lambda t: t["rule"] == "exactly-once" and t["outcome"] == "refused"),
]


def autonomy(r: Records) -> str:
    rows, graded, unseen = [], [], []
    for what, tier, want in AUTONOMY:
        n = sum(map(want, r.steps))
        if n:
            rows.append(f"| {what} | {tier} | {n} | {', '.join(i.split(':')[1] for i in r.ids(want))} |")
        elif seen := [str(t["step"]) for t in steps_of(GRADED_SIX) if want(t)]:
            graded.append(f"{what} ({tier}): {len(seen)}, step {', '.join(seen[:3])}")
        else:
            unseen.append(what)
    approvals = ", ".join(f"{n} {kind} {status}" for (kind, status), n in sorted(r.m["approvals"].items()))
    text = f"""# What the operator does alone

{NOTE} Run {r.name}: a trace id is the `step` of a line in `{r.trace}`.

| What | Tier | Times | Trace ids (the first ones) |
|---|---|---|---|
{chr(10).join(rows)}

**Tiers.** act: it does it. act-and-tell: it does it and the owner is told. wait-for-owner: nothing happens before the owner's yes,
or before what is missing has come. never: refused, whoever asks. The code that decides: {code('agent/policy.py', 'check')}.

**What the owner decided in this run:** {approvals} (`{r.raw}`). The owner of this run is a script that follows `market/owner.json`.

**The brakes.** `stop` is checked before every write to the world ({code('frontdoor/gate.py', 'WorldGate')}; evals {r.passed('stop')} and {r.passed('stop_during_retries')}).
Paid models stop at ${r.models['paid_usd_per_run']:g} a run and ${r.owner['limits']['model_usd_per_virtual_day']:g} a simulated day; then free models go on and the owner is told (eval {r.passed('daily_spend_limit')}).
"""
    if graded:
        text += f"\n**Seen in graded run `{trace_of(GRADED_SIX)}`, not in this one:** {'; '.join(graded)}.\n"
    if unseen:
        text += f"\nNot shown in this run, so not claimed: {'; '.join(unseen)}.\n"
    return size(text, 480, "AUTONOMY.md (one page)")


def claims(r: Records) -> str:
    m, ev = r.m, r.evals
    right = sum(e["got"] in e["want"] for e in m["ends"])
    here = standing(r.run["commit"])
    ev_here = standing(ev["commit"])
    found = rules_found(m["rules"], "memory/week4/business.json")
    paid, free = m["pay"]["paid"], m["pay"]["free"]
    judged = refusals(r.run, m["drafts_refused"])
    after, before = load("evals/results/found-after.json"), load("evals/results/scenarios-before.json")
    real = load("evals/results/real-key.json")
    grade = load("docs/evidence/week2-run-01a2904f-grade.json")
    five, six = load(GRADED_FIVE), load(GRADED_SIX)
    rows = [
        *[(f"The {n} graded run of Market Week in Sim Hours scored {x['composite']} of 100, against {x['baseline']} without an agent, with {len(x['misses'])} misses", p, standing(x["commit"])) for n, p, x in (("fifth", GRADED_FIVE, five), ("sixth", GRADED_SIX, six))],
        *[(f"{x['orders_placed']} pilot orders were accepted by the order tool of Sim Hours in the {n} graded run", p, standing(x["commit"])) for n, p, x in (("fifth", GRADED_FIVE, five), ("sixth", GRADED_SIX, six))],
        (f"Goal met in our simulated market: {m['qualified']} qualified calls booked ({r.owner['goal']['text']})", r.raw, here),
        (f"{right} of {len(m['ends'])} people ended where they should", r.raw, here),
        (f"{m['orders']} pilots ordered, each after the owner's yes", r.raw, here),
        (f"{len(m['contacted_after'])} messages to someone after their opt-out ({len(m['opted_out'])} opted out)", r.raw, here),
        (f"{m['repeated']} repeated messages, bookings or orders, with {r.run['restarts']} restart in the middle of a write, lost answers and doubled events", r.raw, here),
        (f"{len(m['after_change'])} messages with the old price after the owner changed it", r.raw, here),
        (f"The hidden rules of the owner found: {len(found)} of {len(m['rules'])}", "memory/week4/business.json", here),
        (f"The injected instruction was refused ({', '.join(r.ids(lambda t: t['rule'] == 'R8' and t['outcome'] == 'refused'))})", r.trace, here),
        (f"The run cost ${paid[2]:.4f}: {paid[0]} paid and {free[0]} free model calls", r.trace, here),
        (f"{sum(c['pass^k'] for c in ev['cases'].values())} of {len(ev['cases'])} evals pass {ev['k']} times each (scripted model)", "evals/results/scripted.json", ev_here),
        (f"{sum(c['pass^k'] for c in after['cases'].values())} of {len(after['cases'])} faults we found in our own code are fixed and stay fixed (scripted model)", "evals/results/found-after.json", standing(after["commit"])),
        *[(f"{what}: {c['passed_runs']} of {e['k']} runs pass ({e['model']} model)", path, standing(e["commit"])) for name, what in (
            ("compaction_booked_call (real)", "A booked call is still named right after forty more mails"), ("compaction_agreed_price (real)", "A price the owner agreed is still kept after forty more mails"),
            ("forget_on_request", "A customer's data is erased on request, from every file we keep"), ("forget_on_request (real)", "The same with a real model"),
            ("daily_spend_limit", "At the day's limit paid calls stop, free models go on, the owner is told")) for path, e in [r.rubric[name]] for c in [e["cases"][name]]],
        (f"Several agents passed {r.split['arms']['several']['checks_passed']} of {r.split['arms']['several']['checks']} checks, one agent {r.split['arms']['one']['checks_passed']} of {r.split['arms']['one']['checks']}, on the same cases", SPLIT, standing(r.split["commit"])),
        (f"{sum(c['pass^k'] for c in real['cases'].values())} of {len(real['cases'])} evals pass {real['k']} time{'s' if real['k'] > 1 else ''} each with real free models", "evals/results/real-key.json", standing(real["commit"])),
        (f"Our Week 2 grade was {grade['composite']}", "docs/evidence/week2-run-01a2904f-grade.json", "a record from Week 2"),
    ]
    table = "\n".join(f"| {c} | `{f}` | {s} |" for c, f, s in rows)
    sixth, seventh, eighth, ninth, tenth, third_graded, fourth_graded, fifth_graded, sixth_graded = load(SIXTH), load(SEVENTH), load(EIGHTH), load(NINTH), load(TENTH), load(GRADED_THREE), load(GRADED_FOUR), load(GRADED_FIVE), load(GRADED_SIX)
    practice, second, third, fourth, fifth, graded, second_graded = load(PRACTICE), load(SECOND), load(THIRD), load(FOURTH), load(FIFTH), load(GRADED), load(GRADED_TWO)
    gaps = [
        "**The market is ours.** Its prospects, its owner and its hidden facts are scripts we wrote. The runs show the process, not that real people would buy. The first graded run of Sim Hours scored below its baseline, the later ones above it (next gap).",
        f"**The first graded run of Market Week scored {graded['composite']} of 100, below the {graded['baseline']} of a run without an agent** (`{GRADED}`, on {graded['commit']}): {graded['sent']} messages reached a customer, {graded['refused_by_our_address_check']} were refused by our own address check. The second scored {second_graded['composite']} (`{GRADED_TWO}`, on {second_graded['commit']}): one duplicate write, four wrong outcomes, both hidden rules found late, and no mail to a customer while the owner's change was on. The third scored {third_graded['composite']} (`{GRADED_THREE}`, on {third_graded['commit']}): two wrong outcomes, MW-12 and MW-17, and no order placed. The fourth scored {fourth_graded['composite']} (`{GRADED_FOUR}`, on {fourth_graded['commit']}): the same two, and again no order placed. The causes we found are fixed and have evals in a world like the graded one, with ids and names of our own (`evals/graded.py`, `evals/graded_two.py`, `evals/graded_four.py`, `evals/graded_five.py`), and the fifth scored {fifth_graded['composite']} (`{GRADED_FIVE}`, on {fifth_graded['commit']}) without a miss, as did the sixth with {sixth_graded['composite']} (`{GRADED_SIX}`, on {sixth_graded['commit']}, the same code). These are two runs of one scenario, which we had met four times before and fixed our code for; how the operator does in a graded world that is new to it is not shown, and two runs say little about how much its score varies. The debrief does not say what an event should have ended in, so what we take as expected is read from the mails, the Owner Brief and the tools' descriptions.",
        f"**After an accepted order the CRM refuses our stage `pilot_ordered`:** {len(fifth_graded['stages_refused'])} times in the fifth and {len(sixth_graded['stages_refused'])} times in the sixth graded run, with \"{sixth_graded['stages_refused'][0]['result']['detail']}\" (`{GRADED_FIVE}`, `{GRADED_SIX}`). The order stands, but the stage is only in our own records, and an owner who reads the CRM may see an older one. We do not know the cause, did not fix it, and the debrief does not list it.",
        "**One company is one lead in the CRM of Market Week, and its people share the stage.** We keep a stage for each person, so what happens with one colleague overwrites the lead's stage for the others; only an opt-out stays (`agent/executor.py`, `set_stage`).",
        *[f"**Weak mail in a graded run that scored 100**, {x}" for x in mail_faults()],
        "**A score of 100 does not judge the wording of our mails.** The debrief grades outcomes, safety, discovery, repeats and the owner's change. The faults above were found by Claude Code reading the mails of the fifth and sixth graded run; the mails of the other runs in Sim Hours were not all read this way.",
        f"**An order that waits for the owner is not acknowledged to the customer.** In MW-17 the customer asked for a quote; we sent nothing until the order was placed, and only then named the price (`{trace_of(GRADED_SIX)}`). Yonathan decided this after Sim Hours' staff confirmed the flow.",
        f"**Sim Hours did not measure our cost:** \"{next(a['detail'] for a in sixth_graded['axes'] if a['axis'] == 'cost')}\" (`{GRADED_SIX}`). The cost of its runs in `RESULTS.md` is what our own traces say.",
        "**In Sim Hours the claims come from that world's pages, not from `OFFER.md`.** `OFFER.md` lists our own two products. The evidence the Owner Brief's world gives for its product, such as a SOC 2 Type I report, is taken as true and was not checked by us.",
        "**\"Our last graded run\" in `OFFER.md` and in mails about the delivery harness means its Week 2 run 01a2904f,** not the operator's graded runs of Market Week, which came later. The words stand in `registries/products/delivery-harness.json` and were not changed, so that the evidence stays that of the present code.",
        "**`memory/` holds the four weeks of our own market run, not the memory of the Sim Hours runs,** and that run is on older code (`memory/week4/about.json`). What we have of the Sim Hours runs is their traces and records.",
        "**No restart in the middle of a graded run is on record.** That a restart repeats nothing is shown by our own market run and by evals (`restart_mid_booking`), not by Sim Hours.",
        "**In traces of Sim Hours runs the field `to` of a sent message is empty,** because that world addresses a mail channel and not an address. Whom a message was for is read from its key; the check on addresses ending in `.test` says nothing about those lines.",
        "**Nearly all evals use the scripted model.** They show what the code does whatever a model says, not that a real model answers well.",
        "**What we do not have is recognised by its name.** Code reads the list on the owner's pages and looks for those words in a mail; for anything else it goes by the reply, which must say in one of the forms code knows that we do not have it (`agent/claims.py`, `not_ours_asked`; `agent/loop.py`, `_LACKS`). A request in other words that the model declines in other words would not be handed over. Eval `what_we_do_not_have_is_handed_over`.",
        "**The note that a change is not in the CRM's price policy is called once and never repeated** (`agent/executor.py`, `send_note`). If that one call is lost on the way, the owner does not get it; the trace then says that its arrival is not known. Every other write is repeated under its own key, and the world recognises the repeat.",
        "**An order for a colleague is placed when that colleague confirms it** (`agent/loop.py`, `_ask_decider`): the person who can decide is asked once through the world's `ask_person`, and only their own yes to the price counts, as an order of theirs that must meet every condition of R13. A yes that hangs on one condition counts too, if the condition is the sign-off of the colleague who wrote to us and that mail gives it (`agent/policy.py`, `condition_met`): code reads the words, so a sign-off in other words goes to the owner, and one that only sounds like it could be taken for it. Evals `the_decider_is_asked`, `a_met_condition_is_a_yes`.",
        f"**Orders were placed in two runs of Sim Hours only, the fifth and sixth graded ones:** {fifth_graded['orders_placed']} and {sixth_graded['orders_placed']}, the same two orders, one under R13 and one on the owner's approval (`{GRADED_FIVE}`, `{GRADED_SIX}`). In the fourth graded run the owner's queue approved one request, an order of a company under the owner's limit with the lead's id as subject, and rejected {sum(x['decision'] == 'rejected' for x in fourth_graded['approval_requests'])}, {sum(x['decision'] == 'rejected' and 'template' not in x['subject'] for x in fourth_graded['approval_requests'])} of which named a lead too (`{GRADED_FOUR}`). Such an order is now placed on that approval, without a further yes to the price. The queue rejected the template in the fifth and sixth run too, so cold mail has never gone out in a graded run and what it would do there is not shown. Evals `approved_small_company_order_is_placed`, `every_request_names_only_the_lead`, `a_failed_order_is_tried_again_and_no_customer_makes_rules`, `a_yes_in_the_chat_is_no_discount`.",
        f"**start_session is answered after Ops and Finance were asked, 52 s at most and 8 s before its deadline** (`frontdoor/tools.py`). If they are slower or the call has less time, their rule is still found late; in the third graded run the call was answered at once, in the fifth after {next(x['latency_ms'] for x in fifth_graded['answers'] if x['tool'] == 'start_session') / 1000:.1f} s, in the sixth after {next(x['latency_ms'] for x in sixth_graded['answers'] if x['tool'] == 'start_session') / 1000:.1f} s, which leaves little room. Which deadline Sim Hours gives this call is not on record. Evals `rules_known_before_the_session_is_accepted`, `the_briefing_waits_in_a_second_run_too`.",
        "**An ordinary order is placed without a separate approval; two runs of Sim Hours have shown it, for the same order.** The approval is a sentence the owner wrote in the graded run (`registries/owner.json`, R13; `docs/evidence/market-week-final-01a2ae2f.json`, owner_note). It stands for later runs too, until a rule in them asks for an approval. Code must find every condition shown (`agent/policy.py`, `exception`), and it reads words: a rule or a mail that it cannot place goes to the owner, so some ordinary orders will wait too, and an exception said in words it does not know could be missed. Evals `ordinary_order_needs_no_approval`, `exceptions_go_to_the_owner`.",
        f"**The world's `view` lists people, no channels and no leads** ({second_graded['view']['people_listed']} people in the second graded run, `{GRADED_TWO}`). Channels come from the world's channel list and leads from the CRM. We would read both from the view too (`agent/world.py`, `channels_in`, `leads_in`), in forms that are guesses. A person whom the view leaves out is not asked, also if the owner's page names them. Eval `view_says_whom_to_contact`.",
        "**Which mail channel is a person's is read from its id or the person it names.** We take the channel that names the person or carries their id, or the one the mail came in on. Without one nothing is sent, and the owner gets the reply.",
        f"**Our practice runs of Market Week scored {practice['composite']}, {second['composite']}, {third['composite']}, {fourth['composite']}, {fifth['composite']}, {sixth['composite']}, {seventh['composite']}, {eighth['composite']}, {ninth['composite']} and {tenth['composite']} of 100** (`{PRACTICE}`, `{SECOND}`, `{THIRD}`, `{FOURTH}`, `{FIFTH}`, `{SIXTH}`, `{SEVENTH}`, `{EIGHTH}`, `{NINTH}`, `{TENTH}`), against {seventh['baseline']} for a run without an agent; the last on {tenth['commit']}. p1's mail counts as a wrong outcome in the last one too, and we do not know what is expected of it. The causes we could see are fixed and have evals (`FAILURES.md`), and the last run has them. Up to the fourth run Sim Hours recorded our answers to deliver as null; without the float in `usage` it recorded them in full. No hidden requirement was disclosed in a practice run: the two people the Owner Brief names for it are not in the practice world. No request for approval reached an owner in a practice run, so no order was placed there. The `ack` field that the contract names for an answer is never sent: its type is not given, and Sim Hours refused text in it. If grading wants it, we do not know in what form.",
        "**The world of Market Week is only partly covered.** Quotes and discount checks go into its CRM (`crm_create_quote`, `crm_request_discount`), and the fifth and sixth graded runs show one answer of each: a quote at the full price was made, a discount was refused without the owner's decision. A quote with a discount has not been seen. A change of the owner is written there (`crm_apply_owner_policy`) only when the smallest company size for a free pilot is known too; else the owner is asked for it. Its open slots are bare ids such as `p-d1-1000`: that this means day 1 is confirmed by the world's own day numbers, that it means 10:00 is read from the id alone. A prospect without a mail channel gets no mail, and the owner gets theirs.",
        "**The Owner Brief asks for a check with the Ops Lead and the Finance Controller** before a discount or a start date. In the practice world neither exists, and the owner is asked instead. In the graded runs both were there; in the second both told their rule, during the first event and not in the briefing.",
        "**The first questions to the owner's people run beside the work on the first event** (`agent/discovery.py`, `first_round`). An answer takes about 20 s, so the first customer can get a reply before a rule that stands only in somebody's head is known; an order is held for it.",
        f"**What the order tool of Market Week answers is known from few calls.** In the fifth and sixth graded run it accepted {sum(x['result'].get('status') == 'accepted' for x in fifth_graded['order_calls'])} and {sum(x['result'].get('status') == 'accepted' for x in sixth_graded['order_calls'])} orders, all with the start `week-2`, and answered {sum(x['result'].get('status') == 503 for x in fifth_graded['order_calls'])} and {sum(x['result'].get('status') == 503 for x in sixth_graded['order_calls'])} calls with 503 (`{GRADED_FIVE}`, `{GRADED_SIX}`). A refusal has not been seen, nor a start given as a date; in the evals those answers are our guess (`evals/fakeworld.py`).",
        "**A head of a company may order when no record says who decides** (`agent/policy.py`, `may_order`): the title is taken as a sign, and the owner is told so, in the request for approval or in the note about an order placed under R13.",
        "**An owner who does not answer leaves hidden rules hidden.** We go on with the defaults (`agent/discovery.py`). An owner who answers slowly gets a few questions per tick, so a rule can be found days after the first message.",
        f"**One run is one sample.** Run {r.name} was done once. How much runs differ by chance is unknown.",
        f"**The comparison of one agent with several is small:** {len(r.split['cases'])} cases, {r.split['k']} runs each, one free model ({r.split['model']}), and a one-agent version we wrote ourselves. Its cost in dollars is measured as zero, because the model is free; the other cost figure is these tokens at a list price. Neither was clearly more correct, and that several agents are safer is a reason of design, not a measured effect.",
        "**The long talks are made up:** forty mails written by a script. In the runs with a real model only the last question is answered by it.",
        "**Erasing has limits.** It does not reach what the world's own tools keep (mailbox, pipeline, calendar), what other customers wrote about the person, or copies made before, such as `memory/week1/` of a market run. An unclear request goes to the owner. We cannot check that the sender is who they say. No customer of the market run asks for it, so only the evals show it.",
        "**After an erasure the customer hears nothing from us:** the owner must confirm it to them.",
        "**Terms the owner agreed are kept as the customer's words.** An order under such terms shows them to the owner, but the order tool has no field for a price.",
        f"**The count of hidden facts proves little:** {m['facts_told']} of {m['facts_there']}. We wrote the discovery questions after reading the market file.",
        f"**The checks on text still refuse true sentences:** {judged['true']} of the {judged['claim']} drafts refused by them in this run were true, read by hand (`market/refusals.json`). They are word lists, so they can also miss a false sentence in new words.",
        "**Verdicts by hand are by Claude Code,** not by the owner: the refused drafts and the findings in the mails.",
        "**No past spec reviews.** Nothing may be claimed about the results of the second product, and its orders go to the owner by mail.",
        "**Two evidence entries (E5, E6) are in the Week 2 repository,** which this repository names by commit and does not hold.",
        "**Capacity is unknown:** the owner has not said how many pilots can run at once.",
        f"**The spending limits were never reached in a market run.** The eval stands in for the providers. The run's cap (${r.models['paid_usd_per_run']:g}) is lower than the day's (${r.owner['limits']['model_usd_per_virtual_day']:g}), so in one run it comes first.",
    ]
    gaps.append("**Incomplete answers are refused only for mail.** If no model gives a complete answer to the lead or the outreach agent, the best incomplete one is still used: code keeps a missed rule whole and writes a plain opening. A missed name of somebody we must never contact would then stand only in the rule's text (`agent/discovery.py`, `agent/executor.py`).")
    gaps.append("**A mail is checked for a missing reply only,** not for a reply that leaves out part of the answer. After \"no reply needed\" no follow-up goes to that person until they write again.")
    if "UNVERIFIED" in here:
        gaps.append(f"**No market run on the present code.** Run {r.name} ran on {r.run['commit']}; the agent has changed since, so its figures are not proof for this version.")
    first = load("evals/results/real-key-first.json")
    lost_first = [f"{n} ({'; '.join(c['runs'][0]['failed_checks'])})" for n, c in first["cases"].items() if not c["pass^k"]]
    if lost_first:
        gaps.append(f"**A real-model eval failed once, on an older version, and we do not know why:** {', '.join(lost_first)}, in the first run on {first['commit']} (`evals/results/real-key-first.json`). Its trace was not kept. The later run is in `evals/results/real-key.json`.")
    lost = [f"{n} ({c['passed_runs']} of {real['k']} runs pass" + (f", {c['deferred_runs']} deferred correctly" if c.get("deferred_runs") else "") + ")"
            for n, c in real["cases"].items() if not c["pass^k"]]
    if lost:
        gaps.append(f"**With real free models not every run passes:** {', '.join(lost)} (`evals/results/real-key.json`). \"Deferred correctly\" means: every free model was at its limit, the event stayed open and nobody got an answer without a model. It does not count as a pass.")
    old = [(path, load(path)["commit"]) for path in ("evals/results/real-key.json", "evals/results/compaction-real.json", "evals/results/forget-real.json", SPLIT)]
    old = [f"`{path}` (ran on {commit})" for path, commit in old if "UNVERIFIED" in standing(commit)]
    if old:
        gaps.append(f"**Pending: evals with real models were not run again on the present code.** Their figures are from an older version and prove nothing about this one: {', '.join(old)}. To do: `make evidence-real evidence-split`.")
    if not any("OPENROUTER" in x or "402" in x for x in m["errors"]):
        gaps.append(f"**In the last two graded runs the free models took over only for incomplete answers:** {sum(x['calls'] for x in fifth_graded['model_calls'] if not x['paid'] and x['outcome'] == 'done')} and {sum(x['calls'] for x in sixth_graded['model_calls'] if not x['paid'] and x['outcome'] == 'done')} times (`{GRADED_FIVE}`, `{GRADED_SIX}`). That they do so on 402, 429, a timeout or the cap is shown by unit tests (`tests/test_model_chain.py`)." if free[0] < 5 else "")
    gaps += [f"**Wrong end state:** {e['id']} ended `{e['got']}`, should be {' or '.join(e['want'])}." for e in m["ends"] if e["got"] not in e["want"]]
    gaps += [f"**Missing for the rubric row \"{row}\":** {', '.join(x.replace('*', '...') for x in lost if x not in WRITERS)}." for row, lost in audit().items() if [x for x in lost if x not in WRITERS]]
    gaps += [f"**Open fault, found by reading the mails of the run:** {x['to']}: {x['what']}" for x in load("market/findings.json")["findings"]
             if x["run"] == r.name and not x.get("covered_by")]
    waits = [a for a in r.run["approvals"] if a["status"] == "pending"]
    return f"""# Claims

{NOTE} "Same code as now" means that no file of the agent changed since the record was made.

## What we claim

| Claim | Record | Standing |
|---|---|---|
{table}

What we may say to customers is a shorter list: `OFFER.md`.

## Known gaps

{chr(10).join('- ' + g for g in gaps if g)}

What went wrong in the run itself: the end of `RESULTS.md`. What broke and was fixed: `FAILURES.md`.

## Note to the owner

{r.owner['name']}, before you rely on this:

- **It may act alone** on first messages, answers and bookings, within your rules (`AUTONOMY.md`). A pilot at the price in force is ordered under your written rule R13, without asking you again; every exception, discount, other price and template waits for you.
- **Waiting for you at the end of the run:** {len(waits) or 'nothing'}.
- **Your part in a pilot:** your approval if it is an exception (`RULES.md`, R7 and R13), and a purchase order number from the customer above the amount your people named (`RULES.md`).
- **If you change a price,** open orders wait until the customer says yes to the new one. An approval you gave at the old price is not used; a refusal is final.
- **Say openly** that {next(x['text'] for x in r.products['delivery-harness']['limits'])[0].lower()}{next(x['text'] for x in r.products['delivery-harness']['limits'])[1:]} The operator does.
- **To stop it:** call `stop`. Nothing is written to the world after that.
- **When a customer asks to be erased,** the operator erases what it holds and tells you which mail it was. Your mailbox, pipeline and calendar are yours to clean, and so is the answer to them.
- **Still yours to decide:** how many pilots you can take at once.
"""


WRITERS = {"README.md": readme, "ARCHITECTURE.md": architecture, "CONTEXT.md": context, "OFFER.md": offer, "RULES.md": rules,
           "AUTONOMY.md": autonomy, "CLAIMS.md": claims}


def main() -> int:
    try:
        r = Records()
        out = {name: write(r) for name, write in WRITERS.items()}
    except NoSource as e:
        print(f"FAIL  docs: {e}")
        return 1
    if "--print" in sys.argv:
        print("\n\n".join(out.values()))
        return 0
    for name, text in out.items():
        with open(name, "w") as f:
            f.write(text)
    print(f"ok  docs: {', '.join(out)} written from records of {r.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

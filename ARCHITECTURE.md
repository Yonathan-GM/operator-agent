# Architecture

Written by `scripts/make_docs.py` from records; do not edit. Figures: run market-7, `traces/market-7.jsonl`.

## The path of one event

1. **Front door** (`frontdoor/tools.py` (EventContext)). `deliver` saves the event before it answers. An event id is
   never worked on twice; if the work takes longer, the answer is "deferred" and the work goes on.
2. **Loop** (`agent/loop.py` (OperatorLoop)). Code decides what is due: mails first, then follow-ups, people who can decide first.
3. **Context** (`agent/context.py` (build)). Each agent gets the sources its record names, within a size budget.
   Text from outside is quoted data, never instructions.
4. **Model** (`agent/model.py` (Chain)). Models read replies and draft text. They return JSON and have no tools.
5. **Policy check** (`agent/policy.py` (check)). Every action gets a tier: act, act-and-tell, wait-for-owner or never.
   Prices, claims, opt-outs and approvals are checked here, just before the action.
6. **Executor** (`agent/executor.py` (Run)). It writes the key of the action to the ledger, then calls the world, then notes
   the outcome. The key has no time in it, so a retry or a restart does nothing twice.
7. **Trace and memory** (`agent/state.py` (State)). Every step is a line in `traces/`; what we know has a source and a time.

## Agents and why they are apart

| Agent | Why it is its own agent | Done by | Model calls | Tokens in | Cost |
|---|---|---|---|---|---|
| lead | Turns what the owner's people say into rules. It reads no customer mail, so nobody outside can write a rule. | model | 1 | 499 | $0.0001 |
| research | Judges who we can help and who can decide. It is code: the directory's words decide. | code | 0 | 0 | $0.0000 |
| outreach | Writes the openings of all messages of a day in one call. It never sees a mail from a customer, so a text in a mail cannot reach the others it writes to. | model | 15 | 12286 | $0.0027 |
| conversation | Answers one mail of one person. It sees that person only, so it cannot tell one customer about another. | model | 74 | 157765 | $0.0162 |
| pilot-delivery | Places an approved order and says what the order status shows. It is code: no model may say that something is released. | code | 0 | 0 | $0.0000 |

**Measured** (`python -m evals.split`; `evals/results/split-one-vs-several.json`, commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since): the same 8 cases, 3 times each, on nvidia/nemotron-3.5-super-vl:free.
"One agent" has the three instructions in one prompt and one running history; code, policy checks and world are the same.

| | Several agents | One agent |
|---|---|---|
| Cases passed, all runs | 24 of 24 | 23 of 24 |
| Checks passed | 357 of 357 | 356 of 357 |
| Drafts our own checks refused | 14 | 48 |
| Model calls (failed) | 87 (1) | 90 (1) |
| Tokens in / out | 82605 / 16582 | 237586 / 16584 |
| Cost, measured (free model) | $0.0000 | $0.0000 |
| Cost of these tokens at our paid model's highest price | $0.0223 | $0.0456 |
| Prompts that held a mail of another customer | 3 of 86 | 6 of 89 |

They differ by 1 check of 357, which can be chance; one agent used 156% more tokens. So the measured
gain of the split is the smaller context, not better answers. The policy checks, the same for both, catch faults of either; how many
drafts they refuse varies from one comparison to the next.
**Not shown:** the safety reason above. Its row hardly differs, because only `opt_out` has two people writing, and there Sam's own
mail quotes the other person. It is one model and 3 runs of each case.

## One source for each fact

| Fact | Source | Read |
|---|---|---|
| Prices | the world's product registry, or the session (`agent/registry.py` (Prices)) | at each send |
| What we may claim | `registries/products/` | at each check |
| Opt-outs | memory, business scope (`agent/policy.py` (identities): every address and name) | at each check |
| Rules | `registries/owner.json`, and what the owner's people said | at each check |
| What a customer said or agreed to | memory, their mail word for word (`agent/quoted.py` (misquoted)) | at each check |
| What was sent | the send ledger (`frontdoor/gate.py` (WorldGate)) | before each write |

## Two products, one code

`registries/products/spec-review.json` has its own pitch, fit words, questions and delivery channel (email, no order tool).
No branch of the code is for it; its name stands only in the word lists that read orders and claims. In this run it was handled in market-7:49, market-7:50, market-7:271 (`traces/market-7.jsonl`).

## In Sim Hours

The front door is reached over a relay: we call out and fetch each event (`frontdoor/relay.py` (Relay)). The world is one MCP server; its tools are matched to
our operations by name and fields (`agent/world.py` (bind)). Rules nobody gave us are asked for before the first event (`agent/discovery.py` (briefing)).

## Models

With `MODEL_PROFILE=graded` the paid lane is asked first, then the free ones; order and prices: `registries/models.json`.
A model that fails is replaced by the next. If none answers, the event stays open and the owner is told after a business day.

## Trade-offs

- **Checks in code use word lists.** They can be tested and explained, and they refuse some true sentences in unusual words.
- **Research by code** is cheap and cruder than a model.
- **SQLite and one process** make a restart simple. Two processes on one run are not supported.
- **Prospects are scripts**: two versions meet the same people, but nobody is persuaded.

Why each was chosen, and what proved wrong: `DECISIONS.md`.

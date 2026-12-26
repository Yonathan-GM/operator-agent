# Operator agent

Written by `scripts/make_docs.py` from records; do not edit.

An agent system that sells two services by mail for its owner, Yonathan. The goal: 6 qualified calls booked in 4 weeks. It finds
teams, writes to them, answers their replies, books calls and places pilot orders. The owner approves what must not
happen alone. All mail stays in a sandbox: every address ends in `.test`.

It runs behind a front door with the operator contract v1 (`docs/operator-contract-v1.pdf`): describe, start_session,
deliver, status, stop.

## Where it stands

| | | Record |
|---|---|---|
| Market run | market-7, 28 simulated days, real models; commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since | `market/runs/market-7.json` |
| Graded runs in Sim Hours, the last two | 100 and 100 of 100 (without an agent: 39) | `docs/evidence/market-week-final-01a2b2a7.json`, `docs/evidence/market-week-final-01a2b2fa.json` |
| Qualified calls booked | 12 (goal: 6 qualified calls booked in 4 weeks) | `market/runs/market-7.json` |
| People who ended where they should | 40 of 40 | `market/runs/market-7.json` |
| Pilots ordered | 3 | `market/runs/market-7.json` |
| Evals, scripted model, 3 times each | 114 of 114 pass; commit d6f4e8e, same code as now | `evals/results/scripted.json` |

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

`MODEL_PROFILE=graded` asks a paid model first, at most $1 a run. Without it only free models are used.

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

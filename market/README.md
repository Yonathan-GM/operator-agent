# The market

A simulated sales month for the operator agent. The operator is the real one: the front door (`frontdoor/tools.py`), the loop (`agent/loop.py`) and the free model chain (`registries/models.json`). Everything around it is a script.

| File | What it holds |
|---|---|
| `market/teams.json` | The teams and their people: persona, need, budget, objections, the facts told only when asked well, and how each should end. `source` says which come from `WORLD_BRIEF.md` and which were invented here |
| `market/owner.json` | The owner's decisions (approvals and refusals), the price change of day 9, hidden rules, calendar, faults |
| `market/world.py` | The world's tools, from `evals/fakeworld.py`, with a clock |
| `market/prospects.py` | How people read and answer. Code, not a model, so two versions of the operator meet the same people |
| `market/run.py` | The four weeks, including lost answers, repeated events and two crashes in the middle of a write |

    make dry-market                                          # scripted model, into work/dry
    .venv/bin/python -m market.run --name market-N --model real   # free models; writes evidence

A real run writes `traces/market-N.jsonl`, `memory/week1` to `memory/week4` and `market/runs/market-N.json`. Then `make check` writes the figures to `RESULTS.md`.

What this market cannot show: how real people answer. The prospects follow their steps whatever the quality of our answer, so calls booked here measure the operator's process, not its persuasion.

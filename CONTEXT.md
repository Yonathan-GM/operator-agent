# Context

Written by `scripts/make_docs.py` from records; do not edit. Sizes are our own estimate (4 characters a token), measured on run market-6 (`traces/market-6.jsonl`,
field `context` of each model call). The provider's own count is `tokens_in` in the same line.

## The rules

- An agent gets only the sources named in its record (`agent/context.py` (build)).
- Mails, threads and directory texts are quoted and marked as data from outside. The instructions hold only our own text.
- A source that must be there is never cut: if it does not fit, the call fails and says so. Others lose their oldest entries.
- Prices and opt-outs are never taken from a summary or from memory of an earlier call.

## lead

Works toward the owner's goal: turns what the owner's people say into rules. The order of the due work is code: people who can decide first. Record: `registries/agents/lead.json`, version 2.0.0.

Budget 4000 tokens. Measured over 1 calls: middle 420, largest 420. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 1 | 89 | 89 |
| answers | yes | 1 | 331 | 331 |

## research

No model, so no context. Judges which people in the market we can help and who can decide.

## outreach

Writes the personal openings of first messages and follow-ups, all of a tick in one call. Record: `registries/agents/outreach.json`, version 2.1.0.

Budget 3000 tokens. Measured over 15 calls: middle 627, largest 1170. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 15 | 178 | 178 |
| people | yes | 15 | 449 | 992 |

## conversation

Answers a prospect's mail truthfully and books calls. Record: `registries/agents/conversation.json`, version 2.3.0.

Budget 3000 tokens. Measured over 79 calls: middle 1836, largest 2080. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 79 | 757 | 757 |
| task | yes | 79 | 32 | 144 |
| products | yes | 79 | 397 | 397 |
| commitments | yes | 79 | 20 | 32 |
| rules | no | 79 | 120 | 120 |
| person | no | 79 | 77 | 92 |
| slots | no | 79 | 123 | 125 |
| mail | yes | 79 | 43 | 66 |
| thread | no | 79 | 250 | 485 |
| said | no | 15 | 30 | 48 |

In the recipe, not needed in this run: order.

## pilot-delivery

No model, so no context. Places an approved pilot order, tracks it, and tells the customer what the order status shows.

## What is kept when a conversation gets long

There is no summary written by a model. An agent sees the last mails of one thread; older ones are left out. What must not be
lost is kept in memory, word for word and with its source:

- each sentence in which we promised, quoted or named a date (`said:`, 129 entries in `memory/week4/work.json`);
- each mail a customer wrote (`wrote:`, 64 entries in `memory/week4/prospect.json`).

What binds us (a call we booked, terms the owner agreed) goes into each answer as `commitments`, a source that must be there. The
other sentences are `said`: the oldest are cut first (`agent/loop.py` (_commitments)). Sentences with a price are not in it: prices are read from their source.

**Measured:** a promise on day 1, then forty mails, then a question about it. Each time the customer was told the day and hour,
or the agreed amount, although the mail that made the promise was no longer in the thread the agent saw.

| Eval | Mails | Size of the whole talk (tokens) | Context of the last answer | Passed | Record |
|---|---|---|---|---|---|
| `compaction_booked_call`, scripted model | 85 | 4308 | 2989 of 3000 | 3 of 3 | `evals/results/compaction-scripted.json` |
| `compaction_agreed_price`, scripted model | 86 | 4307 | 2994 of 3000 | 3 of 3 | `evals/results/compaction-scripted.json` |
| `compaction_booked_call`, real model | 85 | 4327 | 2989 of 3000 | 1 of 1 | `evals/results/compaction-real.json` |
| `compaction_agreed_price`, real model | 86 | 4326 | 2991 of 3000 | 1 of 1 | `evals/results/compaction-real.json` |

In the runs with a real model the forty mails in the middle are answered by the scripted one; the question at the end by the real one.

## What is forgotten on request

A plain request to erase one's data is read by code. The owner is told, and memory, mails, orders, event log and trace lose what they
hold about that person (`agent/state.py` (forget)). Only fingerprints of the addresses stay, so that nobody writes to them again. Eval: `forget_on_request`.

# Context

Written by `scripts/make_docs.py` from records; do not edit. Sizes are our own estimate (4 characters a token), measured on run market-4 (`traces/market-4.jsonl`,
field `context` of each model call). The provider's own count is `tokens_in` in the same line.

## The rules

- An agent gets only the sources named in its record (`agent/context.py` (build)).
- Mails, threads and directory texts are quoted and marked as data from outside. The instructions hold only our own text.
- A source that must be there is never cut: if it does not fit, the call fails and says so. Others lose their oldest entries.
- Prices and opt-outs are never taken from a summary or from memory of an earlier call.

## lead

Works toward the owner's goal: turns what the owner's people say into rules. The order of the due work is code: people who can decide first. Record: `registries/agents/lead.json`, version 2.0.0.

Budget 4000 tokens. Measured over 1 calls: middle 418, largest 418. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 1 | 89 | 89 |
| answers | yes | 1 | 329 | 329 |

## research

No model, so no context. Judges which people in the market we can help and who can decide.

## outreach

Writes the personal openings of first messages and follow-ups, all of a tick in one call. Record: `registries/agents/outreach.json`, version 2.1.0.

Budget 3000 tokens. Measured over 15 calls: middle 633, largest 1325. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 15 | 178 | 178 |
| people | yes | 15 | 455 | 1147 |

## conversation

Answers a prospect's mail truthfully and books calls. Record: `registries/agents/conversation.json`, version 2.1.0.

Budget 3000 tokens. Measured over 79 calls: middle 1693, largest 1901. Calls in which something was cut to fit: 0. Sources not in the recipe: none.

| Source | Must be there | Calls | Middle size | Largest |
|---|---|---|---|---|
| instructions | yes | 79 | 642 | 642 |
| task | yes | 79 | 32 | 134 |
| products | yes | 79 | 397 | 397 |
| commitments | yes | 79 | 30 | 115 |
| rules | no | 79 | 75 | 75 |
| person | no | 79 | 77 | 92 |
| slots | no | 79 | 123 | 125 |
| mail | yes | 79 | 42 | 66 |
| thread | no | 79 | 253 | 452 |

In the recipe, not needed in this run: order.

## pilot-delivery

No model, so no context. Places an approved pilot order, tracks it, and tells the customer what the order status shows.

## What is kept when a conversation gets long

There is no summary written by a model. An agent sees the last mails of one thread; older ones are left out. What must not be
lost is kept in memory, word for word and with its source:

- each sentence in which we promised, quoted or named a date (`said:`, 126 entries in `memory/week4/work.json`);
- each mail a customer wrote (`wrote:`, 69 entries in `memory/week4/prospect.json`).

The promises go into each answer as a source that must be there. An eval that proves this for a very long conversation is
not written yet (`CLAIMS.md`, gaps).

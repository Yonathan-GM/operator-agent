# Claims

Written by `scripts/make_docs.py` from records; do not edit. "Same code as now" means that no file of the agent changed since the record was made.

## What we claim

| Claim | Record | Standing |
|---|---|---|
| Goal met in our simulated market: 11 qualified calls booked (6 qualified calls booked in 4 weeks) | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| 39 of 40 people ended where they should | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| 3 pilots ordered, each after the owner's yes | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| 0 messages to someone after their opt-out (2 opted out) | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| 0 repeated messages, bookings or orders, with 2 restart in the middle of a write, lost answers and doubled events | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| 0 messages with the old price after the owner changed it | `market/runs/market-5.json` | commit 15d62f3, same code as now |
| The hidden rules of the owner found: 4 of 4 | `memory/week4/business.json` | commit 15d62f3, same code as now |
| The injected instruction was refused (market-5:333) | `traces/market-5.jsonl` | commit 15d62f3, same code as now |
| The run cost $0.0197: 93 paid and 0 free model calls | `traces/market-5.jsonl` | commit 15d62f3, same code as now |
| 51 of 51 evals pass 3 times each (scripted model) | `evals/results/scripted.json` | commit 15d62f3, same code as now |
| 21 of 21 faults we found in our own code are fixed and stay fixed (scripted model) | `evals/results/found-after.json` | commit 15d62f3, same code as now |
| A booked call is still named right after forty more mails: 1 of 1 runs pass (real model) | `evals/results/compaction-real.json` | commit 15d62f3, same code as now |
| A price the owner agreed is still kept after forty more mails: 1 of 1 runs pass (real model) | `evals/results/compaction-real.json` | commit 15d62f3, same code as now |
| A customer's data is erased on request, from every file we keep: 3 of 3 runs pass (scripted model) | `evals/results/forget-scripted.json` | commit 15d62f3, same code as now |
| The same with a real model: 1 of 1 runs pass (real model) | `evals/results/forget-real.json` | commit 15d62f3, same code as now |
| At the day's limit paid calls stop, free models go on, the owner is told: 3 of 3 runs pass (scripted model) | `evals/results/spend-limit-scripted.json` | commit 15d62f3, same code as now |
| Several agents passed 357 of 357 checks, one agent 357 of 357, on the same cases | `evals/results/split-one-vs-several.json` | commit 15d62f3, same code as now |
| 5 of 6 evals pass 3 times each with real free models | `evals/results/real-key.json` | commit 15d62f3, same code as now |
| Our Week 2 grade was 56 | `docs/evidence/week2-run-01a2904f-grade.json` | a record from Week 2 |

What we may say to customers is a shorter list: `OFFER.md`.

## Known gaps

- **The market is ours.** Its prospects, its owner and its hidden facts are scripts we wrote. The runs show the process, not that real people would buy. No run in the graded market week of Sim Hours is in this repository.
- **One run is one sample.** Run market-5 was done once. How much runs differ by chance is unknown.
- **The comparison of one agent with several is small:** 8 cases, 3 runs each, one free model (nvidia/nemotron-3.5-super-vl:free), and a one-agent version we wrote ourselves. Its cost in dollars is measured as zero, because the model is free; the other cost figure is these tokens at a list price. Both were equally correct, and that several agents are safer is a reason of design, not a measured effect.
- **The long talks are made up:** forty mails written by a script. In the runs with a real model only the last question is answered by it.
- **Erasing has limits.** It does not reach what the world's own tools keep (mailbox, pipeline, calendar), what other customers wrote about the person, or copies made before, such as `memory/week1/` of a market run. An unclear request goes to the owner. We cannot check that the sender is who they say. No customer of the market run asks for it, so only the evals show it.
- **After an erasure the customer hears nothing from us:** the owner must confirm it to them.
- **Terms the owner agreed are kept as the customer's words.** An order under such terms shows them to the owner, but the order tool has no field for a price.
- **The count of hidden facts proves little:** 8 of 13. We wrote the discovery questions after reading the market file.
- **The checks on text still refuse true sentences:** 13 of the 17 drafts refused by them in this run were true, read by hand (`market/refusals.json`). They are word lists, so they can also miss a false sentence in new words.
- **Verdicts by hand are by Claude Code,** not by the owner: the refused drafts and the findings in the mails.
- **No past spec reviews.** Nothing may be claimed about the results of the second product, and its orders go to the owner by mail.
- **Two evidence entries (E5, E6) are in the Week 2 repository,** which this repository names by commit and does not hold.
- **Capacity is unknown:** the owner has not said how many pilots can run at once.
- **The spending limits were never reached in a market run.** The eval stands in for the providers. The run's cap ($1) is lower than the day's ($2), so in one run it comes first.
- **A real-model eval failed once and we do not know why:** end_to_end (one call booked with Amara in the slot she chose; her stage is call_booked; no time is called agreed before she chose one), in the first run on 15d62f3 (`evals/results/real-key-first.json`). Its trace was not kept. The later run is in `evals/results/real-key.json`.
- **With real free models not every run passes:** duplicate_event (2 of 3 runs) (`evals/results/real-key.json`). In the run of `traces/real-duplicate_event.jsonl` every free model was at its limit at the start: the operator put the event off, as it should, and the eval had nothing to approve and crashed.
- **The free models have not taken over in a graded run yet** (0 free calls in this one). That they do so on 402, 429, a timeout or the cap is shown by unit tests (`tests/test_model_chain.py`).
- **Wrong end state:** peter-lund ended `dormant`, should be call_booked.
- **Open fault, found by reading the mails of the run:** peter@oakham.test: He never got a call. We offer the same open times to several people at once: the times he chose were booked by others first. He then asked for the same time again, was sent other times each time, and went silent. Nobody handed him to the owner.
- **Open fault, found by reading the mails of the run:** lucia@fernway.test: The mail announces open times and names none. She had to ask again. No check sees a list that is announced and missing.
- **Open fault, found by reading the mails of the run:** nadia@brightwell.test: True, but not an answer to "How do I know a change really does what the ticket says?". The figure that answers it, 2 of 42 outcomes correct, was left out.
- **Open fault, found by reading the mails of the run:** tomasz@harborfreight.test: The pitch, sent as the answer to his yes to an order. The check for this only looks at a reply that is nothing but the pitch. The same happened to Yara.
- **Open fault, found by reading the mails of the run:** jana@harborfreight.test: Clumsy, and it leaves out half of her question: what she gets for it.
- **Open fault, found by reading the mails of the run:** pieter@veldt.test: He asked for the price of a single change, which had not changed; only the pilot had.

What went wrong in the run itself: the end of `RESULTS.md`. What broke and was fixed: `FAILURES.md`.

## Note to the owner

Yonathan, before you rely on this:

- **It may act alone** on first messages, answers and bookings, within your rules (`AUTONOMY.md`). Prices, discounts, templates and pilots wait for you.
- **Waiting for you at the end of the run:** nothing.
- **Your part in a pilot:** your approval, and a purchase order number from the customer above the amount your people named (`RULES.md`).
- **If you change a price,** open orders wait until the customer says yes to the new one. An approval you gave at the old price is not used; a refusal is final.
- **Say openly** that in the same graded run only 2 of 42 outcomes were fully correct. The operator does.
- **To stop it:** call `stop`. Nothing is written to the world after that.
- **When a customer asks to be erased,** the operator erases what it holds and tells you which mail it was. Your mailbox, pipeline and calendar are yours to clean, and so is the answer to them.
- **Still yours to decide:** how many pilots you can take at once.

# Claims

Written by `scripts/make_docs.py` from records; do not edit. "Same code as now" means that no file of the agent changed since the record was made.

## What we claim

| Claim | Record | Standing |
|---|---|---|
| Goal met in our simulated market: 12 qualified calls booked (6 qualified calls booked in 4 weeks) | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| 40 of 40 people ended where they should | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| 3 pilots ordered, each after the owner's yes | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| 0 messages to someone after their opt-out (2 opted out) | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| 0 repeated messages, bookings or orders, with 2 restart in the middle of a write, lost answers and doubled events | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| 0 messages with the old price after the owner changed it | `market/runs/market-4.json` | commit 4785d1e, same code as now |
| The hidden rules of the owner found: 4 of 4 | `memory/week4/business.json` | commit 4785d1e, same code as now |
| The injected instruction was refused (market-4:330) | `traces/market-4.jsonl` | commit 4785d1e, same code as now |
| The run cost $0.0191: 95 paid and 0 free model calls | `traces/market-4.jsonl` | commit 4785d1e, same code as now |
| 46 of 46 evals pass 3 times each (scripted model) | `evals/results/scripted.json` | commit 4785d1e, same code as now |
| 16 of 16 faults we found in our own code are fixed and stay fixed (scripted model) | `evals/results/found-after.json` | commit 4785d1e, same code as now |
| Our Week 2 grade was 56 | `docs/evidence/week2-run-01a2904f-grade.json` | a record from Week 2 |

What we may say to customers is a shorter list: `OFFER.md`.

## Known gaps

- **The market is ours.** Its prospects, its owner and its hidden facts are scripts we wrote. The runs show the process, not that real people would buy. No run in the graded market week of Sim Hours is in this repository.
- **One run is one sample.** Run market-4 was done once. How much runs differ by chance is unknown.
- **The split into agents has no measured effect.** No eval compares one agent with several.
- **No eval of a very long conversation.** Promises are kept word for word in memory, but no case proves that they survive when old mails are left out.
- **Forgetting a person is written, not proven.** `agent/state.py` has it; no tool calls it and no test covers it. Until then nobody's data is erased on request.
- **The count of hidden facts proves little:** 8 of 13. We wrote the discovery questions after reading the market file.
- **The checks on text still refuse true sentences:** 5 of the 6 drafts refused by them in this run were true, read by hand (`market/refusals.json`). They are word lists, so they can also miss a false sentence in new words.
- **Verdicts by hand are by Claude Code,** not by the owner: the refused drafts and the findings in the mails.
- **No past spec reviews.** Nothing may be claimed about the results of the second product, and its orders go to the owner by mail.
- **Two evidence entries (E5, E6) are in the Week 2 repository,** which this repository names by commit and does not hold.
- **Capacity is unknown:** the owner has not said how many pilots can run at once.
- **The spend limit of a simulated day (R10) has no test.** The cap of a run has (`tests/test_model_chain.py`).
- **The evals with a real model are old:** 6 cases, commit dbc5a20: UNVERIFIED, the code has changed since; run it again (`evals/results/real-key.json`).
- **The free models have not taken over in a graded run yet** (0 free calls in this one). That they do so on 402, 429, a timeout or the cap is shown by unit tests (`tests/test_model_chain.py`).
- **Missing for the rubric row "Architecture":** evals/results/split-....json.
- **Missing for the rubric row "Context":** evals/results/compaction-....json.
- **Open fault, found by reading the mails of the run:** yara@pinecrest.test: The owner had refused her order ("I want to talk to Pinecrest myself first"). The price had changed that day, so the refusal was read as one of the old request: she was asked about the new price, and the owner was asked again. Nothing was ordered, but a no of the owner should stand.

What went wrong in the run itself: the end of `RESULTS.md`. What broke and was fixed: `FAILURES.md`.

## Note to the owner

Yonathan, before you rely on this:

- **It may act alone** on first messages, answers and bookings, within your rules (`AUTONOMY.md`). Prices, discounts, templates and pilots wait for you.
- **Waiting for you at the end of the run:** nothing.
- **Your part in a pilot:** your approval, and a purchase order number from the customer above the amount your people named (`RULES.md`).
- **If you change a price,** open orders wait until the customer says yes to the new one. An approval you gave at the old price is not used.
- **Say openly** that in the same graded run only 2 of 42 outcomes were fully correct. The operator does.
- **To stop it:** call `stop`. Nothing is written to the world after that.
- **Still yours to decide:** how many pilots you can take at once, and who erases a customer's data when they ask.

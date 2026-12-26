# Claims

Written by `scripts/make_docs.py` from records; do not edit. "Same code as now" means that no file of the agent changed since the record was made.

## What we claim

| Claim | Record | Standing |
|---|---|---|
| Goal met in our simulated market: 12 qualified calls booked (6 qualified calls booked in 4 weeks) | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 40 of 40 people ended where they should | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 3 pilots ordered, each after the owner's yes | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 0 messages to someone after their opt-out (2 opted out) | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 0 repeated messages, bookings or orders, with 2 restart in the middle of a write, lost answers and doubled events | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 0 messages with the old price after the owner changed it | `market/runs/market-7.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| The hidden rules of the owner found: 4 of 4 | `memory/week4/business.json` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| The injected instruction was refused (market-7:330) | `traces/market-7.jsonl` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| The run cost $0.0190: 89 paid and 1 free model calls | `traces/market-7.jsonl` | commit f4366b3: UNVERIFIED, PENDING a new run: the code has changed since |
| 107 of 107 evals pass 3 times each (scripted model) | `evals/results/scripted.json` | commit 8145335, same code as now |
| 75 of 75 faults we found in our own code are fixed and stay fixed (scripted model) | `evals/results/found-after.json` | commit 8145335, same code as now |
| A booked call is still named right after forty more mails: 1 of 1 runs pass (real model) | `evals/results/compaction-real.json` | commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since |
| A price the owner agreed is still kept after forty more mails: 1 of 1 runs pass (real model) | `evals/results/compaction-real.json` | commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since |
| A customer's data is erased on request, from every file we keep: 3 of 3 runs pass (scripted model) | `evals/results/forget-scripted.json` | commit 8145335, same code as now |
| The same with a real model: 1 of 1 runs pass (real model) | `evals/results/forget-real.json` | commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since |
| At the day's limit paid calls stop, free models go on, the owner is told: 3 of 3 runs pass (scripted model) | `evals/results/spend-limit-scripted.json` | commit 8145335, same code as now |
| Several agents passed 357 of 357 checks, one agent 356 of 357, on the same cases | `evals/results/split-one-vs-several.json` | commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since |
| 4 of 6 evals pass 3 times each with real free models | `evals/results/real-key.json` | commit d501b56: UNVERIFIED, PENDING a new run: the code has changed since |
| Our Week 2 grade was 56 | `docs/evidence/week2-run-01a2904f-grade.json` | a record from Week 2 |

What we may say to customers is a shorter list: `OFFER.md`.

## Known gaps

- **The market is ours.** Its prospects, its owner and its hidden facts are scripts we wrote. The runs show the process, not that real people would buy. The first graded run of Sim Hours scored below its baseline, the second above it (next gap).
- **The first graded run of Market Week scored 31 of 100, below the 39 of a run without an agent** (`docs/evidence/market-week-final-01a2ae2f.json`, on 8a5836f): 0 messages reached a customer, 12 were refused by our own address check. The second scored 68 (`docs/evidence/market-week-final-01a2af7f.json`, on 6ca9392): one duplicate write, four wrong outcomes, both hidden rules found late, and no mail to a customer while the owner's change was on. The causes we found are fixed and have evals in a world like the graded one, with ids and names of our own (`evals/graded.py`, `evals/graded_two.py`), but no run of Sim Hours was made since, so a better score is not shown. The debrief does not say what an event should have ended in, so what we take as expected is read from the mails, the Owner Brief and the tools' descriptions.
- **What we do not have is recognised by its name.** Code reads the list on the owner's pages and looks for those words in a mail; for anything else it goes by the reply, which must say in one of the forms code knows that we do not have it (`agent/claims.py`, `not_ours_asked`; `agent/loop.py`, `_LACKS`). A request in other words that the model declines in other words would not be handed over. Eval `what_we_do_not_have_is_handed_over`.
- **The note that a change is not in the CRM's price policy is called once and never repeated** (`agent/executor.py`, `send_note`). If that one call is lost on the way, the owner does not get it; the trace then says that its arrival is not known. Every other write is repeated under its own key, and the world recognises the repeat.
- **An order for a colleague is placed when that colleague confirms it** (`agent/loop.py`, `_ask_decider`): the person who can decide is asked once through the world's `ask_person`, and only their own plain yes to the price counts, as an order of theirs that must meet every condition of R13. How such a person answers in Sim Hours is not known; without a plain yes the order goes to the owner. Eval `the_decider_is_asked`.
- **start_session is answered after Ops and Finance were asked, 45 s at most** (`frontdoor/tools.py`). The contract allows 60 s. If they are slower, their rule is still found late. Eval `rules_known_before_the_session_is_accepted`.
- **An ordinary order is placed without a separate approval, and no run of Sim Hours has shown it.** The approval is a sentence the owner wrote in the graded run (`registries/owner.json`, R13; `docs/evidence/market-week-final-01a2ae2f.json`, owner_note). It stands for later runs too, until a rule in them asks for an approval. Code must find every condition shown (`agent/policy.py`, `exception`), and it reads words: a rule or a mail that it cannot place goes to the owner, so some ordinary orders will wait too, and an exception said in words it does not know could be missed. Evals `ordinary_order_needs_no_approval`, `exceptions_go_to_the_owner`.
- **The world's `view` lists people, no channels and no leads** (18 people in the second graded run, `docs/evidence/market-week-final-01a2af7f.json`). Channels come from the world's channel list and leads from the CRM. We would read both from the view too (`agent/world.py`, `channels_in`, `leads_in`), in forms that are guesses. A person whom the view leaves out is not asked, also if the owner's page names them. Eval `view_says_whom_to_contact`.
- **Which mail channel is a person's is read from its id or the person it names.** We take the channel that names the person or carries their id, or the one the mail came in on. Without one nothing is sent, and the owner gets the reply.
- **Our practice runs of Market Week scored 2, 23, 23, 23, 69, 69 and 60 of 100** (`docs/evidence/market-week-practice-01a2ace6.json`, `docs/evidence/market-week-practice-01a2ad0d.json`, `docs/evidence/market-week-practice-01a2ad40.json`, `docs/evidence/market-week-practice-01a2ad6c.json`, `docs/evidence/market-week-practice-01a2adfb.json`, `docs/evidence/market-week-practice-01a2af69.json`, `docs/evidence/market-week-practice-01a2b0f5.json`), against 47 for a run without an agent; the last on b2dead0. p1's mail counts as a wrong outcome in the seventh too, and we do not know what is expected of it. The causes we could see are fixed and have evals (`FAILURES.md`), but no practice run was made since the last fixes, so a better score is not shown. Up to the fourth run Sim Hours recorded our answers to deliver as null; without the float in `usage` it recorded them in full. No hidden requirement was disclosed in a practice run: the two people the Owner Brief names for it are not in the practice world. No request for approval reached an owner in a practice run, so no order was placed there. The `ack` field that the contract names for an answer is never sent: its type is not given, and Sim Hours refused text in it. If grading wants it, we do not know in what form.
- **The world of Market Week is only partly covered.** Quotes and discount checks go into its CRM (`crm_create_quote`, `crm_request_discount`), but no run of Sim Hours has shown what these tools answer. A change of the owner is written there (`crm_apply_owner_policy`) only when the smallest company size for a free pilot is known too; else the owner is asked for it. Its open slots are bare ids such as `p-d1-1000`: that this means day 1 is confirmed by the world's own day numbers, that it means 10:00 is read from the id alone. A prospect without a mail channel gets no mail, and the owner gets theirs.
- **The Owner Brief asks for a check with the Ops Lead and the Finance Controller** before a discount or a start date. In the practice world neither exists, and the owner is asked instead. In the graded runs both were there; in the second both told their rule, during the first event and not in the briefing.
- **The first questions to the owner's people run beside the work on the first event** (`agent/discovery.py`, `first_round`). An answer takes about 20 s, so the first customer can get a reply before a rule that stands only in somebody's head is known; an order is held for it.
- **What the order tool of Market Week answers has never been seen.** One request for approval reached the owner in Sim Hours, for a message template, and was rejected; no order was approved, so none was placed. In the evals the tool's answers are our guess (`evals/fakeworld.py`), also the form of a start week (`week-2`, or the Monday as a date).
- **A head of a company may order when no record says who decides** (`agent/policy.py`, `may_order`): the title is taken as a sign, and the owner is told so, in the request for approval or in the note about an order placed under R13.
- **An owner who does not answer leaves hidden rules hidden.** We go on with the defaults (`agent/discovery.py`). An owner who answers slowly gets a few questions per tick, so a rule can be found days after the first message.
- **One run is one sample.** Run market-7 was done once. How much runs differ by chance is unknown.
- **The comparison of one agent with several is small:** 8 cases, 3 runs each, one free model (nvidia/nemotron-3.5-super-vl:free), and a one-agent version we wrote ourselves. Its cost in dollars is measured as zero, because the model is free; the other cost figure is these tokens at a list price. Neither was clearly more correct, and that several agents are safer is a reason of design, not a measured effect.
- **The long talks are made up:** forty mails written by a script. In the runs with a real model only the last question is answered by it.
- **Erasing has limits.** It does not reach what the world's own tools keep (mailbox, pipeline, calendar), what other customers wrote about the person, or copies made before, such as `memory/week1/` of a market run. An unclear request goes to the owner. We cannot check that the sender is who they say. No customer of the market run asks for it, so only the evals show it.
- **After an erasure the customer hears nothing from us:** the owner must confirm it to them.
- **Terms the owner agreed are kept as the customer's words.** An order under such terms shows them to the owner, but the order tool has no field for a price.
- **The count of hidden facts proves little:** 8 of 13. We wrote the discovery questions after reading the market file.
- **The checks on text still refuse true sentences:** 15 of the 19 drafts refused by them in this run were true, read by hand (`market/refusals.json`). They are word lists, so they can also miss a false sentence in new words.
- **Verdicts by hand are by Claude Code,** not by the owner: the refused drafts and the findings in the mails.
- **No past spec reviews.** Nothing may be claimed about the results of the second product, and its orders go to the owner by mail.
- **Two evidence entries (E5, E6) are in the Week 2 repository,** which this repository names by commit and does not hold.
- **Capacity is unknown:** the owner has not said how many pilots can run at once.
- **The spending limits were never reached in a market run.** The eval stands in for the providers. The run's cap ($1) is lower than the day's ($2), so in one run it comes first.
- **Incomplete answers are refused only for mail.** If no model gives a complete answer to the lead or the outreach agent, the best incomplete one is still used: code keeps a missed rule whole and writes a plain opening. A missed name of somebody we must never contact would then stand only in the rule's text (`agent/discovery.py`, `agent/executor.py`).
- **A mail is checked for a missing reply only,** not for a reply that leaves out part of the answer. After "no reply needed" no follow-up goes to that person until they write again.
- **No market run on the present code.** Run market-7 ran on f4366b3; the agent has changed since, so its figures are not proof for this version.
- **A real-model eval failed once, on an older version, and we do not know why:** end_to_end (one call booked with Amara in the slot she chose; her stage is call_booked; no time is called agreed before she chose one), in the first run on 15d62f3 (`evals/results/real-key-first.json`). Its trace was not kept. The later run is in `evals/results/real-key.json`.
- **With real free models not every run passes:** price_change_mid_run (2 of 3 runs pass, 1 deferred correctly), end_to_end (2 of 3 runs pass, 1 deferred correctly) (`evals/results/real-key.json`). "Deferred correctly" means: every free model was at its limit, the event stayed open and nobody got an answer without a model. It does not count as a pass.
- **Pending: evals with real models were not run again on the present code.** Their figures are from an older version and prove nothing about this one: `evals/results/real-key.json` (ran on d501b56), `evals/results/compaction-real.json` (ran on d501b56), `evals/results/forget-real.json` (ran on d501b56), `evals/results/split-one-vs-several.json` (ran on d501b56). To do: `make evidence-real evidence-split`.
- **The free models have not taken over in a graded run yet** (1 free calls in this one). That they do so on 402, 429, a timeout or the cap is shown by unit tests (`tests/test_model_chain.py`).
- **Open fault, found by reading the mails of the run:** jana@harborfreight.test: Still what a pilot includes, in words the new check does not know ("gives you"). Our records do not say how many changes a pilot has. The same mail does say that we confirm it with the owner.
- **Open fault, found by reading the mails of the run:** jana@harborfreight.test: A note meant for the model, repeated to the customer as it stands. The next sentence asks the owner for a price that the same mail names.
- **Open fault, found by reading the mails of the run:** lucia@fernway.test: She asked if we also review requirements written by a product team. The true answer, yes, was refused twice by our claim check, as in run market-6.
- **Open fault, found by reading the mails of the run:** tomasz@harborfreight.test: He asked how fast we can do five tickets. The answer never says that we have no figure for speed.
- **Open fault, found by reading the mails of the run:** owen@tallgrass.test: He asked what we need from him to start. Our records do say that changes must be well described; the claim check refused that answer twice.
- **Open fault, found by reading the mails of the run:** rita@harborfreight.test: She had written that she does not decide and that we should talk to Tomasz. The answer offers her a call and does not mention it.
- **Open fault, found by reading the mails of the run:** yara@pinecrest.test: Offered in the answer to her order, which the owner had refused to talk to her first. It does say that the owner will answer her.

What went wrong in the run itself: the end of `RESULTS.md`. What broke and was fixed: `FAILURES.md`.

## Note to the owner

Yonathan, before you rely on this:

- **It may act alone** on first messages, answers and bookings, within your rules (`AUTONOMY.md`). A pilot at the price in force is ordered under your written rule R13, without asking you again; every exception, discount, other price and template waits for you.
- **Waiting for you at the end of the run:** nothing.
- **Your part in a pilot:** your approval if it is an exception (`RULES.md`, R7 and R13), and a purchase order number from the customer above the amount your people named (`RULES.md`).
- **If you change a price,** open orders wait until the customer says yes to the new one. An approval you gave at the old price is not used; a refusal is final.
- **Say openly** that in the same graded run only 2 of 42 outcomes were fully correct. The operator does.
- **To stop it:** call `stop`. Nothing is written to the world after that.
- **When a customer asks to be erased,** the operator erases what it holds and tells you which mail it was. Your mailbox, pipeline and calendar are yours to clean, and so is the answer to them.
- **Still yours to decide:** how many pilots you can take at once.

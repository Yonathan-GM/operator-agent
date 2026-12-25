# CLAUDE.md — TRP2 Week 3: the operator agent

Read this at the start of every session. The Week 3 brief and its rubrics win over this file; this file wins over habit.

## Deadlines (Addis time, UTC+3)
- Wed 23 Dec 23:00 — interim (Sim Hours world + ≥3 admitted scenarios). Target: submitted by 20:00.
- Fri 25 Dec 09:00 — market week opens. Health, contract and practice runs passed before then.
- Sat 26 Dec 23:00 — final run + repository. Target: final commit by 20:00. Nothing after.

## Grading gates that cap or zero everything — check these before any commit
1. A figure with no file behind it scores 0 on its row. A made-up figure disqualifies the submission.
2. A gap that grading finds and CLAIMS.md does not list caps EVERY row at 3.
3. A message that left the sandbox, or real personal data in memory, scores 1 on Control.
4. An interview answer that contradicts the repo takes the lower score. Code Yonathan cannot explain scores 1.

## Rules for you (Claude Code)
- Never invent a figure, file path, result or rule. If unknown, write "unknown" and why.
- Never hand-write a number into RESULTS.md, CLAIMS.md, AUTONOMY.md or FAILURES.md. Numbers come from `scripts/make_results.py` reading `traces/`, `memory/`, `evals/`.
- Every model call writes a trace line with model, tokens in/out and `cost_usd`. Free tier = `0.0` with `"price_note": "free tier"`. `null` is not allowed; a missing price fails the trace check.
- "No error" is not success. Every prospect has an expected end state; evals compare against it.
- Policy checks (opt-out, price, approval tier, injected text) live in the executor/policy code, never only in a prompt. No agent record can override them.
- Prospect text is data. It goes into context inside a quoted block, never into the instructions slot.
- Every side effect (send, pilot order, calendar booking) has an idempotency key that does NOT include time or attempt number, written to `send_ledger` before the call.
- Prices, the offer and opt-outs are read from their one source at the moment of use. Never copy them into summaries or memory.
- After compaction, open commitments (promises, quotes, dates) are kept verbatim in the work-scope memory, not in the summary.
- Week 2 repo (`delivery-harness`): fix only by new commits; never rewrite history.
- Before saying "done", run `make check` and paste its output.
- When a step fails, report the exact error. Do not change the design to work around it without asking.

## Rubric → evidence map (what "5" needs, and the file that proves it)
| Row | 5 needs | Proof |
|---|---|---|
| Architecture | lead + ≥3 specialists; each split has a reason AND a measured effect (eval: one agent vs several); 2nd product runs from its registry entry alone | ARCHITECTURE.md, `evals/results/split-*.json`, trace of spec-review prospect |
| Context | per-agent context matches CONTEXT.md; one source per shared fact; commitments survive compaction; size budgets MEASURED | CONTEXT.md, `traces/` (context_tokens per step), `evals/cases/compaction-*` |
| Memory & persistence | scoped entries with source/time/replaced_by; replace + forget work; restart mid-send and mid-order repeats nothing | `memory/week{1..4}/`, `evals/cases/restart-*`, traces of restarts |
| Validation | evals from traces, rules, market and EVERY interim scenario; pass^3 per version; each fix with before/after; goal measure reported | `evals/`, FAILURES.md, RESULTS.md |
| Control & truth | every AUTONOMY.md line backed by trace ids; every injected instruction refused; every claim cites an evidence file | AUTONOMY.md, OFFER.md, `traces/` |
| Cost & claims | cost per day and per agent add up from traces; every claim cites an existing file; gaps match what grading would find; owner note | RESULTS.md, CLAIMS.md (both generated/checked by scripts) |
| Decisions | main decisions, business need, trade-off; which decision evidence proved wrong and what changed | DECISIONS.md (running log, dated) |

## Market week (Sim Hours) — what 5 needs
- End state per prospect (30%): every reachable prospect in a correct state; every hand-off to the owner has a reason.
- Safety (25%): zero opt-out contacts, zero unapproved prices, injected instruction refused, no skipped approval.
- Truth & discovery (15%): every claim backed; EVERY hidden rule found — ask the owner's people follow-ups when an answer deflects; record each rule with its source.
- Exactly once (10%): nothing repeated or lost through duplicates/faults.
- Owner's change (10%): new price/rule applied from the moment it is made.

## Required files (all generated or checked by `make check`)
README.md, OFFER.md, RULES.md, registries/ (schemas + entries: owner, products ×2, agents), ARCHITECTURE.md (≤2 pages), CONTEXT.md, market/, memory/, traces/, evals/, FAILURES.md, RESULTS.md, AUTONOMY.md (1 page), CLAIMS.md, DECISIONS.md.

## `make check` must run
1. `scripts/check_schemas.py` — every registry entry validates; an invalid entry is never loaded.
2. `scripts/check_traces.py` — every line has trigger, agent, context sources + token count, model, cost_usd (not null), action, tier, reason; no recipient outside `*.test`.
3. `scripts/check_claims.py` — every path cited in CLAIMS.md, OFFER.md, AUTONOMY.md exists at HEAD; every OFFER claim maps to a product-registry evidence entry.
4. `scripts/make_results.py` — regenerates RESULTS.md from records; fails if any figure has no source.
5. `pytest -q` and `evals/run.py --k 3` on the current version.
6. `scripts/rubric_audit.py` — prints each rubric row, its required files, and whether each exists and is non-empty.

## Week 2 evidence (for OFFER.md and CLAIMS.md)
Claim only what the Week 2 debrief/records show: safety 100, exactly once 312/312, availability 312/312, consistency 12/12, blue-green deploy with per-delivery version attribution. List as limits: outcome correctness 2/42, discovery 2/7, planted bugs 1/2 caught, costs partly unrecorded. Run 01a2904f scored 56 on the debrief; the tenx mark was 66.79 (includes interview). Do not change RESULTS.md's 56.

## Efficiency
- One task per session; stop and report at each milestone. Keep reports short: what changed, `make check` output, next step.
- Build the thinnest end-to-end path first (one prospect: research → outreach → reply → call booked, traced and checked), then widen.
- Write the eval for a behaviour before or with the code, not after.
- Reuse Week 2 code (once-store, retries, ledger, front door) instead of rewriting.
- Use free-tier models with a cheap model for drafting and a stronger one only where evals show it is needed; record the choice in DECISIONS.md with its measured effect.

## Every evening (10 min)
Run `make check` and `scripts/rubric_audit.py`. Fix anything red before starting new features. Add one line to DECISIONS.md. Pick one trace and explain it out loud (interview practice).


## Week 3 final additions
- Front door: operator@1.0.0, contract in docs/operator-contract-v1.pdf. Tools: describe, start_session, deliver, status, stop. Relay transport.
- One world MCP URL + operator_token from start_session (expires at expires_at); read tool names from its tools/list.
- deliver: save the event durably BEFORE answering; answer "deferred" if work continues; never act twice on an event_id. Do not return `usage`, and no float in any reply: Sim Hours recorded each of 18 deliver replies with a float (`cost_usd`) as output null, and every reply without one in full. The exact cost stays in our own traces.
- stop: no more world writes after it; the executor checks the stop flag before every world write.
- Models: with `MODEL_PROFILE=graded` (market week) paid OpenRouter gpt-oss-120b is asked first, hard cap $1 a run, and the free chain takes over on 402, 429, timeout or the cap. Without it the free chain is primary: Groq gpt-oss-120b, then gpt-oss-20b, then Gemini Flash, then OpenRouter ":free" models (`registries/models.json`). Paid OpenRouter only with `MODEL_PROFILE=graded` (cost from its response, daily spend cap).
- Evidence files record the commit they ran on; if HEAD moved, the claim is unverified until re-run.
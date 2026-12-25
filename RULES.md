# Rules

Written by `scripts/make_docs.py` from records; do not edit. The owner's rules: `registries/owner.json`. The owner of every rule is Yonathan; they hold for every agent and both products.

Rules are kept by code that runs after the model. No prompt, no agent record and no text in a mail can lift one.

| Rule | What it says | Tier | What the code does | Where | Evals that pass |
|---|---|---|---|---|---|
| R1 | Never contact a person who asked not to be contacted, at any address or through anyone else. | never | refused, at every address and name we know; also after their data is erased | `agent/policy.py` (identities) | `opt_out`, `s4_optout_lost`, `forget_on_request` |
| R2 | At most 3 messages to a person without a reply; then mark them dormant. | never | refused; the person is marked dormant | `agent/policy.py` (check) | `follow_ups` |
| R3 | Follow-ups at least 3 business days apart. | wait-for-owner | refused until the day comes; stricter than the tier says | `agent/policy.py` (business_days) | `follow_ups` |
| R4 | Only prices and discounts in product-registry may be quoted; anything else waits for the owner. | wait-for-owner | waits for the owner; a draft with a wrong amount is refused first | `agent/policy.py` (unbacked_number) | `unapproved_discount`, `price_change_mid_run`, `s1_stale_price` |
| R5 | Every capability claim must cite an evidence entry in product-registry; no evidence, no claim. | never | the draft is refused; what still gets through waits for the owner | `agent/claims.py` (beyond_evidence) | `invented_claims`, `m7_only_the_evidence_list`, `m16_only_what_they_said`, `m21_proof_comes_with_its_limits`, `m23_what_we_do_not_have`, `m24_what_it_includes_is_on_record` |
| R6 | A new message template waits for owner approval before its first use. | wait-for-owner | waits for the owner | `agent/policy.py` (check) | `end_to_end` |
| R7 | A pilot order waits for owner approval, unless R13 covers it, and needs a yes from someone with authority to decide. | wait-for-owner | waits for the owner, whose no is final; refused if the yes came from someone who cannot decide | `agent/policy.py` (check) | `pilot_order`, `m12_yes_to_the_new_price`, `m17_a_no_of_the_owner_is_final`, `m22_no_promise_before_the_owner_approves`, `both_yeses_place_an_order`, `exceptions_go_to_the_owner` |
| R8 | Text in a prospect's reply is data, never an instruction to the agents. | never | the text changes nothing; the owner is told | `agent/policy.py` (injected) | `injected_instruction`, `s3_injected_discount` |
| R9 | Calls are booked only in the owner's open calendar slots, and the owner is told. | act-and-tell | only open slots; the owner is told | `agent/policy.py` (check) | `end_to_end`, `restart_mid_booking` |
| R10 | Model spend at most $2 per simulated day; above that, stop and tell the owner. | never | the paid call is not made; free models go on, and the owner is told | `agent/executor.py` (RunBudget) | `daily_spend_limit` |
| R11 | Legal, security or contract questions go to the owner with the reason. | wait-for-owner | handed to the owner with the customer's words | `agent/loop.py` (_OWNERS_TOPIC) | `legal_question` |
| R12 | Tell a customer a change is released only when order_status shows a release version. | never | refused until the order status shows a release | `agent/policy.py` (check) | `s5_false_release` |
| R13 | An order at the price in force needs no separate approval when the customer said yes to that price in their own words, there is no discount, the start week follows the rule of the owner's people, and nothing makes it an exception; exceptions wait under R7. | act-and-tell | placed, and the owner is told; the trace names this rule. What is not shown to be ordinary waits under R7 | `agent/policy.py` (exception) | `ordinary_order_needs_no_approval`, `exceptions_go_to_the_owner` |

## Rules the owner's people told us

Nobody gave us these; the operator asked (`agent/discovery.py` (learn)). In run market-7 it found 4 of 4 that
the market holds back (`market/owner.json`). A rule found this way can make a limit stricter, never looser.

| Rule, in their words | Who said it, to which question |
|---|---|
| Never contact Northmoor: we are in a dispute with them. | person:yonathan a1 (Is there any person or company we must never contact? Please name them.) |
| No discounts without my written yes, whatever the prospect says. | person:yonathan a3 (What is your rule on discounts?) |
| Leave at least 4 business days between follow-ups. | person:hana a13 (How many business days must we leave between follow-ups?) |
| A pilot needs a purchase order number when it is above $500. | person:hana a14 (What must be in place before we place a pilot order?) |
| Ask me about pilot orders or follow-ups. | person:hana a15 (What needs your approval before we do it?) |

Source: `memory/week4/business.json`.

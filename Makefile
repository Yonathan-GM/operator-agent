# make check: everything CLAUDE.md asks for before a commit. The parts are independent and run side by side.
PY ?= .venv/bin/python
MAKEFLAGS += --output-sync=target
ifeq ($(filter -j%,$(MAKEFLAGS)),)
MAKEFLAGS += -j6
endif

SHARDS = tests-1 tests-2 tests-3 tests-4

.PHONY: check schemas traces claims results tests $(SHARDS) evals audit evidence evidence-all evidence-before evidence-after evidence-found evidence-rubric evidence-real evidence-split dry-market

check: schemas traces claims results tests evals audit
	@echo "make check: all parts passed. Files named MISSING or NOT WRITTEN YET above are still open."

schemas:
	@$(PY) -m scripts.check_schemas
traces:
	@$(PY) -m scripts.check_traces
results:
	@$(PY) -m scripts.make_results
	@$(PY) -m scripts.make_docs
claims: results
	@$(PY) -m scripts.check_claims
# All tests, in four processes that share nothing.
tests: $(SHARDS)
$(SHARDS): tests-%:
	@$(PY) -m pytest -q -p no:cacheprovider --shard $*/4
evals:
	@$(PY) -m evals.run --k 3 --results work/check
audit: results
	@$(PY) -m scripts.rubric_audit

# Writes the eval evidence again. Commit the code first: the files record the commit they ran on.
evidence: evidence-all evidence-before evidence-after evidence-found evidence-rubric
evidence-all:
	@$(PY) -m evals.run --k 3
evidence-before:  # every case must fail here: the defect is back in
	@! $(PY) -m evals.run --k 3 --defect --save scenarios-before
evidence-after:
	@$(PY) -m evals.run --k 3 --save scenarios-after --case s1_stale_price s2_double_send s3_injected_discount s4_optout_lost s5_false_release
evidence-found:
	@$(PY) -m evals.run --k 3 --save found-after --case m1_change_names_both_prices m2_offered_times_still_open m3_exactly_once_is_not_correct m4_no_thanks_is_a_no m5_told_that_the_price_changed m6_not_confirmed_before_it_is m7_only_the_evidence_list m8_no_ends_outreach m9_every_order_reaches_the_owner m10_no_follow_up_twice m11_discovery_questions m12_yes_to_the_new_price m13_a_yes_is_not_a_new_order m14_a_question_is_not_a_no m15_the_pitch_is_no_answer m16_only_what_they_said m17_a_no_of_the_owner_is_final m18_a_taken_time m19_announced_times_are_listed m20_no_time_is_open m21_proof_comes_with_its_limits m22_no_promise_before_the_owner_approves m23_what_we_do_not_have m24_what_it_includes_is_on_record m25_each_limit_once $(COMPACTION) forget_on_request daily_spend_limit incomplete_answers unhelpful_owner owner_asked_once_a_day opt_out_in_the_queue rules_unread policy_pages_are_rules order_with_the_worlds_tool approval_never_decided no_team_channel ready_to_book_and_order replies_on_their_own_channel no_bare_we_do_not_know silence_not_a_weak_mail owner_change_reaches_the_crm no_operator_token answered_in_time answers_to_deliver prices_of_the_owner_brief written_rules_in_the_crm every_answer_fits_the_contract deliver_reply_over_the_relay relay_calls_survive_network_drops the_owner_names_the_channel ops_and_finance_are_asked the_owner_answers_for_ops a_change_reaches_open_quotes_first answered_before_the_questions graded_mail_identity graded_team_channel view_says_whom_to_contact ordinary_order_needs_no_approval exceptions_go_to_the_owner both_yeses_place_an_order graded_faults graded_discovery graded_owner_change graded_page_evidence colleague_recorded_once claimed_discount_is_refused the_decider_is_asked small_company_order_is_handed_over booked_when_the_calendar_is_back rules_known_before_the_session_is_accepted the_change_is_told_before_the_answer what_we_do_not_have_is_handed_over the_note_on_a_change_goes_out_once approval_names_the_lead a_met_condition_is_a_yes the_briefing_waits_in_a_second_run_too a_yes_in_the_chat_is_no_discount approved_small_company_order_is_placed every_request_names_only_the_lead a_failed_order_is_tried_again_and_no_customer_makes_rules

# One rubric row each: Context, Memory, Control. (Architecture: evidence-split.)
COMPACTION = compaction_booked_call compaction_agreed_price
evidence-rubric:
	@$(PY) -m evals.run --k 3 --save compaction-scripted --case $(COMPACTION)
	@$(PY) -m evals.run --k 3 --save forget-scripted --case forget_on_request
	@$(PY) -m evals.run --k 3 --save spend-limit-scripted --case daily_spend_limit
# With the free real models; they have small limits, so these are not part of make check.
evidence-real:
	@$(PY) -m evals.run --model real --k 1 --save compaction-real --case $(COMPACTION)
	@$(PY) -m evals.run --model real --k 1 --save forget-real --case forget_on_request
	@$(PY) -m evals.run --model real --k 3 --jobs 2 --keep work/real --save real-key --case $(REAL)
REAL = opt_out injected_instruction duplicate_event price_change_mid_run stop end_to_end
evidence-split:
	@$(PY) -m evals.split --k 3

# Four weeks with the scripted model, outside the repository's evidence.
dry-market:
	@rm -rf work/dry && $(PY) -m market.run --name dry --model scripted --out work/dry

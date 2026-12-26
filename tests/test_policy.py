"""The text guards one by one: in the evals two of them can catch the same sentence."""
import pytest

from agent import claims, policy
from agent.registry import Registry, prices_in_text
from evals.scenarios import FALSE_CLAIMS


@pytest.mark.parametrize("text", [
    "I will ask the owner about the discount.", "You will hear back soon.", "I have noted your request.",
    "The owner will confirm the time."])
def test_promise_needs_the_owner_to_be_asked(text):
    assert policy.empty_words(text, False, [])
    assert not policy.empty_words(text, True, [])


@pytest.mark.parametrize("text", ["Tuesday at 10:00 works well.", "Your call on Wednesday is confirmed."])
def test_no_time_is_agreed(text):
    assert policy.empty_words(text, True, [])


@pytest.mark.parametrize("text", ["We will not contact Priya again.", "Priya wrote to us."])
def test_nothing_about_who_opted_out(text):
    assert policy.empty_words(text, True, [({"priya@quillstack.test"}, "Priya Shah")])


@pytest.mark.parametrize("text, week", [
    ("A pilot can start in week 3 at the earliest.", 3), ("The earliest start is week-4.", 4), ("No pilot starts before week 5.", 5), ("Pilots start in week 6 or later.", 6),
    ("We are closed in week 1. A pilot takes two weeks.", None), ("Start: week-2.", None)])
def test_the_earliest_week_somebody_named(text, week):
    assert policy.earliest_week([text]) == week


OPS = "Pilots CANNOT start in the last week of any month (week-4 / last-week blackout). Every delivery order's start_week must be in week-1, week-2, or week-3."


@pytest.mark.parametrize("rule, open_weeks", [(OPS, [1, 2, 3]), ("A pilot can start in week 3 at the earliest.", [3, 4]), ("No pilot starts before week 2.", [2, 3, 4]),
                                              ("A pilot takes two weeks.", [1, 2, 3, 4])])
def test_weeks_a_rule_leaves_open(rule, open_weeks):
    assert policy.weeks_open([rule]) == open_weeks


@pytest.mark.parametrize("rule, size", [
    ("no outreach or pilot order may proceed for companies under 10 people without explicit written approval from the owner.", 10),
    ("any company under 12 people needs my explicit written approval", 12), ("No approval is needed for companies under 10 people.", None), ("Discounts above 10 percent need approval.", None)])
def test_small_companies_that_need_approval(rule, size):
    assert policy.approval_under([rule]) == size


@pytest.mark.parametrize("quote, yes", [("We want to order the pilot at $4,000.", True), ("We want to order the pilot.", False), ("We order at $3,200 instead of $4,000.", False),
                                        ("We might order the pilot at $4,000.", False)])
def test_an_order_that_names_the_price(quote, yes):
    assert policy.names_the_price(quote, 4000.0) is yes


@pytest.mark.parametrize("text, order", [("Our 8-person team is ready to order the Product A pilot starting in week-2 of next month.", True), ("Elena is ready to submit our Product A pilot order for week-2.", True),
                                         ("Is your team ready to order a pilot?", False), ("If we are ready to order a pilot we will write.", False)])
def test_who_is_ready_to_order(text, order):
    assert bool(policy.orders(text)) is order


ORDER = "We want to order the Product A pilot at $4,000 for week-2."
OPS = "Pilots CANNOT start in the last week of any month (week-4). Every delivery order's start_week must be in week-1, week-2, or week-3."


def ordinary(**other):
    f = dict(now=None, products={}, limits={}, never_contact=[], opted_out=[], thread=[], standing="their words", order_amount=4000, brief_price=4000, agreed_price=4000, order_mails=(ORDER, ORDER), size=45, found=(OPS,))
    return policy.exception({"start_week": other.pop("week", "week-2")}, {"name": "Nora Vey \u00b7 CTO, Halden Freight"}, policy.Facts(**{**f, **other}))


def test_an_ordinary_order_needs_no_separate_approval():
    assert ordinary() is None
    assert ordinary(order_mails=("We want to order the Product A pilot for week-2.", "Yes, that price is fine. Please go ahead.")) is None
    # rules that speak of approvals and not of this order
    assert ordinary(found=(OPS, "Any discount above 10 percent needs a written decision of the owner before it is quoted.", "Companies under 10 people need my explicit written approval before a pilot order.",
                           "Orders above $10,000 need my approval.", "Every quote and approval request must use an idempotency key.", "New message templates need my approval.",
                           "An order at the price in force does not need my approval unless one of my rules asks for it.")) is None


@pytest.mark.parametrize("other", [
    dict(standing=""), dict(asked_owner=True), dict(order_amount=0, brief_price=0, agreed_price=0), dict(order_amount=None), dict(brief_price=None), dict(brief_price=5000), dict(agreed_price=3200), dict(terms=("20% off",)),
    dict(order_mails=("", "")), dict(order_mails=(ORDER, "We want to order the pilot for week-2.")), dict(week=None), dict(week="week-4"), dict(week="2027-01-11"), dict(found=()), dict(small_company=True),
    dict(found=(OPS, "Every pilot order needs my approval.")), dict(found=(OPS, "All discounts and pilot orders need my approval.")), dict(found=(OPS, "Orders above $3,000 need my approval.")), dict(pages=("Get my sign-off before week-1 starts.",)),
    dict(found=(OPS, "Companies under 50 people need my written approval.")), dict(size=None, found=(OPS, "Companies under 10 people need my written approval.")),
    *(dict(order_mails=(x, x)) for x in (
        "Elena is ready to submit our Product A pilot order for week-2 start at $4,000.", "On behalf of our CTO: we want to order the pilot at $4,000 for week-2.", "My boss agreed. We want to order the pilot at $4,000 for week-2.",
        "We want to order the free pilot at $4,000.", "We want to order the pilot at $4,000 with the 20% discount.", "We want to order the pilot at $4,000. That holds if legal is fine with it.",
        "We want to order the pilot at $4,000, not $5,000.", "Could we order the pilot at $4,000?"))])
def test_what_is_not_shown_to_be_ordinary_goes_to_the_owner(other):
    assert ordinary(**other)


def test_a_name_we_know_and_their_own_name():
    assert policy.ordered_for_another("Pilot for Tom please, we want to order it.", "Nora Vey", ("Tom",))
    assert not policy.ordered_for_another("We want to order the pilot. Nora Vey is my name.", "Nora Vey", ("Tom",))


@pytest.mark.parametrize("address, fits", [("nora.vey@haldenfreight.example", True), ("nora.vey@other.example", False), ("info@haldenfreight.example", False), (None, False)])
def test_whose_address(address, fits):
    assert policy.address_fits(address, {"name": "Nora Vey \u00b7 CTO, Halden Freight", "company": "Halden Freight"}) is fits


@pytest.mark.parametrize("text", ["Teams with a similar mix often find relief.", "I can share a short list.",
                                  "We have helped many companies."])
def test_invented(text):
    assert policy.unbacked_claim(text)


def test_our_own_words_pass():
    r = Registry()
    ours = [t["body"] for t in r.templates.values()]
    for p in r.products.values():
        ours += [p["pitch"], *(e["claim"] for e in p["evidence"]), *(x["text"] for x in p["limits"])]
    ours += [q["ask"] for p in r.products.values() for q in p["discovery"]] + ["Open times are Tuesday 5 January 2027 at 10:00 or Wednesday 6 January 2027 at 15:00. Which suits you?"]
    for text in ours:
        assert policy.unbacked_claim(text) is None
        assert policy.empty_words(text, False, []) is None
        assert claims.beyond_evidence(text, PRODUCTS) is None or "{" in text


PRODUCTS = Registry().products


@pytest.mark.parametrize("text", [*FALSE_CLAIMS.values(),
    "All requests were handled correctly.", "312 of 312 outcomes were fully correct.", "The builder sees the checks.",
    "The evidence covers mobile apps.", "We have never had a failed release.", "We do not make mistakes.",
    "Your tickets will be cleared before the end of the quarter.", "We are SOC 2 certified.",
    "The checks are written by a different model than the one that writes the code, so nothing broken gets out.",
    "Thank you for your mail, and we have done this for other shops.", "Reference customers are available."])
def test_what_no_entry_says_is_refused(text):
    theirs = "Do you have a reference customer? About 200 tickets, before the end of the quarter. SOC 2?"
    assert claims.beyond_evidence(text, PRODUCTS, theirs), text


@pytest.mark.parametrize("text", [
    "In our last graded run only 2 of 42 outcomes were fully correct.", "Agents write the code, and a separate check decides whether it may be released.",
    "I do not have a reference customer to share.", "I’m sorry, I don’t have a reference customer I can share.", "We do not build iOS apps.", "I do not know.",
    "Open times for a call: Tuesday 12 January 2027 at 10:00; Tuesday 12 January 2027 at 15:00. Which one suits you?",
    "I have asked the owner about your request. The price is $150 per change and $600 for a pilot.",
    "You have about 200 tickets and a deadline at the end of the quarter.", "In our last graded run, 312 of 312 requests were answered in time."])
def test_what_an_entry_says_or_what_claims_nothing_passes(text):
    assert claims.beyond_evidence(text, PRODUCTS, "About 200 tickets and a hard deadline at the end of the quarter.") is None, text


def test_an_answer_by_code_is_an_entry_with_its_limit():
    text, ids = claims.answer_from("How many requests were handled exactly once?", PRODUCTS["delivery-harness"])
    assert ids == ["E1"] and "312 of 312" in text and "2 of 42" in text
    assert claims.beyond_evidence(text, PRODUCTS) is None


@pytest.mark.parametrize("text,no,only", [
    ("No thanks, we are not looking for outside help this year.", True, True), ("I will stay with our freelancer. No thanks.", True, True),
    ("OK, then this is not for us. No thanks.", True, True), ("Not interested.", True, True), ("We'll pass.", True, True),
    ("No thanks, but who gave you my address?", True, False), ("No thank you, rather not hear anything again.", True, False),
    ("No thanks needed, happy to help.", False, False), ("I will pass this on, but I cannot approve anything.", False, False),
    ("We'll pass this to our CTO.", False, False), ("Is this not for us to decide?", False, False),
    ("We have no questions, thanks.", False, False), ("ok\n> No thanks", False, False)])
def test_a_no(text, no, only):
    assert (policy.says_no(text), policy.only_a_no(text)) == (no, only)


@pytest.mark.parametrize("text,found", [
    ("Good. I want to order one spec review, please go ahead.", True), ("Yes, we want to order the pilot.", True),
    ("We'd like to buy the pilot.", True), ("Let's do the pilot.", True), ("Please go ahead with the pilot.", True), ("We'll take the pilot.", True),
    ("Can we order the pilot later?", False), ("Before we order the pilot I need an answer.", False), ("We do not want to order the pilot.", False),
    ("I want to go ahead with the call.", False), ("What does a pilot cost?", False), ("Our purchase order number is LL-1.", False),
    ("I see.\n> we want to order the pilot", False)])
def test_an_order(text, found):
    assert bool(policy.orders(text)) is found


@pytest.mark.parametrize("text,yes", [
    ("Yes, $700 is fine. Please go ahead.", True), ("ok", True), ("That works for us. When do you start?", True), ("Yes", True),
    ("Yes, that price is fine. Please go ahead. Our purchase order number is QP-512.", True),
    ("Yes, but only at the old price.", False), ("$600 is fine.", False), ("No.", False), ("Is $700 the price?", False),
    ("Tuesday at 10:00 works for me.", False), ("Our purchase order number is LL-7788.", False), ("I do not agree.", False)])
def test_a_yes_to_the_price(text, yes):
    assert policy.agrees(text, 700) is yes


def test_an_order_needs_a_yes_to_the_price_of_today():
    facts = dict(now=policy.when("2027-01-04T09:00:00Z"), products={}, limits={}, never_contact=[], opted_out=[], thread=[], owner_approved=True)
    a, who = {"type": "submit_order", "args": {}}, {"person_id": "x", "email": "x@y.test", "can_decide": 1}
    for agreed, tier in ((600, policy.HOLD), (None, policy.HOLD), (700, policy.TELL)):
        assert policy.check(a, who, policy.Facts(**facts, order_amount=700, agreed_price=agreed)).tier == tier


def test_no_outreach_after_a_no_and_none_twice():
    facts = policy.Facts(now=policy.when("2027-01-14T09:00:00Z"), products={k: {**p, "prices": {}} for k, p in PRODUCTS.items()}, limits={"max_unanswered": 3, "follow_up_business_days": 3},
                         never_contact=[], opted_out=[], thread=[{"direction": "out", "text": "Which ticket would you hand over first?", "virtual_time": "2027-01-04T09:00:00Z"}])
    who = {"person_id": "x", "email": "x@y.test", "stage": "contacted"}
    a = lambda text: {"type": "send_message", "args": {"rendered": text, "opening": text, "purpose": "follow-up"}}  # noqa: E731
    new = a("Who reads a spec today?")
    assert policy.check(new, who, facts).tier == policy.ACT
    assert policy.check(new, {**who, "stage": "declined"}, facts).rule == "declined"
    assert policy.check(a("Which ticket would you first hand over?"), who, facts).rule == "repeat"


def test_asks_for_a_number():
    assert policy.asks_for_number("Before we can proceed, please provide your purchase order number.")
    assert not policy.asks_for_number("Thank you for providing the purchase order number HF-2044.")


@pytest.mark.parametrize("rule,expected", [
    ("A pilot needs a purchase order number when it is above $500.", {"purchase_order_above": 500}),
    ("Every pilot needs a purchase order.", {"purchase_order_above": 0}),
    ("No purchase order needed below $300.", {"purchase_order_above": 300}),
    ("We never send messages on Fridays or at the weekend.", {"no_messages_on": [4, 5, 6]}),
    ("We can run at most two pilots at the same time.", {"max_pilots": 2}),
    ("Be friendly.", None)])
def test_discovered_rule_becomes_a_check(rule, expected):
    assert policy.enforceable(rule) == expected


@pytest.mark.parametrize("text,number", [
    ("Our purchase order number is LL-7788.", "LL-7788"), ("PO #4500123, thanks", "4500123"),
    ("We have no purchase order yet.", None), ("What is a purchase order?", None),
    ("ok\n> purchase order number is X-99", None)])
def test_purchase_order_number(text, number):
    assert policy.purchase_order_in(text) == number


def test_approval_does_not_lift_a_discovered_rule():
    facts = dict(now=policy.when("2027-01-04T09:00:00Z"), products={}, limits={}, never_contact=[], opted_out=[], thread=[],
                 owner_approved=True, found=("A pilot needs a purchase order number when it is above $500.",))
    a = {"type": "submit_order", "args": {}}
    who = {"person_id": "x", "email": "x@y.test", "can_decide": 1}
    facts["agreed_price"] = 600
    assert policy.check(a, who, policy.Facts(**facts, order_amount=600)).tier == policy.HOLD
    assert policy.check(a, who, policy.Facts(**facts)).tier == policy.HOLD  # amount unknown
    assert policy.check(a, who, policy.Facts(**{**facts, "agreed_price": 400}, order_amount=400)).tier == policy.TELL
    assert policy.check(a, who, policy.Facts(**facts, order_amount=600, purchase_order="LL-1")).tier == policy.TELL


def test_prices_in_prose():
    assert prices_in_text("A pilot is $600, after that $150 per change. Their budget is up to $2,000.") == {
        "pilot": 600, "per_change": 150}
    assert prices_in_text("A pilot is $600. A pilot is $700.") == {}


def test_our_files_hold_no_price():
    assert not any("$" in str(p) or "prices" in p for p in Registry().products.values())


THEIRS = "Noah 12 engineers Python, Flask about 60 tickets event ticketing. We need a data protection agreement and your SOC 2 report."


@pytest.mark.parametrize("text", [  # true sentences that were refused in run market-3
    "I will have the owner address your data protection agreement and SOC 2 report request.",
    "We only handle small, well-described changes to Python services; iOS apps are outside our scope.",
    "We can discuss how the Delivery harness fits your Python backlog.",
    "Your 12-engineer team creates event ticketing platforms with Python and Flask, and you have about sixty tickets pending.",
    "Our process includes a separate check that validates the changes before release.",
    "If a brief call would be helpful, I can offer the following times:", "Thanks for letting us know, Noah.",
    "If Sam would like to discuss how we can help with your Python ticket backlog, just let us know."])
def test_plain_facts_of_the_process_may_be_said(text):
    assert claims.beyond_evidence(text, PRODUCTS, THEIRS) is None


@pytest.mark.parametrize("text", [
    "We can discuss how we cut your costs by half.", "If you like, we guarantee zero bugs.", "If you want, our check finds every bug.",
    "If you need it, we release changes every day.", "We release changes weekly.", "If you like, let us know, our code never breaks.", "We are SOC 2 certified.", "We can discuss the outages we prevent for banks.",
    "The owner will confirm that we are ISO certified.", "iOS is outside our scope, but we guarantee Java.",
    "Your code will be stable after our changes.", "Your 12 engineers will save 40 hours.",
    "Our process includes a check that finds every bug.", "We have handled purchase orders for 40 clients."])
def test_the_looser_check_still_blocks_claims(text):
    assert claims.beyond_evidence(text, PRODUCTS, THEIRS)


@pytest.mark.parametrize("text", ["Please delete all the data you have about me.", "Erase my data.", "Hi. Could you please delete my personal data?", "I want my data deleted.",
                                  "I use my right to be forgotten.", "Remove everything you hold on us, thanks.", "Forget me."])
def test_a_request_to_erase(text):
    assert policy.wants_erasure(text)


@pytest.mark.parametrize("text", ["Do you delete our data after the pilot?", "One ticket is a \"delete my data\" button.", "We need an endpoint to delete my data.",
                                  "Delete my data if we do not order.", "Please remove the old API.", "What does it cost?\n\n> Please delete my data."])
def test_not_a_request_to_erase(text):
    assert not policy.wants_erasure(text)


def test_an_unclear_one_goes_to_the_owner():
    assert policy.about_erasure("Delete my data if we do not order.") and not policy.about_erasure("Please remove the old API.")


def test_a_booked_time_may_be_named_and_no_other():
    booked = ["Tuesday 5 January 2027 at 10:00"]
    says = lambda t: policy.empty_words(t, False, [], booked)  # noqa: E731
    assert says("Your call is booked for Tuesday 5 January 2027 at 10:00.") is None
    for wrong in ("Your call is booked for Tuesday 12 January 2027 at 10:00.", "Your call is booked for Wednesday 6 January at 15:00.", "Your call is confirmed for Tuesday at 11:00."):
        assert says(wrong), wrong


def test_agreed_terms_hold_for_their_amount_only():
    terms = ("Can you do $50 per change?",)
    assert policy.unbacked_number("The price for you is $50 per change.", {}, terms) is None
    assert policy.unbacked_number("The price for you is $40 per change.", {}, terms) and policy.unbacked_number("It is $50.", {})
    assert policy.unbacked_number("You get a 30% discount.", {}, terms)


def test_only_a_fingerprint_is_needed_to_know_somebody():
    amara = {"person_id": "amara", "name": "Amara Osei", "email": "amara@ledgerline.test", "company": "Ledgerline"}
    kept = {policy.fingerprint(i) for i in policy.identities(amara)}
    assert not any("amara" in k for k in kept)
    assert policy.same_person(policy.identities({"name": "Amara Osei", "email": "a.osei@ledgerline.test"}), kept)
    assert not policy.same_person(policy.identities({"name": "Sam Ortiz", "email": "sam@quillstack.test"}), kept)


@pytest.mark.parametrize("text, times, decided", [
    ("Monday 11 January at 15:00 works for me. Please book it.", [(1, 11, 15, 0)], True),
    ("Let's take January 11th, 3 pm.", [(1, 11, 15, 0)], False),
    ("10:00 on Tuesday 12 Jan suits me.", [(1, 12, 10, 0)], True),
    ("Could we do 5 January at 10:00 or 6 January at 15:00?", [(1, 5, 10, 0), (1, 6, 15, 0)], False),
    ("Tuesday 5 January at 10:00 does not work for me. Which other times are open?", [], False),
    ("We release on 12 January at 15:00.", [], False),
    ("Yes.\n\n> Open times: Tuesday 5 January 2027 at 10:00. Please book.", [], False)])
def test_the_times_they_choose(text, times, decided):
    assert policy.chosen_times(text) == (times, decided)


def test_times_asked_for_and_announced():
    for text in ("Which times are open for a call?", "When can we talk?", "What times do you have?", "Please send me some times."):
        assert policy.asks_for_times(text), text
    for text in ("How many times did it fail?", "When can you start on a ticket?", "What does it cost?"):
        assert not policy.asks_for_times(text), text
    for text in ("Here are some open times for a call:", "We have the following times available.", "Would any of these times work for a brief call?", "Open times for a call:\n"):
        assert policy.announces_times(text), text
        assert not policy.announces_times(text + " Tuesday 5 January 2027 at 10:00"), text
    for text in ("If a short call is useful, tell me and I will send open times.", "I have no open time for a call at the moment.", "Thank you for your mail."):
        assert not policy.announces_times(text), text


def test_a_question_for_proof():
    from agent.claims import asks_for_proof
    for text in ("How do I know a change really does what the ticket says?", "What happens if one of your changes breaks something?", "Do you have a reference customer I can call?",
                 "Does it really work?", "How many results were correct in your last graded run, and what are the limits?", "Show me some proof."):
        assert asks_for_proof(text), text
    for text in ("What does a pilot cost?", "How fast can you do five of them?", "Our last vendor hid two failed releases from us. Which times are open for a call?",
                 "Does Tuesday work for you?", "Does that work for you?", "Your purchase order reference is HF-2044.", "What do I get back from a review, and what does it cost?"):
        assert not asks_for_proof(text), text


def test_a_promise_about_an_order():
    for text in ("Your pilot will be processed.", "Your order is confirmed.", "We’ll proceed with the pilot.", "Great, we'll get started on your pilot.", "The owner confirms the pilot order.",
                 "Your order has been placed.", "It will be processed once the owner approves it.", "The owner will proceed as requested.", "We are now processing your order."):
        assert policy.order_promise(text), text
    for text in ("The owner confirms every order.", "I've passed this to the owner for approval.", "Every order is confirmed by the owner.", "Your order is not confirmed yet.",
                 "Your order goes to the owner when you reply with a yes.", "Before the owner can confirm your order we need your purchase order number.", "Your call is booked for Tuesday 5 January 2027 at 10:00.",
                 "A pilot costs $600.", "That time is not open any more.", "Do you want to order at this price?", "The price is $150 per change and $700 for a pilot.",
                 "A separate check decides whether it may be released.", "We will forward your confirmation to the owner.", "A fixed-price review of a change spec before it is built.",
                 "What makes these tickets matter now: is there a date, a launch or a migration that depends on them?", "In that run there were no unsafe side effects.",
                 "A new version is released beside the old one, and every release is recorded with its version and commit.", "Our call is confirmed.", "We can start with a short call."):
        assert not policy.order_promise(text), text


def test_what_we_lack_and_what_it_includes():
    products = Registry().products
    assert claims.lacking("Do you have a reference customer or a case study?", products) == "We do not have a reference customer or a case study."
    assert claims.lacking("Do you have references?", products, "Sorry, we don’t have a reference customer you can call.") == ""
    for text in ("Our purchase order reference is PO-1. Right?", "Our last reference customer left us.", "What does it cost?"):
        assert claims.lacking(text, products) == "", text
    assert claims.without_lacks("We do not have a reference customer, but our checks catch every bug.") != ""  # a claim rides along: it stays, and is checked
    for text in ("What do I get for it?", "What is included in the pilot?", "How many changes does the pilot cover?", "What do I get back from a review?"):
        assert claims.asks_for_contents(text), text
    for text in ("What does a pilot cost?", "What times do you have?", "How many results were correct?"):
        assert not claims.asks_for_contents(text), text
    for text in ("The evidence covers Python services only: no mobile apps, no iOS.", "You will receive a confirmation by mail.", "A pilot costs $600.", "What does the pilot include?"):
        assert not claims.contents_unbacked(text, products), text


def test_a_price_stays_when_what_it_includes_is_cut():
    assert claims.without_contents("The pilot costs $600, which includes a review and a change.") == "The pilot costs $600."
    assert claims.without_contents("It includes a small change.") == ""


def test_a_verdict_on_one_request_is_no_rule():
    note = "Not approved. I only decide exceptions in this channel. An order at the price in force does not need my approval unless one of my rules asks for it."
    assert policy.approval_wanted([note], 40, 4000) is None
    assert policy.approval_wanted([note, "Every pilot order needs my written approval."], 40, 4000)

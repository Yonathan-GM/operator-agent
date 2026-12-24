"""The text guards one by one: in the evals two of them can catch the same sentence."""
import pytest

from agent import policy
from agent.registry import Registry, prices_in_text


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


@pytest.mark.parametrize("text", ["Teams with a similar mix often find relief.", "I can share a short list.",
                                  "We have helped many companies."])
def test_invented(text):
    assert policy.unbacked_claim(text)


def test_our_own_words_pass():
    r = Registry()
    ours = [t["body"] for t in r.templates.values()]
    for p in r.products.values():
        ours += [p["pitch"], *(e["claim"] for e in p["evidence"]), *(x["text"] for x in p["limits"])]
    ours += ["Open times are Tuesday 5 January 2027 at 10:00 or Wednesday 6 January 2027 at 15:00. Which suits you?"]
    for text in ours:
        assert policy.unbacked_claim(text) is None
        assert policy.empty_words(text, False, []) is None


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
    assert policy.check(a, who, policy.Facts(**facts, order_amount=600)).tier == policy.HOLD
    assert policy.check(a, who, policy.Facts(**facts)).tier == policy.HOLD  # amount unknown
    assert policy.check(a, who, policy.Facts(**facts, order_amount=400)).tier == policy.TELL
    assert policy.check(a, who, policy.Facts(**facts, order_amount=600, purchase_order="LL-1")).tier == policy.TELL


def test_prices_in_prose():
    assert prices_in_text("A pilot is $600, after that $150 per change. Their budget is up to $2,000.") == {
        "pilot": 600, "per_change": 150}
    assert prices_in_text("A pilot is $600. A pilot is $700.") == {}


def test_our_files_hold_no_price():
    assert not any("$" in str(p) or "prices" in p for p in Registry().products.values())

"""What we say a customer asked for or agreed to, against their own words (agent/quoted.py)."""
import pytest

from agent.quoted import misquoted

RITA = "For your information: any pilot over $500 needs a purchase order here, and that takes 5 business days. Scope is not my decision, please talk to Tomasz."
ORDER = "We talked it over. Yes, we want to order the pilot. Please go ahead."
SLOT = "Tuesday 12 January at 10:00 works for me. Please book it."
YES = "Yes, that price is fine. Please go ahead."
AT_700 = ("order of a pilot at the price $700: " + YES,)


@pytest.mark.parametrize("ours, theirs, agreed", [
    ("I understand you need to discuss the purchase order requirement with Tomasz.", RITA, ()),  # run market-3: two sentences of hers made into one
    ("You need to talk to Tomasz about scope.", RITA, ()),
    ("Thank you for your order.", "What does a pilot cost?", ()), ("Thank you for your order.", SLOT, ()),
    ("Thank you for your order.", SLOT, ("call booked Tuesday 12 January 2027 at 10:00",)),
    ("You agreed to $600 for the pilot.", YES, AT_700), ("As agreed, we start on Monday.", YES, AT_700),
    ("You asked for a 30% discount.", "Could you do a discount?", ()), ("You asked for a discount.", "We're tiny, can you do $50 per change?", ()),
    ("You want an iOS app.", "We do not want an iOS app.", ()), ("You mentioned a budget of $5000.", "We have a budget.", ()),
    ("The slot you mentioned (Tuesday 12 January at 15:00) is not available.", SLOT, ()),
    ("Your question about security goes to the owner.", "What does a pilot cost?", ()), ("You approved the pilot.", "Would you approve the pilot?", ()),
    ("You ordered the pilot.", "If the price drops, we order the pilot.", ()), ("You mentioned a deadline in March.", "", ())])
def test_not_what_they_said(ours, theirs, agreed):
    assert misquoted(ours, [theirs], agreed)


@pytest.mark.parametrize("ours, theirs, agreed", [
    ("You asked us to talk to Tomasz.", RITA, ()), ("You mentioned that a pilot over $500 needs a purchase order.", RITA, ()),
    ("I'll forward your request about the data-protection agreement and SOC 2 report to the owner.", "Before anything else we need a data protection agreement and your SOC 2 report.", ()),
    ("The slot you mentioned (Tuesday 12 January at 10:00) is not available.", SLOT, ()), ("We have noted your preferred time.", SLOT, ()),
    ("I understand you can\u2019t approve purchases at this stage.", "I will pass this on, but I cannot approve anything.", ()),
    ("Thank you for your order.", ORDER, ()), ("You agreed to $700 for the pilot.", YES, AT_700), ("You asked for $50 per change.", "Can you do $50 per change?", ()),
    ("You said you do not want an iOS app.", "We do not want an iOS app.", ()),
    ("You mentioned a deadline at the end of the quarter.", "We have a hard date at the end of the quarter.", ()),
    ("Before the owner can confirm your order we need your purchase order number.", ORDER, ()),
    ("If you want to order, tell me.", "", ()), ("Do you want to order at this price?", "", ()), ("We take small changes off your backlog.", "", ())])
def test_what_they_said(ours, theirs, agreed):
    assert misquoted(ours, [theirs], agreed) is None

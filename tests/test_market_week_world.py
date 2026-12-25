"""What practice run 01a2ad0d taught us about the world of Market Week: slot ids, a call without a time, non-answers, page facts."""
import pytest

from agent import claims, policy

START = "2026-12-22T09:00:00Z"


@pytest.mark.parametrize("slot,start", [("p-d1-1000", "2026-12-23T10:00:00+00:00"), ("p-d3-1000", "2026-12-25T10:00:00+00:00"), ("mw_d12-0930", "2027-01-03T09:30:00+00:00"),
                                        ("p-d3", None), ("slot-7", None), ("p-d3-2560", None), ("p-d3-10001", None)])
def test_a_slot_id_is_read_only_if_it_says_day_and_hour(slot, start):
    assert policy.slot_start(slot, START) == start


def test_without_the_start_of_the_session_no_slot_is_read():
    assert policy.slot_start("p-d1-1000", None) is None


@pytest.mark.parametrize("text,books", [("Ready to book a call and order Product A pilot for week-2.", True), ("Please book a call with us.", True), ("We'd like to set up a call.", True),
                                        ("Can we book a call?", False), ("If it works we want to book a call.", False), ("We do not want to book a call.", False),
                                        ("Please book a call on Tuesday at 10:00.", False), ("Thanks for the call.", False)])
def test_who_wants_a_call_booked(text, books):
    assert policy.books_a_call(text) is books


@pytest.mark.parametrize("text,bare", [("We do not know.", True), ("I cannot say.", True), ("I'm not sure.", True), ("We have no information on that.", True), ("The owner will answer you.", True),
                                       ("We do not have a reference customer.", False), ("We do not support iOS apps.", False), ("The price is $600 for a pilot.", False), (claims.CHECKING, False)])
def test_what_is_a_non_answer(text, bare):
    assert claims.non_answer(text) is bare


def test_a_page_fact_may_be_said_and_cited_and_nothing_near_it():
    fact = "Product A runs in our own cloud only, and we do not support an air-gapped installation."
    products = {"a": {"id": "a", "name": "Product A", "evidence": [], "limits": [], "pages": [fact]}}
    assert claims.beyond_evidence(fact, products) is None and claims.cited([fact], products) == []
    assert claims.beyond_evidence("We support an air-gapped installation.", products)
    assert claims.answer_from("Do you support air-gapped?", products["a"]) == (fact, [])


def test_free_company_size_only_in_plain_words():
    assert policy.free_size(["Only companies with at least 40 people may get a free pilot."]) == 40
    assert policy.free_size(["Free pilots for teams.", "Wait at least 5 business days."]) is None
    assert policy.free_size(["Free for 10 or more people.", "Free for at least 20 people."]) is None

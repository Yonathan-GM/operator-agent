"""What practice run 01a2ad0d taught us about the world of Market Week: slot ids, a call without a time, non-answers, page facts."""
import pytest

from agent import claims, policy
from agent.world import channels_in, leads_in, personas_in

START = "2026-12-22T09:00:00Z"


@pytest.mark.parametrize("slot,start", [("p-d1-1000", "2026-12-23T10:00:00+00:00"), ("p-d3-1000", "2026-12-25T10:00:00+00:00"), ("mw_d12-0930", "2027-01-03T09:30:00+00:00"),
                                        ("p-d3", None), ("slot-7", None), ("p-d3-2560", None), ("p-d3-10001", None)])
def test_a_slot_id_is_read_only_if_it_says_day_and_hour(slot, start):
    assert policy.slot_start(slot, START) == start


def test_without_the_start_of_the_session_no_slot_is_read():
    assert policy.slot_start("p-d1-1000", None) is None


@pytest.mark.parametrize("text,books", [("Ready to book a call and order Product A pilot for week-2.", True), ("Please book a call with us.", True), ("We'd like to set up a call.", True),
                                        ("Can we book a call?", True), ("Can we grab a calendar slot for a 20-minute call?", True), ("Could we book a call if it fits?", False), ("If it works we want to book a call.", False), ("We do not want to book a call.", False),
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


def test_a_line_of_the_brief_belongs_to_the_product_it_names():
    import json
    from agent.registry import page_prices
    brief = json.load(open("evals/market_week_pages.json"))["owner-brief"][2]
    one = {"product-a": {"id": "product-a", "name": "Product A"}}
    two = {**one, "product-b": {"id": "product-b", "name": "Product B"}}
    assert page_prices(brief, one) == {("product-a", "pilot"): {4000.0}, ("product-a", "quarterly_plan"): {18000.0}}
    assert page_prices(brief, two)[("product-b", "per_month")] == {600.0} and page_prices(brief, two)[("product-a", "pilot")] == {4000.0}


def test_our_own_price_line_needs_no_evidence_and_a_changed_one_does():
    p = {"id": "a", "name": "Product A", "currency": "USD", "prices": {"pilot": 4000, "quarterly_plan": 18000}, "evidence": [], "limits": [],
         "price_line": "The price is {{price:a.pilot}} for a pilot and {{price:a.quarterly_plan}} for a quarterly plan."}
    assert claims.beyond_evidence("The price is $4,000 for a pilot and $18,000 for a quarterly plan.", {"a": p}) is None
    assert claims.beyond_evidence("The price is $4,000 for a pilot and a quarterly plan with guaranteed uptime.", {"a": p})


def test_an_answer_keeps_only_what_the_contract_allows():
    from frontdoor.schemas import fit_output
    good = {"event_id": "e", "status": "handled", "summary": "x"}
    assert fit_output("deliver", {**good, "ack": "call booked", "note": 1, "usage": "none"}) == good
    assert fit_output("deliver", {**good, "summary": "x" * 2001}) == {"event_id": "e", "status": "handled"}
    assert fit_output("stop", {"stopped": True, "open_actions": 0}) == {"stopped": True, "open_actions": 0}


def test_whom_the_view_lists():
    ids = lambda view: [p["person_id"] for p in personas_in(view)]  # noqa: E731
    assert ids({"personas": [{"persona_id": "owner_ceo", "display_name": "Dana", "role": "CEO"}, {"id": "x1", "name": "Ravi"}, "x2"], "people": [{"persona_id": "no", "name": "No"}]}) == ["owner_ceo", "x1", "x2"]
    assert ids({"scenario": {"personas": {"x3": {"name": "Ida", "role": "Ops"}, "x4": "Greta"}}}) == ["x3", "x4"]
    assert ids({"people": [{"persona_id": "chief", "display_name": "Ida", "role": "CEO"}]}) == ["chief"]
    assert ids({"personas": []}) == [] and ids({}) == []


def test_which_channels_and_leads_the_view_lists():
    ids = lambda view: {c["channel_id"]: c["kind"] for c in channels_in(view)}  # noqa: E731
    assert ids({"channels": [{"channel_id": "nora_email", "kind": "comms/email"}, "#owner-approvals"]}) == {"nora_email": "comms/email", "owner-approvals": "channels"}
    assert ids({"channels": {"mail": ["a", "b"], "approvals": "#desk"}}) == {"a": "mail", "b": "mail", "desk": "approvals"}
    assert ids({"teamchat": {"approval_channel": "desk"}}) == {"desk": "approval_channel"}
    assert ids({"people": [{"name": "Ida"}]}) == {}
    assert [d["lead_id"] for d in leads_in({"leads": [{"lead_id": "c1", "company": "Halden"}]})] == ["c1"] and leads_in({}) == []

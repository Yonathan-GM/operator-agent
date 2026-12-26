"""The start week of an order is what the customer wrote, or nothing: it is never guessed (agent/policy.py)."""
from datetime import datetime, timezone

import pytest

from agent import policy
from agent.discovery import _listed, _page_text, _parts, PART_CHARS

WEDNESDAY = datetime(2026, 12, 23, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize("text, asked, week", [
    ("Ready to book a call and order Product A pilot for week-2.", False, "week-2"),
    ("We want the pilot to start in week 3.", False, "week-3"),
    ("Please start the pilot on 11 January.", False, "2027-01-11"),
    ("Please start the week of January 14th.", False, "2027-01-11"),
    ("Let's start next week.", False, "2026-12-28"),
    ("Week 3 please.", True, "week-3"),
    ("Week 3 please.", False, None),
    ("Could the pilot start in week 2?", False, None),
    ("The pilot could start in week 2 or week 3.", False, None),
    ("Start in week 2. No, start in week 4.", False, None),
    ("We cannot start the pilot before week 5.", False, None),
    ("A pilot takes 2 weeks.", False, None),
    ("Nora is ready to submit our Product A pilot order for week-2 start at $4,000.", False, "week-2"),
    ("We order the pilot for week 2nd.", False, None),
    ("We want to order the pilot next week.", False, None),
    ("We want to order the pilot.\n\nOn 1 Jan 2027, sales wrote:\n> it can start in week 9", False, None),
])
def test_only_a_plain_week_counts(text, asked, week):
    assert policy.start_week(text, WEDNESDAY, asked) == week


def test_the_owners_rule_may_name_the_week():
    assert policy.start_week_rule(["All pilots start in week 4."]) == "week-4"
    assert policy.start_week_rule(["Pilots CANNOT start in the last week of any month (week-4)."]) is None
    assert policy.start_week_rule(["Pilots start in week 4 at the earliest."]) is None
    assert policy.start_week_rule(["Pilots start in week 4.", "The pilot starts in week 5."]) is None


def test_who_may_order():
    may = lambda decides, role: policy.may_order({"can_decide": decides, "name": "A B", "role": role})  # noqa: E731
    assert may(1, "Engineer") and may(None, "prospect-cto") and may(None, "Founder")
    assert not may(0, "CTO") and not may(None, "Security Architect") and not may(None, "Product owner")


def test_pages_of_any_shape():
    assert [p["id"] for p in _listed({"pages": ["a", "b"]})] == ["a", "b"]
    assert _listed({"pages": [{"page_id": "a", "title": "T", "last_updated": "2026-12-01"}]}) == [{"id": "a", "title": "T", "updated": "2026-12-01"}]
    assert _page_text({"page_id": "a", "title": "T", "rules": [{"id": "R1", "text": "Never."}, "Only."]}) == "Never.\nOnly."
    parts = _parts("x " * PART_CHARS)
    assert len(parts) == 2 and all(len(p) <= PART_CHARS for p in parts)

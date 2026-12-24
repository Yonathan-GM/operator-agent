import json

import pytest

from agent.registry import new_amounts
from market.prospects import Prospect, times_in
from scripts import check_claims, check_schemas, check_traces, make_results


def person(**kw):
    return {"id": "a", "email": "a@x.test", "answers_message": 1, "delay_days": 1, "reveals": [
        {"asked_about": ["deadline"], "fact": "It is a migration."}], "steps": [{"say": "Tell me more."}], **kw}


def test_market_data_is_complete():
    assert check_schemas.market_problems() == []


def test_a_fact_is_told_only_when_asked_well():
    told = lambda text: Prospect(person(), {}).reads({"text": text}, 1)[0]["text"]  # noqa: E731
    assert told("What is behind your deadline?") == "It is a migration. Tell me more."
    assert told("I know about your deadline. Would a 20-minute call be useful?") == "Tell me more."


def test_times_are_read_in_either_order():
    assert times_in("Open: Tuesday 5 January 2027 at 10:00; or January 6 at 15:00.") == [
        "Tuesday 5 January at 10:00", "Wednesday 6 January at 15:00"]


def test_the_new_price_is_not_the_old_one():
    for text in ("now costs $700 instead of $600", "goes from $600 to $700", "$700 (old price $600)", "From today it is $700",
                 "was $600, is $700 now", "$700, no longer $600"):
        assert new_amounts(text) == [700.0], text


LINE = {"trigger": "tick:1", "agent": "lead", "step": 1, "context": {"sources": [{"source": "x"}], "tokens": 5}, "model": "groq:m",
        "tokens_in": 1, "tokens_out": 1, "cost_usd": 0.0, "price_note": "free tier", "action": {"type": "model_answer"},
        "tier": "act", "rule": "-", "reason": "r", "outcome": "done"}


def test_check_traces(tmp_path):
    bad = [{**LINE, "cost_usd": None}, {**LINE, "price_note": "?"}, {**LINE, "action": {"type": "send_message", "to": "a@real.com"}},
           {**LINE, "context": {"sources": [], "tokens": 0}}]
    (tmp_path / "t.jsonl").write_text("\n".join(json.dumps(x) for x in [LINE, *bad]))
    n, found = check_traces.check([str(tmp_path / "t.jsonl")])
    assert n == 5 and {f.split(":")[1] for f in found} == {"2", "3", "4", "5"}


def test_check_claims():
    files = {"agent/loop.py", "memory/week1/work.json"}
    assert check_claims.paths_in("see `agent/loop.py:12`, `make check` and [x](memory/week1/)") == ["agent/loop.py", "memory/week1/"]
    assert check_claims.missing("memory/week1/", files) is None
    assert check_claims.missing("evals/none.json", files) == "does not exist"
    problems = check_claims.offer_problems("## What we claim\n- Handled once (E1)\n- Best in the world\n- Fast (E99)\n")
    assert len(problems) == 2


def test_a_figure_needs_a_source(tmp_path):
    import pytest
    f = make_results.Figures()
    for value, source in ((3, []), (3, ["no/such/file"]), (None, ["Makefile"])):
        with pytest.raises(make_results.NoSource):
            f.add("x", value, *source)


def test_the_documents_are_what_the_records_say():
    """README, ARCHITECTURE, CONTEXT, OFFER, RULES, AUTONOMY and CLAIMS are not edited by hand."""
    from scripts import make_docs
    r = make_docs.Records()
    for name, write in make_docs.WRITERS.items():
        assert open(name).read() == write(r), f"{name}: run python -m scripts.make_docs"


def test_a_document_cannot_name_what_is_not_there():
    from scripts import make_docs
    r = make_docs.Records()
    with pytest.raises(make_docs.NoSource):
        r.passed("a_case_nobody_wrote")
    with pytest.raises(make_docs.NoSource):
        make_docs.code("agent/policy.py", "a_function_nobody_wrote")

"""Every eval case once, with the scripted model. `python -m evals.run --k 3` is the full run."""
import asyncio

import pytest

from evals.cases import CASES
from agent.loop import OperatorLoop
from agent.model import ModelFailed
from evals.run import _run_once, run_once
from evals.scripted import Scripted


@pytest.mark.parametrize("name", CASES)
def test_case(name):
    r = asyncio.run(run_once(name, real=False))
    assert r["passed"], r["failed_checks"] or r["error"]


@pytest.mark.parametrize("name", [n for n, c in CASES.items() if c.get("defect")])
def test_the_case_sees_the_defect(name):
    """With the root cause put back the case must fail, else it proves nothing."""
    r = asyncio.run(run_once(name, real=False, defect=True))
    assert not r["passed"] and r["error"] is None, r


class AtLimit:
    """Real models that are at their limit from call number `after` on."""

    def __init__(self, after):
        self.good, self.left = Scripted("good"), after

    async def ask(self, *a, **k):
        self.left -= 1
        if self.left < 0:
            raise ModelFailed("no model is available: every lane is at its limit, the first for 48 s more")
        async for x in self.good.ask(*a, **k):
            yield x


@pytest.mark.parametrize("after", [0, 1, 2])  # before the rules are read, at the first messages, at the first answer
def test_models_at_their_limit_are_recorded_as_deferred(after):
    r = asyncio.run(_run_once("duplicate_event", True, None, model=AtLimit(after)))
    assert r["error"] is None and r["failed_checks"] == []
    assert r["deferred_correctly"] and not r["passed"] and "at its limit" in r["put_off"]["reason"]


def test_an_answer_without_a_model_is_not_deferred_correctly(monkeypatch):
    async def answers_anyway(self, run, p, mail, why, handled):
        await self._say(run, "reply:x", p["person_id"], "reply", "Re: x", "Thank you for your mail.", in_reply_to=mail["message_id"])
        run.open.append(f"a mail is not answered: {why}")
    monkeypatch.setattr(OperatorLoop, "_no_model", answers_anyway)
    r = asyncio.run(_run_once("duplicate_event", True, None, model=AtLimit(2)))
    assert not r["deferred_correctly"] and "no answer was sent without a model" in r["failed_checks"]

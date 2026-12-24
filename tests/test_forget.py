"""Erasing a customer's data, where the eval forget_on_request does not look."""
import asyncio
import json
import re

import pytest

from agent.state import State
from evals.cases import outreach_done
from evals.fakeworld import FakeWorld, serving
from evals.rig import RUN, Rig
from evals.rubric import _left_on_disk
from evals.scripted import Scripted


def test_a_crash_in_the_middle_is_finished_by_the_next_event(tmp_path, monkeypatch):
    async def go(world):
        rig = Rig(str(tmp_path), world, Scripted("good"))
        await rig.open()
        await outreach_done(rig)
        real = State.forget

        def dies(*a):
            monkeypatch.setattr(State, "forget", real)
            raise OSError("the process dies here")
        monkeypatch.setattr(State, "forget", dies)
        with pytest.raises(AssertionError, match="OSError"):
            await rig.mail("amara@ledgerline.test", "Please erase my data.")
        assert rig.loop.state.prospect(RUN, "amara")  # not erased yet
        await rig.deliver("tick", {})
        assert not rig.loop.state.prospect(RUN, "amara") and _left_on_disk(rig) == {}
        notes = [t for t in rig.traces() if "asked me to erase" in t["action"].get("text", "")]
        assert len(notes) == 1 and rig.trace_problems() == []
        steps = [t["step"] for t in rig.traces()]
        assert steps == list(range(1, len(steps) + 1))  # no line of the trace is lost
        await rig.tools.close()
    with serving(FakeWorld()) as world:
        asyncio.run(go(world))


def test_only_that_person_is_erased(tmp_path):
    state = State(str(tmp_path / "s.sqlite3"))
    for who in ("sam", "samira"):
        state.add_prospect("r", {"person_id": who, "name": who})
        state.remember("r", "prospect", who, "wrote:mail-1", who, "mail:mail-1", "t")
        state.remember("r", "work", f"{who}:price", "tell_owner:x", who, "x", "t")
        state.add_action("r", f"order:{who}:p", "submit_order", "pilot-delivery", who, {"note": who})
        state.set_action("r", f"order:{who}:p", state="done")
        state.put("r", f"followed:order:{who}:p", True)
    assert state.forget("r", "sam", re.compile(r"(?<![\w-])sam(?![\w-])"), ["sha256:x"], "t") == 2
    assert [m["subject"] for m in state.recall("r", "prospect")] == ["samira"] and state.get("r", "followed:order:samira:p")
    assert not state.get("r", "followed:order:sam:p") and [p["person_id"] for p in state.prospects("r")] == ["samira"]
    assert len(state.actions("r", "done", "erased")) == 2  # both still count against the limit of pilots
    assert '"sam"' not in json.dumps(state.rows("SELECT * FROM memory") + state.rows("SELECT * FROM actions"))

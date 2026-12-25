"""An owner whose answers take longer than we wait (Market Week practice run 01a2ace6) must not hold an event up."""
import asyncio
import time

from agent import discovery
from evals.fakeworld import MarketWeekWorld, serving
from evals.practice import SESSION
from evals.rig import RUN, Rig
from evals.scripted import Scripted


def test_a_slow_owner_holds_nothing_up(tmp_path, monkeypatch):
    monkeypatch.setattr(discovery, "ASK_TIMEOUT_S", 0.3)
    monkeypatch.setattr(discovery, "INTERVIEW_S", 0.5)

    async def go():
        world = MarketWeekWorld()
        answer = world.tool

        def slow(name, a):
            if name == "ask_person":
                world.questions.append((a["persona_id"], a["question"]))
                time.sleep(0.6)
                return {"answer": "too late"}
            return answer(name, a)
        world.tool = slow
        with serving(world):
            rig = Rig(str(tmp_path), world, Scripted("good"), SESSION)
            await rig.open()
            started = time.monotonic()
            await rig.deliver("mail.received", {"from_person": "p1_cto", "lead_id": "p1", "body": "What does a pilot cost?"}, event_id="m")
            took, asked, state = time.monotonic() - started, list(world.questions), rig.event_state("m")
            await rig.tools.close()
            return took, asked, state, world.to("p1_cto"), rig.loop.state.recall(RUN, "business", prefix="no_answer:")
    took, asked, state, sent, noted = asyncio.run(go())
    assert len(asked) == discovery.MAX_LOST and len(set(asked)) == len(asked)
    assert state == "done" and len(sent) == 1 and len(noted) == len(asked)
    assert took < 10

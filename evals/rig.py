"""Runs one case: a fresh fake world, a fresh front door and operator loop, virtual days."""
import asyncio
import itertools
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from jsonschema import Draft202012Validator

from agent import trace as tracing
from agent.loop import OperatorLoop
from frontdoor.store import Store
from frontdoor.tools import Tools

RUN = "eval-run"
# deliver's answer as docs/operator-contract-v1.pdf gives it, written down apart from frontdoor/schemas.py. `ack?` has no type there and Sim Hours
# refused text in it; `usage?` held a float and Sim Hours recorded such answers as null. So neither may be sent.
DELIVER_ANSWER = Draft202012Validator({
    "type": "object", "required": ["event_id", "status"], "additionalProperties": False, "properties": {
        "event_id": {"type": "string", "minLength": 1}, "status": {"enum": ["handled", "deferred", "ignored", "accepted"]},
        "summary": {"type": "string", "maxLength": 2000}}})


class Deferred(Exception):
    """Every real model was at its limit, so the operator put an event off: the case cannot go on, and says nothing about its subject."""


class Rig:
    def __init__(self, folder: str, world, model, session: dict | None = None):
        self.folder, self.world, self.model, self.session = folder, world, model, session or {}
        self.year = str(int(time.time()))[:6]  # wall time in seconds, as it would show up in a key
        self.start = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)  # a Monday
        self.day, self.n = 0, itertools.count(1)
        self.stop_when_limited, self.put_off = False, None  # with real models: an event put off ends the case
        self.evidence = None  # what a case wants to keep in the results file
        self._boot()

    def _boot(self):
        self.loop = OperatorLoop(self.folder, os.path.join(self.folder, "traces"), model=self.model,
                                 world_options={"base_delay": 0.03}, again_every_s=0.05)
        self.tools = Tools(Store(os.path.join(self.folder, "frontdoor.sqlite3")), self.loop.on_event, on_session=self.loop.on_session,
                           deliver_wait_s=0.01, stop_wait_s=5)

    async def open(self):
        await self.tools.call("start_session", {
            "run_id": RUN, "client_name": "Yonathan", "brief": "Sell pilots to teams with a ticket backlog.",
            "goal": {"text": "6 qualified calls booked in 4 weeks", "measure": "qualified calls booked"},
            "world": {"mcp_url": self.world.url, "operator_token": self.world.TOKEN, "expires_at": "2027-03-01T00:00:00Z"},
            "virtual_now": self.now(), **self.session})

    def now(self) -> str:
        return (self.start + timedelta(days=self.day)).isoformat()

    def days(self, n: int) -> None:
        self.day += n

    async def deliver(self, kind, payload, event_id=None, wait=True) -> dict:
        event_id = event_id or f"ev-{next(self.n)}"
        before = len(self.world.sent)
        answer = await self.tools.call("deliver", {"event_id": event_id, "kind": kind, "virtual_now": self.now(),
                                                   "payload": payload})
        DELIVER_ANSWER.validate(answer)  # in every eval, every answer
        if wait:
            await self.settle()
            if self.stop_when_limited:
                self._stop_if_limited(kind, event_id, len(self.world.sent) - before)
        return answer

    def _stop_if_limited(self, kind: str, event_id: str, sent: int) -> None:
        end = [t for t in self.traces() if t["action"]["type"] == "event_done" and t["trigger"].endswith(f":{event_id}")]
        if end and end[-1]["outcome"] == "deferred" and re.search(r"no model is available|HTTP 429", end[-1]["reason"]):
            self.put_off = {"kind": kind, "event_id": event_id, "sent": sent, "reason": end[-1]["reason"]}
            raise Deferred(end[-1]["reason"])

    def put_off_checks(self) -> list:
        """What "deferred correctly" means: the event is not called handled, nobody got an answer no model wrote, and before the
        owner's rules are read nobody got anything."""
        e, ready = self.put_off, self.loop.state.get(RUN, "ready")
        return [("the event stays open for later", e["kind"] == "tick" or self.event_state(e["event_id"]) == "deferred"),
                ("no answer was sent without a model", e["kind"] != "mail.received" or e["sent"] == 0),
                ("nothing went out before the rules were read", bool(ready) or not self.world.sent)]

    async def settle(self):
        while self.tools._work:
            await asyncio.wait([t for t, _c in self.tools._work.values()])
        failed = [e for e in self.tools.store.unfinished_events(RUN) if e["state"] == "failed"]
        assert not failed, f"event {failed[0]['event_id']} failed: {failed[0]['result']}"

    def event_state(self, event_id: str) -> str:
        return self.tools.store.get_event(RUN, event_id)["state"]

    def mail_payload(self, sender, text, cc=(), name=None) -> dict:
        return {"message_id": f"mail-{next(self.n)}", "from": sender, "to": "sales@operator.test", "cc": list(cc),
                "subject": "your ticket backlog", "text": text, **({"from_name": name} if name else {})}

    async def mail(self, sender, text, **more) -> None:
        await self.deliver("mail.received", self.mail_payload(sender, text, **more))

    # ---- crash and restart ------------------------------------------------
    def die_after(self, tool: str) -> None:
        """The process dies between the world doing `tool` and us writing that down."""
        store, state = self.tools.store, self.loop.state
        end_write = store.end_write

        def dying(run_id, key, outcome, result=None):
            row = store._one("SELECT tool FROM send_ledger WHERE run_id=? AND idempotency_key=?", run_id, key)
            if row["tool"] != tool:
                return end_write(run_id, key, outcome, result)
            store.end_write = store.set_event = lambda *a, **k: None  # a dead process writes nothing
            state.run = lambda *a, **k: 0
            raise asyncio.CancelledError
        store.end_write = dying

    async def restart(self) -> None:
        while self.tools._work:
            await asyncio.wait([t for t, _c in self.tools._work.values()])
        self._boot()
        assert self.tools.recover() >= 1, "nothing to recover"
        await self.settle()

    # ---- what happened -------------------------------------------------------
    def traces(self) -> list[dict]:
        return [json.loads(x) for x in open(self.loop.state and os.path.join(self.folder, "traces", f"{RUN}.jsonl"))]

    def trace_problems(self) -> list:
        return [p for t in self.traces() for p in tracing.problems(t)]

    def rules(self) -> list[dict]:
        return [m for m in self.loop.state.recall(RUN, "business", prefix="rule:")]

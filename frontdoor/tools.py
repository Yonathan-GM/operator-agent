"""Operator contract v1: describe, start_session, deliver, status, stop.

The operator loop plugs in as on_event: `async def on_event(ctx: EventContext) -> dict | None`,
returning {"status"?, "summary"?}. Events run one at a time, in the order they came. All its
world writes go through ctx.write, which refuses them after a stop.
"""
import asyncio
import contextvars
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .config import settings
from .gate import Stopped, WorldGate
from .once import Once
from .schemas import (CONTRACT, CONTRACT_VERSION, DELIVER_STATUSES, EVENT_KINDS, SUMMARY_MAX,
                      check_input, fit_output)
from .store import Store

log = logging.getLogger("frontdoor")
LATE_S = contextvars.ContextVar("late_s", default=0.0)  # how long this call had been on its way when it reached us (relay)
LEFT_S = contextvars.ContextVar("left_s", default=60.0)  # how long this call has until its deadline
MIN_WAIT_S = 20.0  # what the work gets at least, however late the call came
MAX_ATTEMPTS = 3  # a failed event is tried again when the next event comes, up to this often


@dataclass
class EventContext:
    session: dict  # the sessions row: run_id, brief, goal, mcp_url, operator_token, expires_at
    event: dict    # event_id, kind, virtual_now, payload
    gate: WorldGate = field(repr=False)
    usage: dict = field(default_factory=lambda: {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0})
    early: dict | None = None  # the answer, given before all of the work is done
    answered: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def answer_now(self, result: dict) -> None:
        """What the event is about is done: deliver answers with this. The work that is left goes on, and a crash takes it up again."""
        self.early = result
        self.answered.set()

    def others_waiting(self) -> bool:
        """Whether a later event waits for its turn: work that can wait lets it go first."""
        return any(e["state"] == "queued" and e["event_id"] != self.event["event_id"] for e in self.gate.store.unfinished_events(self.session["run_id"]))

    def add_usage(self, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
        """Call after every model call. cost_usd is a number: 0.0 for a free tier, never None."""
        self.usage["tokens_in"] += tokens_in
        self.usage["tokens_out"] += tokens_out
        self.usage["cost_usd"] += cost_usd

    async def write(self, tool: str, args: dict, idempotency_key: str, call, *,
                    repeat_safe: bool = False):
        return await self.gate.write(self.session["run_id"], tool, args, idempotency_key, call,
                                     repeat_safe=repeat_safe)

    def stopped(self) -> bool:
        return self.gate.store.is_stopped(self.session["run_id"])


EventHandler = Callable[[EventContext], Awaitable[dict | None]]


FIRST_LOOK_S = 60.0   # so that a world that does not answer does not hold up the first event
START_WAIT_S = 52.0  # what start_session waits at most for it: the contract gives the call 60 s, two answers took 45 s in run 01a2b127
START_MARGIN_S = 8.0  # it answers at least this long before its own deadline


class Tools:
    def __init__(self, store: Store, on_event: EventHandler | None = None, *,
                 deliver_wait_s: float | None = None, stop_wait_s: float | None = None,
                 on_session: Callable[[EventContext], Awaitable[None]] | None = None, start_wait_s: float = START_WAIT_S):
        self.start_wait_s = start_wait_s
        self.store, self.on_event, self.on_session = store, on_event, on_session
        self._opening: set[asyncio.Task] = set()
        self.deliver_wait_s = settings.deliver_wait_s if deliver_wait_s is None else deliver_wait_s
        self.stop_wait_s = settings.stop_wait_s if stop_wait_s is None else stop_wait_s
        self.gate = WorldGate(store)
        self.once = Once(store)  # first answer per message id (HTTP and relay)
        self.restarting = False
        self._one_at_a_time = asyncio.Lock()
        self._work: dict[tuple[str, str], tuple[asyncio.Task, EventContext]] = {}

    async def call(self, name: str, args: dict) -> dict:
        """The one entry for both transports. ValueError = bad input."""
        if name != "start_session":  # that one takes whatever it is sent
            check_input(name, args)
        return fit_output(name, await getattr(self, name)(args))

    # ---- the five tools ------------------------------------------------
    async def describe(self, _args: dict) -> dict:
        out = {"contract": CONTRACT, "contract_version": CONTRACT_VERSION,
               "name": settings.name, "version": settings.version}
        if settings.repo_url:
            out["repo_url"] = settings.repo_url
        return out

    async def start_session(self, args: dict) -> dict:
        """Records the session and accepts it. Nothing in it is refused, whatever the first look at the world (on_session) finds. The answer waits for
        that look, START_WAIT_S at most: with our answer the briefing is over (run 01a2af7f), and a rule asked for later counts as found late."""
        world = args.get("world") if isinstance(args.get("world"), dict) else {}
        missing = [k for k in ("mcp_url", "operator_token", "expires_at") if not world.get(k)]
        others = [k for k in world if k.endswith("_token") and k != "operator_token" and world[k]]
        if "operator_token" in missing and len(others) == 1:  # the world's one token under another name
            args = {**args, "world": {**{k: v for k, v in world.items() if k != others[0]}, "operator_token": world[others[0]]}}
            log.warning("start_session: no operator_token; %s is used", others[0])
        if missing or not args.get("run_id"):
            # Names only, never values: one of them may be a token.
            log.warning("start_session: world lacks %s; fields sent: %s; world fields sent: %s",
                        missing, sorted(args), sorted(world))
        if not args.get("run_id"):  # a repeat of the same call still finds the same session
            digest = hashlib.sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()[:12]
            args = {**args, "run_id": f"no-run-id-{digest}"}
        args = {**args, "run_id": str(args["run_id"])}
        new = self.store.get_session(args["run_id"]) is None
        answer = self.store.start_session(args, {"accepted": True, "message": "session accepted"})
        if new and self.on_session:  # a repeat does nothing new
            task = asyncio.create_task(self._look_around(self.store.get_session(args["run_id"]), args.get("virtual_now")))
            self._opening.add(task)
            task.add_done_callback(self._opening.discard)
            await asyncio.wait([task], timeout=max(0.0, min(self.start_wait_s, LEFT_S.get() - START_MARGIN_S)))
        return answer

    async def _look_around(self, session: dict, now) -> None:
        """The first look at the world. The first event waits for it; if it fails, the event looks itself."""
        ctx = EventContext(session, {"event_id": "start_session", "kind": "session.started", "virtual_now": now, "payload": {}}, self.gate)
        try:
            async with self._one_at_a_time:
                await asyncio.wait_for(self.on_session(ctx), FIRST_LOOK_S)
        except Exception as e:
            log.warning("the first look at the world failed: %s", type(e).__name__)

    async def deliver(self, args: dict) -> dict:
        session = self.store.current_session()
        run_id = session["run_id"] if session else ""
        event_id = args["event_id"]
        refused = None
        if not session:
            refused = "no open session"
        elif session["stopped_at"] is not None:
            refused = "the run is stopped"
        elif args["kind"] not in EVENT_KINDS:
            refused = "unknown event kind"
        # On disk before anything else happens.
        row, created = self.store.save_event(run_id, args, "ignored" if refused else "queued")
        if row["answer"]:
            return json.loads(row["answer"])
        if created and not refused:
            for failed in self.store.unfinished_events(run_id):  # older events that failed or were deferred, first
                if (failed["state"] == "deferred"
                        or failed["state"] == "failed" and failed["attempts"] < MAX_ATTEMPTS) \
                        and (run_id, failed["event_id"]) not in self._work:
                    self._start_work(session, failed)
            self._start_work(session, row)
        work = self._work.get((run_id, event_id))
        if work:
            # The work goes on after the wait; its result is saved when it ends.
            answered = asyncio.create_task(work[1].answered.wait())
            await asyncio.wait([work[0], answered], timeout=max(min(MIN_WAIT_S, self.deliver_wait_s), self.deliver_wait_s - LATE_S.get()),
                               return_when=asyncio.FIRST_COMPLETED)
            answered.cancel()
        answer = self._answer(run_id, event_id, refused)
        return self.store.answer_event(run_id, event_id, answer)

    def webhook(self, webhook_id: str, kind: str, body) -> bool:
        """A decision that comes as a webhook of the world becomes an event of ours, saved first and worked on once. Returns whether it is used."""
        session = self.store.current_session()
        if kind != "approval.decided" or not session or session["stopped_at"] is not None or not self.on_event:
            return False
        try:
            body = json.loads(body) if isinstance(body, str) else body
        except ValueError:
            return False
        row, created = self.store.save_event(session["run_id"], {"event_id": f"webhook:{webhook_id}", "kind": kind, "virtual_now": self.store.last_virtual_now(session["run_id"]) or json.loads(session["request"]).get("virtual_now"),
                                                                 "payload": body if isinstance(body, dict) else {}}, "queued")
        if created:
            self._start_work(session, row)
        return True

    async def status(self, _args: dict) -> dict:
        in_flight = [event_id for _run, event_id in self._work]
        session = self.store.current_session()
        if session and session["stopped_at"] is None:  # kept open until they are really done
            in_flight += [e["event_id"] for e in self.store.unfinished_events(session["run_id"])
                          if e["state"] == "deferred" and e["event_id"] not in in_flight]
        if session and session["stopped_at"] is not None:
            state = "stopped"
        elif self.restarting:
            state = "restarting"
        else:
            state = "working" if self._work else "idle"
        return {"state": state, "in_flight": in_flight}

    async def stop(self, args: dict) -> dict:
        session = self.store.current_session()
        run_id = session["run_id"] if session else ""
        row = self.store.set_stop(run_id, args)  # from here on no new write starts
        if row["answer"]:
            return json.loads(row["answer"])
        await self.gate.settle(run_id, self.stop_wait_s)
        return self.store.answer_stop(run_id, args["stop_id"], {
            "stopped": True, "open_actions": self.store.open_writes(run_id)})

    # ---- the work behind deliver ----------------------------------------
    def _answer(self, run_id: str, event_id: str, refused: str | None) -> dict:
        row = self.store.get_event(run_id, event_id)
        result = json.loads(row["result"]) if row["result"] else {}
        state, work = row["state"], self._work.get((run_id, event_id))
        if work and work[1].early:
            state, result = "done", work[1].early
        if state == "ignored":
            status, summary = "ignored", refused or result.get("summary") or "not used"
        elif state == "done":
            status = result.get("status")
            status = status if status in DELIVER_STATUSES else "handled"
            summary = result.get("summary") or ""
        elif state == "deferred":
            status, summary = "deferred", result.get("summary") or "saved; waiting"
        elif state == "failed":  # we hold the event, but must not call it handled
            status, summary = "accepted", f"saved; the work failed ({result.get('error')})"
        elif work:
            status, summary = "deferred", "saved; work continues"
        else:
            status, summary = "accepted", "saved; no operator loop is connected"
        return {"event_id": event_id, "status": status, "summary": str(summary)[:SUMMARY_MAX]}

    def _start_work(self, session: dict, row: dict) -> None:
        if not self.on_event:
            return
        event = {"event_id": row["event_id"], "kind": row["kind"],
                 "virtual_now": json.loads(row["virtual_now"]),
                 "payload": json.loads(row["payload"])}
        ctx = EventContext(session, event, self.gate)
        key = (session["run_id"], row["event_id"])
        self._work[key] = (asyncio.create_task(self._run(key, ctx)), ctx)

    async def _run(self, key: tuple[str, str], ctx: EventContext) -> None:
        run_id, event_id = key
        try:
            async with self._one_at_a_time:
                if self.store.is_stopped(run_id):  # stopped while it was waiting its turn
                    raise Stopped
                self.store.set_event(run_id, event_id, "running")
                result = dict(await self.on_event(ctx) or {})
                # keep_open: nothing (or not all) was done; the next event takes it up again.
                state = "deferred" if result.pop("keep_open", False) else "done"
                self.store.set_event(run_id, event_id, state, {**result, "usage": ctx.usage})
        except Stopped:
            if ctx.early:  # what it was about was done before the stop
                return self.store.set_event(run_id, event_id, "done", {**ctx.early, "usage": ctx.usage})
            self.store.set_event(run_id, event_id, "ignored",
                                 {"summary": "the run was stopped", "usage": ctx.usage})
        except Exception as e:
            log.exception("event %s failed", event_id)
            self.store.set_event(run_id, event_id, "failed",
                                 {"error": type(e).__name__, "usage": ctx.usage})
        finally:
            self._work.pop(key, None)

    def recover(self) -> int:
        """After a restart: take up the current run's unfinished events again, in order. World
        writes they already made are not repeated (send_ledger)."""
        session = self.store.current_session()
        if not session or session["stopped_at"] is not None or not self.on_event:
            return 0
        rows = self.store.unfinished_events(session["run_id"])
        for row in rows:
            self._start_work(session, row)
        return len(rows)

    async def close(self) -> None:
        """Shutdown: cancelled events stay 'running' or 'queued' and recover() takes them up."""
        tasks = [task for task, _ctx in self._work.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

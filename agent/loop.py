"""The operator loop: what each event kind does. Plugged into the front door as on_event.

The steps are code; agents are asked only for judgement and words. A tick with nothing due makes no
model call. Every step can be repeated after a crash: agents' answers, actions and sends are stored
under keys made from what they are about (a mail, a person, a price version), never from the time.
"""
import asyncio
import json
import logging
import os
import re

from frontdoor.gate import WriteUncertain

from . import claims, policy, quoted
from .discovery import PAGE, Discovery, advisers, ask_advisers, ask_free_size, briefing, first_round, hands_off_missing, learn, listed, note_channel, owner_people, read_pages
from .executor import NO_CHANNEL, Run
from .model import Chain, ModelFailed
from .research import judge
from .registry import Prices, PricesUnknown, Registry, render, show
from .state import State
from .trace import Trace
from .world import Unbound, World, WorldRefused, WorldUnavailable, dicts, leads_in, people_in, personas_in, pick

log = logging.getLogger("operator")
MAX_OUTREACH_PER_TICK = 8
MAIL_WAITS_BUSINESS_DAYS = 1
MAIL_CHARS = 5000  # more of one mail does not fit beside the rest of the context; the whole text stays in memory
AGAIN_TRIES = 15
OFFER_DAYS_AHEAD = 2  # business days: people answer a day later, and the time must still be open then
PRICES_CHANGED = "our prices have changed since I last quoted them to you"
_WHO = re.compile(r"\b(automated|robot|bot|human|real person|who am I (talking|writing)|an AI)\b", re.I)
PASSED_ON = "I've passed this to the owner for approval."
TO_CONFIRM = "I will confirm with the owner what exactly it includes."
WHICH_WEEK = "In which week should the pilot start? Please name one week."
ORDER_TAKEN = "I have your order. It is not placed yet: I will write to you when it is."
NOT_PLACED = "Nothing is ordered yet."
NO_DISCOUNT = "I have no approval for a discount, so I cannot offer one."
YES_FIRST = "Do you want to order at this price? Nothing is ordered before you reply with a yes."
PRICE_OPEN = "The price is not confirmed yet. I will write to you when it is."
_PRICE_LATER = re.compile(r"\bowner will confirm the price\b", re.I)
NO_ANSWER = "I have no record that answers their question"
_RULE_WORDS = re.compile(r"\b(never|not|no|must|only|stop|avoid|exclude|contact|at least|at most|days?|approv\w+|"
                         r"rule|limit|allow\w*|until|unless|require\w*|discounts?)\b", re.I)
# What an event led to, in the words of our answer to it.
_DID = {"opt_out": "opt-out recorded, nothing more is sent to them", "book_call": "call booked", "submit_order": "order placed", "request_approval": "approval requested from the owner",
        "send_message": "message sent", "hand_off": "handed to the owner with the reason", "times": "a time for the call follows as soon as the calendar can be read", "tell_owner": "owner told", "note": "the owner gets a note", "order": "their order goes to the owner for approval", "ordinary_order": "their order is taken", "apply_policy": "price policy updated in the CRM",
        "re-read_registry": "the owner's change is in force", "decision": "the owner's decision carried out", "no_reply_needed": "no reply was needed",
        "nothing_due": "nothing was due", "call_updated": "call status recorded"}
_LACKS = re.compile(r"\b(?:we|it|product \w+) (?:do(?:es)? not|don['\u2019]t|doesn['\u2019]t|cannot|can['\u2019]t) (?:currently |yet )?(?:support|offer|have|provide|hold|run|include)\b|\bwe have no\b|\b(?:is|are) (?:not|n['\u2019]t) (?:currently |yet )?(?:available|supported|offered|certified|authori[sz]ed)\b", re.I)
_OWNERS_TOPIC = re.compile(r"\b(legal|lawyer|contracts?|agreement|nda|dpa|gdpr|privacy|data protection|security|soc ?2|"
                           r"iso ?27001|compliance|liabilit\w+|insurance|indemni\w+|terms)\b", re.I)


class OperatorLoop:
    def __init__(self, workdir: str, trace_dir: str, model=None, registry: Registry | None = None,
                 world_options: dict | None = None, again_every_s: float = 10.0):
        self.again_every_s = again_every_s  # how often what a failing service could not take is tried again after the answer
        self.workdir, self.trace_dir = workdir, trace_dir
        self.registry = registry or Registry()
        self.model = model or Chain()
        self.state = State(os.path.join(workdir, "operator.sqlite3"))
        self.world_options = world_options or {}
        self._worlds: dict[str, World] = {}

    async def on_session(self, ctx) -> None:
        """While start_session waits for its answer: reads the world's view, then asks the owner's people for the rules only they know. Writes nothing to the world."""
        run = await self._open(ctx)
        if run.world.has("view"):
            await run.view()
            if run.world.has("ask_person"):
                await self._load_people(run)  # first who is a customer: they are not asked for rules
                if not self.state.get(run.id, "people_open"):
                    await briefing(run)

    async def on_event(self, ctx) -> dict:
        run = await self._open(ctx)
        kind, payload = ctx.event["kind"], ctx.event["payload"]
        handler = {"tick": self._tick, "mail.received": self._mail, "approval.decided": self._decided,
                   "owner.changed": self._owner_changed, "call.updated": self._call_updated, "chat.message": self._chat,
                   "delivery.updated": self._delivery_updated}[kind]
        # These two do what needs no model first: an opt-out, a new price.
        works_unready = kind in ("mail.received", "owner.changed")
        if kind in ("owner.changed", "chat.message"):  # both are the owner's side; a mail of a customer names no channel of ours
            note_channel(run, " ".join([f"#{pick(payload, 'channel')}" if kind == "chat.message" and pick(payload, "channel") else "", *(str(v) for d in dicts(payload) for v in d.values() if isinstance(v, str))]))
        await self._kept_writes(run)
        await self._notes_and_orders(run)  # left over from an event that a crash cut short
        summary = "waiting"
        try:
            await self._finish_erasing(run)
            await self._opt_outs_first(run)
            await run.record_opt_outs()
            fresh = not self.state.get(run.id, "ready")
            try:
                await self._get_ready(run)
                self._ask_early(run)
                if kind == "tick" and any(p["stage"] == "found" and not run.blocked(p) for p in self.state.prospects(run.id)):
                    await self._ask_the_rest(run)  # before somebody new is written to; else it waits until the event is answered
            except ModelFailed as e:
                run.open.append(f"the owner's rules are not read yet: {e}")
            if self.state.get(run.id, "ready"):
                if not fresh:  # else they were read a moment ago
                    await read_pages(run, again=kind == "owner.changed")
                try:
                    await self._read_changes(run)
                except ModelFailed as e:
                    run.open.append(f"the owner's change is not read yet, nothing is sent before: {e}")
            if self._rules_read(run):
                await self._catch_up(run)
            if self._rules_read(run) or works_unready:
                summary = await handler(run, payload)
            else:
                if kind == "tick":  # a mail does not wait for the rules without end: after a business day it is the owner's
                    await self._open_mails(run)
                summary = "waiting"
        except ModelFailed as e:
            run.open.append(str(e))
            summary = "waiting"
        result = self._result(run, kind, summary)
        if not run.open:
            ctx.answer_now(result)  # what the event is about is done; the rest can take its time
        run.late = True
        waiting = "; ".join(dict.fromkeys(run.open))
        try:
            await self._afterwards(run, kind)
        finally:
            if run.asking is not None:  # the rules could not be read: what was answered is on disk and is read later
                await asyncio.wait([run.asking])
        calls = {m: run.calls.count(m) for m in dict.fromkeys(run.calls)}
        run.trace("executor", {"type": "event_done", "kind": kind, "model_calls": len(run.calls), "by_model": calls,
                               "tokens": run.ctx.usage["tokens_in"] + run.ctx.usage["tokens_out"]},
                  policy.ACT, "-", waiting or summary, "deferred" if waiting else "done")
        log.info("%s %s: %d model calls %s%s", kind, run.event_id, len(run.calls), json.dumps(calls),
                 f", deferred: {waiting}" if waiting else "")
        return result

    @staticmethod
    def _result(run: Run, kind: str, summary: str) -> dict:
        """Our answer to the event."""
        led_to = "; ".join(dict.fromkeys(_DID[t] for t in run.done if t in _DID)) or "no action was needed"
        waiting = "; ".join(dict.fromkeys(run.open))
        if waiting:  # the next tick looks at everything that is due, so an old tick is not repeated
            return {"status": "deferred", "keep_open": kind != "tick",
                    "summary": f"deferred: {waiting}. So far: {led_to}."}
        status = "ignored" if summary.startswith("ignored") else "handled"
        return {"status": status, "summary": f"{summary}. Outcome: {led_to}."}

    # ---- after the answer ------------------------------------------------------------------------
    async def _afterwards(self, run: Run, kind: str) -> None:
        """What nobody outside waits for: notes and orders to the owner, then decisions, then questions to the owner's people. A question takes about
        20 s, so a later event goes first; what is left is on disk and goes on after that one."""
        try:
            if self._rules_read(run):
                await self._asked_early(run)  # what they say may hold an order, so it comes first
            await self._notes_and_orders(run)
            if self._rules_read(run):
                await self._decisions(run, kind)
                for key, item in self.state.later(run.id):
                    if run.ctx.others_waiting():
                        break
                    if item["do"] in ("write", "times"):
                        continue  # when the next event starts: what failed a moment ago would fail again
                    if await (self._tell_crm(run, item) if item["do"] == "crm" else self._advice(run, item)):
                        self.state.drop(run.id, key)
                if not run.ctx.others_waiting():
                    await self._ask_the_rest(run)
            await self._remind_owner(run)
            await self._until_it_works(run)
        except ModelFailed as e:
            log.warning("work after the answer waits for a model: %s", e)

    async def _until_it_works(self, run: Run) -> None:
        """What a failing service could not take (a CRM write, a booking, an order) is tried again under its own key until the next event comes. In run 01a2af7f the
        calendar failed for the length of one event, and the call they asked for was never booked."""
        def left():
            lost = [a for a in self.state.actions(run.id, "retry") if a["type"] in ("submit_order", "book_call") and not a["result"]]
            return lost, [(k, x) for k, x in self.state.later(run.id) if x["do"] in ("write", "times")]
        for _ in range(AGAIN_TRIES):
            lost, items = left()
            if not lost and not items:
                return
            for _tenth in range(10):  # a stop or a later event ends the wait
                if run.ctx.stopped() or run.ctx.others_waiting():
                    return
                await asyncio.sleep(self.again_every_s / 10)
            run.world.down.clear()
            attempts, run.world.attempts = run.world.attempts, 1  # one try each time, not five
            try:
                await self._kept_writes(run)
                for key, item in items:
                    if item["do"] == "times" and self._rules_read(run) and await self._times_later(run, item):
                        self.state.drop(run.id, key)
                for a in lost:
                    await self._perform_and_follow(run, a)
            finally:
                run.world.attempts = attempts

    async def _notes_and_orders(self, run: Run) -> None:
        late, run.late = run.late, True
        for key, item in self.state.later(run.id):
            if item["do"] == "note":
                if not await run.send_note({"type": item.get("kind", "tell_owner"), "about": item["about"], "text": item["text"]}, item["key"], item["agent"], once=item.get("once", False)):
                    continue  # the chat is down: at the next event
            elif item["do"] == "times":
                if run.trigger == item["event"] or not self._rules_read(run) or not await self._times_later(run, item):
                    continue
            elif item["do"] == "order":
                p = self.state.prospect(run.id, item["person"])
                mail = self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, item["mail"])
                products, _v = await run.prices.current(run.vtime)
                if p and mail and products.get(item["product"]) and not run.blocked(p):
                    await self._order(run, p, products[item["product"]], item["quote"], mail, item.get("in_force"))
            else:
                continue
            self.state.drop(run.id, key)
        run.late = late

    async def _decisions(self, run: Run, kind: str) -> None:
        """An approval may have been decided without an event for it, and a request may not have got through for want of a channel name: now there is time to ask for one."""
        no_way = [a for a in self.state.actions(run.id, "waiting") if not a["approval_id"] and (a["type"] == "approve_template" or not self._waits_for_template(a))]
        if kind in ("mail.received", "owner.changed") or no_way:
            await self._look_at_waiting(run)

    async def _advice(self, run: Run, item: dict) -> bool:
        """The owner's pages name people to ask before a discount is quoted or a start date promised. What they say is a rule from then on, the
        owner sees it, and an order it speaks against is held."""
        for said in await ask_advisers(run, item["topic"], item.get("week")):
            await run.tell_owner(f"{item['person']}:advice", f"Before you decide about {item['person']}: I asked {said}")
        for a in self.state.actions(run.id, "waiting", "retry"):
            if a["type"] == "submit_order":
                await self._perform_and_follow(run, a)
        return bool(self.state.get(run.id, f"advice:{item['topic']}"))

    def _rules_read(self, run: Run) -> bool:
        return bool(self.state.get(run.id, "ready")) and not self.state.get(run.id, "unread_rules")

    async def _open_mails(self, run: Run) -> int:
        mails = self.state.rows("SELECT * FROM mails WHERE run_id=? AND direction='in' AND handled=0 ORDER BY seq", run.id)
        for m in mails:
            await self._answer(run, m)
        return len(mails)

    async def _opt_outs_first(self, run: Run) -> None:
        """Opt-outs in mails that still wait for their turn. By code, before anything else is done or sent: they hold from the moment they arrive."""
        for e in run.ctx.gate.store.unfinished_events(run.id):
            if e["kind"] != "mail.received" or self.state.get(run.id, f"looked:{e['event_id']}"):
                continue
            mail = self._parse_mail(json.loads(e["payload"]), e["event_id"])
            if mail and policy.opts_out(mail["text"]) and not policy.wants_erasure(mail["text"]):
                p = await self._who(run, mail)
                if p:
                    await self._opt_out(run, p, {**mail, "message_id": mail["id"]})
            self.state.put(run.id, f"looked:{e['event_id']}", True)

    async def _read_changes(self, run: Run) -> None:
        """Changes by the owner that no model could read when they came. Nothing is sent before."""
        async def read(change):
            await learn(run, [change], change["id"])
            self.state.put(run.id, "unread_rules", [c for c in self.state.get(run.id, "unread_rules")
                                                    if c["id"] != change["id"]])
        waiting = self.state.get(run.id, "unread_rules") or []
        # Pages are read side by side: one after the other they took 20 s of the 60 an event has. Changes keep their order.
        failed = [x for x in await asyncio.gather(*(read(c) for c in waiting if c.get("kind") == PAGE), return_exceptions=True) if x]
        if failed:
            raise failed[0]
        for change in waiting:
            if change.get("kind") != PAGE:
                await read(change)

    async def _catch_up(self, run: Run) -> None:
        """After a crash: actions that happened but whose consequences (stage, confirmation) did not,
        and messages whose template was approved but which had not gone out yet."""
        for a in self.state.actions(run.id, "done"):
            await self._follow(run, a)
        for a in self.state.actions(run.id, "new", "retry"):
            await self._perform_and_follow(run, a)
        for a in self.state.actions(run.id, "waiting"):
            if a["type"] == "send_message" and not a["approval_id"] \
                    and self.state.get(run.id, f"template_ok:{a['args'].get('template')}"):
                await self._perform_and_follow(run, a)

    async def _open(self, ctx) -> Run:
        run_id = ctx.session["run_id"]
        world = self._worlds.get(run_id)
        if world is None:  # first use: this is where a bad URL or token shows up
            world = World(ctx.session["mcp_url"], ctx.session["operator_token"],
                          overrides=self.registry.bindings, **self.world_options)
            await world.connect()
            self._worlds[run_id] = world
            folder = os.path.join(self.workdir, "".join(c if c.isalnum() or c in "-_" else "_" for c in run_id))
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "world-tools.json"), "w") as f:
                json.dump({"tools": world.tools, "bound": {k: v["name"] for k, v in world.bound.items()},
                           "unbound": world.unbound}, f, indent=1)
        world.down.clear()  # a service that failed in an earlier event gets a new chance
        prices = Prices(self.state, run_id, self.registry, world)
        run = Run(ctx, self.state, world, self.registry, prices, self.model, Trace(self.trace_dir, run_id))
        if not self.state.get(run_id, "opened"):
            request = json.loads(ctx.session["request"])
            self.state.put(run_id, "session_products", request.get("products"))
            self.state.put(run_id, "owner_brief_id", request.get("owner_brief_id"))
            brief = json.loads(ctx.session["brief"])
            self.state.put(run_id, "brief", brief if isinstance(brief, str) else json.dumps(brief) if brief else "")
            self.state.put(run_id, "sender", ctx.session["client_name"] or self.registry.owner["name"])
            run.trace("executor", {"type": "bind_tools", "bound": {k: v["name"] for k, v in world.bound.items()},
                                   "unbound": world.unbound}, policy.ACT, "-", "names come from tools/list", "done")
            self.state.put(run_id, "opened", True)
        return run

    # ---- before the first action: who is out there, and which rules hold --------------------
    async def _get_ready(self, run: Run) -> None:
        if self.state.get(run.id, "ready"):
            return
        try:
            await self._load_people(run)
        except WorldUnavailable as e:  # without the list we do not know who is a customer, so nobody is asked anything
            run.trace("research", {"type": "list_people"}, policy.ACT, "-", str(e), "retry later")
            self.state.put(run.id, "people_open", True)
        await read_pages(run)  # before any question: what the owner wrote down
        brief = json.loads(run.ctx.session["brief"])
        told = [{"id": "brief", "person": "start_session", "kind": "brief", "question": "the brief",
                 "answer": brief if isinstance(brief, str) else json.dumps(brief)}] if brief else []
        # With the owner's written rules at hand an event does not wait for the questions: they come after its answer.
        later = run.ctx.event["kind"] in ("mail.received", "owner.changed") and bool(self.state.get(run.id, "pages")) or bool(self.state.get(run.id, "people_open"))
        if later:  # the brief is read beside the pages
            for x in await asyncio.gather(self._read_changes(run), learn(run, told, "extract_rules:start"), return_exceptions=True):
                if isinstance(x, BaseException):
                    raise x
        else:
            await self._read_changes(run)
        if run.world.has("ask_person") and run.world.has("view"):
            people = await owner_people(run)
            if people:
                self.state.put(run.id, "owner_persona", people[0]["person_id"])
            if later:
                self.state.put(run.id, "questions_open", True)
            answers = [] if later else list(await Discovery(run, people).interview())
            # Read together with the brief below; _ask_the_rest goes on from here.
            self.state.put(run.id, "answers_read", [a["id"] for a in answers if a["useful"]])
        else:
            answers = []
            run.trace("lead", {"type": "ask_person"}, policy.ACT, "-", "this world has no one to ask", "failed")
        if not later:
            await learn(run, [a for a in told + answers if a.get("useful", True)], "extract_rules:start")
        self.state.put(run.id, "ready", True)
        beyond = [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:") if not policy.covered(m["value"])]
        if beyond:
            await run.tell_owner("rules", "Rules I know but cannot check by code; I only keep them in mind when I "
                                 "write: " + " | ".join(beyond))
        try:
            products, _v = await run.prices.current(run.vtime)
            bare = [p["name"] for p in products.values() if not p["prices"]]
            if bare:
                await run.tell_owner("prices", f"No price is given for {', '.join(bare)}: I will not quote one.")
        except PricesUnknown as e:
            await run.tell_owner("prices", f"{e}. Nothing goes out until a product and its price are known.")

    async def _ask_the_rest(self, run: Run) -> None:
        """Questions the first event had no time for, or that got no answer on another day. New answers become rules."""
        if self.state.get(run.id, "people_open"):
            return
        if not (run.world.has("ask_person") and run.world.has("view")) or not self.state.get(run.id, "questions_open"):
            return
        await self._asked_early(run)
        await self._learn_new(run, await Discovery(run, await owner_people(run)).interview())

    def _ask_early(self, run: Run) -> None:
        """At the first event the owner's people are asked about their own work while we work on the event itself: in run 01a2ae2f one rule came a week late and one never."""
        if run.asking is None and run.world.has("ask_person") and run.world.has("view") and not self.state.get(run.id, "people_open") and not self.state.get(run.id, "asked_first") \
                and self.state.get(run.id, "ready"):
            run.asking = asyncio.create_task(first_round(run))

    async def _asked_early(self, run: Run) -> None:
        if run.asking is not None:
            task, run.asking = run.asking, None
            await self._learn_new(run, await task)

    async def _learn_new(self, run: Run, log: list[dict]) -> None:
        read = self.state.get(run.id, "answers_read") or []
        # What a customer answers is data and no rule. In run 01a2b18f a CTO's "we want a pilot if our staff engineer signs off" became one of the owner's rules, and their order waited for it.
        new = [a for a in log if a["useful"] and a["id"] not in read and not self.state.prospect(run.id, a["person"])]
        if new:
            await learn(run, new, "extract_rules:" + ",".join(a["id"] for a in new))
            self.state.put(run.id, "answers_read", read + [a["id"] for a in new])

    async def _load_people(self, run: Run) -> None:
        try:
            shown = leads_in(await run.view()) if run.world.has("view") else []
            try:
                data = await run.world.read("list_people")
            except (Unbound, WorldRefused, WorldUnavailable):
                if not shown:
                    raise
                data = []
            have = {str(d.get("lead_id")) for d in dicts(data)}
            data = [data, *(d for d in shown if str(d["lead_id"]) not in have)]
            found = people_in(data)
            for p in personas_in(run.seen()):  # a person whose lead the view gives
                lead = next((d["lead_id"] for d in dicts(run.seen()) if d.get("lead_id") and str(pick(d, "person_id", "persona_id")) == p["person_id"]), None)
                if lead:
                    self.state.put(run.id, f"lead:{p['person_id']}", str(lead))
            self.state.put(run.id, "lead_ids", [str(d["lead_id"]) for d in dicts(data) if d.get("lead_id")])
            for d in dicts(data):  # a list of leads that names its person
                if d.get("lead_id") and pick(d, "person_id", "contact_id"):
                    self.state.put(run.id, f"lead:{pick(d, 'person_id', 'contact_id')}", str(d["lead_id"]))
            found += await self._people_of_leads(run, dicts(data)) if not found else []
        except (Unbound, WorldRefused) as e:
            run.trace("research", {"type": "list_people"}, policy.ACT, "-", str(e), "failed")
            return
        for p in found:
            if not run.erased(p):  # the directory still lists somebody who asked us to forget them
                new = not self.state.prospect(run.id, p["person_id"])
                self.state.add_prospect(run.id, p)
                if new and re.search(r"opted.?out|declined|closed.?lost", str(p.get("lead_stage")), re.I):
                    self.state.set_prospect(run.id, p["person_id"], stage="declined")  # no outreach; if they write, they get an answer
        self.state.put(run.id, "people_open", None)

    async def _people_of_leads(self, run: Run, records: list[dict]) -> list[dict]:
        """Some worlds list leads (a company, no person) and show the people only in `view`. A person belongs to the lead that names them, whose id
        theirs begins with, or whose company their name or role names. They are prospects, so they are not the owner's people."""
        leads, out = [d for d in records if d.get("lead_id")], []
        if not leads or not run.world.has("view"):
            return []
        for p in personas_in(await run.view()):
            about = f"{p['name']} {p['role']} {p['company']}".lower()
            lead = next((d for d in leads if re.search(rf"\"{re.escape(p['person_id'])}\"", json.dumps(d))), None) or next((d for d in leads if re.match(rf"{re.escape(str(d['lead_id']))}[._-]", p["person_id"])
                         or d.get("company") and str(d["company"]).lower() in about), None)
            if lead:
                self.state.put(run.id, f"lead:{p['person_id']}", str(lead["lead_id"]))
                size = pick(lead, "size", "team_size", "company_size")
                out.append({**p, "company": lead.get("company"), "lead_stage": lead.get("stage"), "profile": f"a team of {size}" if size else ""})
        return out

    # ---- tick -------------------------------------------------------------------------------
    async def _tick(self, run: Run, _payload) -> str:
        worked = await self._open_mails(run)
        worked += await self._look_at_waiting(run)
        for a in self.state.actions(run.id, "done"):
            if a["type"] == "submit_order":
                worked += await self._tell_order(run, a["person_id"])
        await self._research(run)
        due = self._due(run)
        due = (await self._choose(run, due))[:MAX_OUTREACH_PER_TICK]
        unread = self.state.get(run.id, "pages_open")
        if due and unread and policy.business_days(policy.when(unread), run.now) < 1:  # they may name somebody we must not write to
            run.open.append(f"{len(due)} messages wait: the owner's policy pages cannot be read now")
            due = []
        try:
            openings = await self._openings(run, due)
        except ModelFailed as e:
            run.open.append(f"{len(due)} messages are not written: {e}")
            due = []
        for d in due:
            await self._outreach(run, d["person"], d["n"], openings.get(d["person"]["person_id"], ""))
            worked += 1
        if not worked:
            run.trace("lead", {"type": "nothing_due"}, policy.ACT, "-", "the pipeline has nothing due", "done")
            return "nothing due"
        return f"{worked} things were due"

    async def _look_at_waiting(self, run: Run) -> int:
        """Decisions whose event never came, and approvals that could not be asked for."""
        n = 0
        for a in self.state.actions(run.id, "waiting"):
            if a["approval_id"] and run.world.has("get_approval"):
                try:
                    shown = dicts(await run.world.read("get_approval", id=a["approval_id"]))
                except (Unbound, WorldRefused, WorldUnavailable):
                    continue
                decision = next((_decision(d) for d in shown if _decision(d) is not None), None)
                if decision is not None:
                    await self._decide(run, a, decision, next((str(pick(d, "note", "comment", "decision_note")) for d in shown if pick(d, "note", "comment", "decision_note")), ""))
                    n += 1
            elif not a["approval_id"] and a["type"] == "approve_template":
                await run.ask_owner_for_template(a["args"]["template"])
            elif not a["approval_id"] and not self._waits_for_template(a):
                await run.perform(a)
        return n

    async def _remind_owner(self, run: Run) -> None:
        """What only the owner can decide is an open action until it is decided. Once a business day the owner is reminded of all of them in one note;
        nothing is sent or ordered instead."""
        waiting = {a["key"]: a for a in self.state.actions(run.id, "waiting") if a["type"] == "approve_template" or not self._waits_for_template(a)}
        late = []
        for m in self.state.recall(run.id, "work", "owner", "open:"):
            key, entry = m["key"][5:], m["value"]
            if entry["state"] != "open":
                continue
            if key not in waiting:
                now = self.state.action(run.id, key)
                self.state.remember(run.id, "work", "owner", m["key"], {**entry, "state": now["state"] if now else "closed"}, run.trigger, run.vtime)
            elif policy.business_days(policy.when(entry["asked"]), run.now) >= 1:
                late.append(f"{entry['what']} (asked on {entry['asked'][:10]}, " + (f"approval {waiting[key]['approval_id']})" if waiting[key]["approval_id"] else "the request itself did not get through)"))
        if late and run.now.weekday() < 5 and self.state.get(run.id, "reminded_on") != run.day:
            await run.tell_owner(f"open-actions:{run.day}", f"Still waiting for your decision, nothing of this goes out before: {'; '.join(late)}. Please approve or reject.")
            self.state.put(run.id, "reminded_on", run.day)

    def _waits_for_template(self, a) -> bool:
        return bool(a["args"].get("template"))

    async def _research(self, run: Run) -> None:
        todo = [p for p in self.state.prospects(run.id) if p["contact"] is None and not run.blocked(p)
                and p["stage"] == "found"]
        try:
            products, _v = await run.prices.current(run.vtime)
        except PricesUnknown:
            return
        for p in todo:
            found = judge(p, products)
            self.state.set_prospect(run.id, p["person_id"], contact=int(found["contact"]), need=p["profile"],
                                    can_decide=None if found["can_decide"] is None else int(found["can_decide"]),
                                    product_id=found["product_id"])
            self.state.remember(run.id, "prospect", p["person_id"], "fit", found, "the world's directory", run.vtime)
            run.trace("research", {"type": "fit", "person": p["person_id"], **found}, policy.ACT, "-",
                      found["reason"], "done")

    def _due(self, run: Run) -> list[dict]:
        limits, due = run.limits(), []
        ordering = {run.lead(a["person_id"]) for a in self.state.actions(run.id, "new", "retry", "waiting") if a["type"] == "submit_order"} - {None}  # nor do their colleagues
        open_drafts = {a["person_id"] for a in self.state.actions(run.id, "new", "retry", "waiting")
                       if a["type"] in ("send_message", "submit_order")}  # an order that waits needs no sales mail
        for p in self.state.prospects(run.id):
            if not p["contact"] or run.blocked(p) or p["person_id"] in open_drafts or run.lead(p["person_id"]) in ordering:
                continue
            thread = self.state.thread(run.id, p["person_id"])
            ours = []
            for m in thread:
                ours = [] if m["direction"] == "in" else ours + [m]
            if p["stage"] == "found" and not thread:
                due.append({"person": p, "n": 0})
            elif p["stage"] in ("contacted", "replied") and ours:
                gap = policy.business_days(policy.when(ours[-1]["virtual_time"]), run.now)
                if gap >= limits["follow_up_business_days"]:
                    due.append({"person": p, "n": len([m for m in thread if m["direction"] == "out"]),
                                "dormant": len(ours) >= limits["max_unanswered"]})
        return due

    async def _choose(self, run: Run, due: list[dict]) -> list[dict]:
        for d in [d for d in due if d.get("dormant")]:
            await run.set_stage(d["person"]["person_id"], "dormant", "R2: no answer to the allowed messages")
        due = [d for d in due if not d.get("dormant")]
        return sorted(due, key=lambda d: (d["person"]["can_decide"] != 1, d["n"] > 0))

    async def _openings(self, run: Run, due: list[dict]) -> dict:
        """All openings of this tick, in one call."""
        people, (products, _v) = [], await run.prices.current(run.vtime) if due else ({}, 0)
        for d in due:
            p = d["person"]
            if not self.state.action(run.id, _message_key(p, d["n"])):
                said = [m["text"].split("\n\n")[1][:300] for m in self.state.thread(run.id, p["person_id"])
                        if m["direction"] == "out" and m["text"].count("\n\n") > 1]
                ask = self._question(run, p, _product(products, p), _message_key(p, d["n"])) if d["n"] else ""
                people.append({"person_id": p["person_id"], "name": p["name"], "company": p["company"],
                               "about": str(p["need"] or "")[:400], "message_number": d["n"] + 1,
                               **({"question": ask} if ask else {}), **({"said_before": said} if said else {})})
        if not people:
            return {}
        ids = [x["person_id"] for x in people]
        key = "openings:" + ",".join(f"{x['person_id']}:{x['message_number']}" for x in people)
        out = await run.ask_agent("outreach", {"people": people}, key, lambda o: (
            f"no opening for {sorted(set(ids) - got)}" if set(ids) - (got := {x["person_id"] for x in o["openings"]}) else None))
        return {x["person_id"]: x["opening"] for x in out["openings"]}

    async def _outreach(self, run: Run, p: dict, n: int, opening: str) -> None:
        purpose = "first" if n == 0 else "follow-up"
        key = _message_key(p, n)
        template = self.registry.templates["first-outreach" if n == 0 else "follow-up"]
        if not self.state.action(run.id, key):
            products, _v = await run.prices.current(run.vtime)
            product = products.get(p["product_id"]) or next(iter(products.values()))
            proof = next((e["claim"] for e in product["evidence"] if e["id"] == product.get("lead_evidence")), None)
            opening = opening.strip()
            thread, ask = self.state.thread(run.id, p["person_id"]), self._question(run, p, product, key) if n else ""
            problem = "the draft has no opening for them" if not opening else "it announces open times and names none" if policy.announces_times(
                opening) else policy.unbacked_claim(opening, products) or policy.unbacked_number(
                opening, products) or claims.beyond_evidence(opening, products, run.theirs(p), p["company"] or "") or quoted.misquoted(opening, *run.their_words(p["person_id"]))
            repeated = None if problem else claims.repeats(opening, thread)
            problem = problem or repeated and f"we wrote this to them before: {repeated[:120]!r}"
            if problem:
                run.trace("outreach", {"type": "draft", "text": opening}, policy.NEVER, "R5", problem, "refused")
                opening = _plain_opening(p, product, n, thread, ask)
            elif ask and "?" not in opening:
                opening = f"{opening} {ask}"
            slots = {"first_name": str(p["name"] or "there").split()[0], "company": p["company"] or "Your team",
                     "opening": opening, "pitch": product["pitch"], "price_line": product["price_line"],
                     "proof": f"{proof}\n\n" if proof else "", "sender": self._sender(run)}
            run.action(key, "send_message", "outreach", p["person_id"], purpose=purpose, opening=opening,
                       template=f"{template['id']}", subject=_fill(template["subject"], slots),
                       text=_fill(template["body"], slots),
                       evidence=[product["lead_evidence"]] if proof else [])
        await self._perform_and_follow(run, self.state.action(run.id, key))

    def _question(self, run: Run, p: dict, product: dict, key: str) -> str:
        """The next discovery question for this person: one they have not been asked, first the one their own
        words point to. Chosen once per message, so that a repeat after a crash asks the same."""
        kept = self.state.get(run.id, f"question:{key}")
        if kept is not None:
            return kept
        asked = {m["key"] for m in self.state.recall(run.id, "prospect", p["person_id"], "asked:")}
        left = [q for q in product.get("discovery") or [] if f"asked:{q['topic']}" not in asked]
        wrote = [m["text"] for m in self.state.thread(run.id, p["person_id"]) if m["direction"] == "in"]
        theirs = set(re.findall(r"[a-z]+", policy.new_text(wrote[-1]).lower())) if wrote else set()
        q = max(left, key=lambda q: len(theirs & set(q.get("when") or [])), default=None)
        text = q["ask"].replace("{company}", p["company"] or "your company") if q else ""
        if q:
            self.state.remember(run.id, "prospect", p["person_id"], f"asked:{q['topic']}", text, key, run.vtime)
        self.state.put(run.id, f"question:{key}", text)
        return text

    def _sender(self, run: Run) -> str:
        return run.signature()

    async def _perform_and_follow(self, run: Run, a: dict) -> dict:
        if await self._refused_by_owner(run, a):
            return self.state.action(run.id, a["key"])
        if a["type"] == "submit_order" and a["approved_text"] and a["state"] in ("waiting", "retry") and run.unchecked():
            for said in await ask_advisers(run, "start", a["args"].get("start_week")):  # the owner was faster than our questions
                await run.tell_owner(f"{a['person_id']}:advice", f"About the order of {a['person_id']} that you approved: I asked {said}")
        if a["type"] == "send_message":  # one may have come in while we were writing
            await self._opt_outs_first(run)
        a = await run.perform(a)
        if a["state"] == "done":
            await self._follow(run, a)
        elif a["type"] == "send_message" and a["state"] == "refused" and NO_CHANNEL in str(json.loads(a["result"] or "{}").get("error")):
            if not self.state.get(run.id, f"no_channel:{a['key']}"):  # nothing goes out over another person's channel
                await run.hand_off(a["person_id"], f"I have {NO_CHANNEL}, so I sent nothing. The message was: \"{a['args'].get('rendered') or a['args']['text']}\"")
                self.state.put(run.id, f"no_channel:{a['key']}", True)
        elif a["type"] == "submit_order" and a["state"] in ("retry", "refused"):  # one that waits for the owner is held by nothing else any more
            result = json.loads(a["result"] or "{}")
            if result.get("rule") == "price-agreed":
                await self._ask_price(run, a)
            elif result.get("rule") == "start-week":
                await self._ask_later_week(run, a)
            elif result.get("rule") == "order-details":
                await self._ask_week(run, a)
                if result.get("held") == "not known yet: price" and a["state"] == "retry":
                    await run.ask_before_price(a)
            elif a["state"] == "refused" and result.get("error") and not self.state.get(run.id, f"order_note:{a['key']}"):
                await run.hand_off(a["person_id"], f"the order tool did not take their order: {result['error']}. Please place it yourself: {a['args']['note']}", "pilot-delivery")
                self.state.put(run.id, f"order_note:{a['key']}", True)
        return a

    async def _follow(self, run: Run, a: dict) -> None:
        """What follows from the action having happened. Each step can be repeated; done once."""
        if self.state.get(run.id, f"followed:{a['key']}"):
            return
        p, kind = a["person_id"], a["type"]
        if kind == "send_message" and a["args"]["purpose"] in ("first", "follow-up"):
            await run.set_stage(p, "contacted", f"{a['args']['purpose']} message sent")
        elif kind == "book_call":
            await run.set_stage(p, "call_booked", f"call booked for {a['args']['in_words']}")
            await run.tell_owner(p, f"R9: call booked with {p} for {a['args']['in_words']}. "
                                 f"{'They can decide.' if a['args']['qualified'] else 'Not known whether they can decide.'}")
            await self._say(run, f"confirm:{a['key']}", p, "confirm", a["args"]["subject"],
                            f"Your call is booked for {a['args']['in_words']}.\n\n" + (a["args"].get("also") or "")
                            + self._sender(run), in_reply_to=a["args"]["in_reply_to"])
        elif kind == "submit_order":
            by_rule = json.loads(a["result"] or "{}").get("rule") == "R13"
            await run.set_stage(p, "pilot_ordered", "ordered at the price in force; the owner's written rule R13 authorised it" if by_rule else "the owner approved the pilot order")
            if by_rule:
                await run.tell_owner(f"{p}:order", f"R13: I placed an ordinary order without asking you, under your written rule. {a['args']['note']}")
            small = run.small_company(p)  # they have heard nothing since they ordered; the text of a template needs an approval that this owner does not give
            shown = await run.order_shown(p) if by_rule or small else None
            if shown:  # the answer to their own order, like the note about a booked call; it counts as told for this state
                week = f" It starts in {a['args']['start_week'].replace('-', ' ')}." if a["args"].get("start_week") else ""
                last = [m for m in self.state.thread(run.id, p) if m["direction"] == "in"][-1:]
                await self._say(run, _order_state(shown), p, "status", _re(last[0]["subject"] if last else "your order"), f"Your order {shown['order_id']} is placed.{week}" + (f" The price is {show(a['args']['amount'], (await run.prices.current(run.vtime))[0][a['args']['product_id']]['currency'])}." if small else ""), agent="pilot-delivery")
            else:
                await self._tell_order(run, p)
        elif kind == "send_message" and a["args"]["purpose"] == "discount":  # the owner approved it, and now they were told
            if self.state.prospect(run.id, p)["stage"] == "handed_to_owner":
                await run.set_stage(p, "replied", "the owner approved what they asked for, and they were told")
            self.state.remember(run.id, "work", p, f"terms:{a['key']}", a["args"]["ask"], a["args"]["in_reply_to"], run.vtime)
        self.state.put(run.id, f"followed:{a['key']}", True)

    async def _say(self, run: Run, key, person_id, purpose, subject, text, agent="conversation", add="", **more) -> dict:
        # Whatever the draft did: our own sentence, then the signature, once, at the end.
        sender = self._sender(run)
        text = re.sub(r"\s*\((evidence|sources?)\b[^)]*\)", "", text, flags=re.I)  # our ids mean nothing to them
        text = "\n\n".join(x for x in (re.sub(r"\n{3,}", "\n\n", text.replace(sender, "")).strip(), add, sender) if x)
        a = run.action(key, "send_message", agent, person_id, purpose=purpose, subject=subject, text=text,
                       **{"evidence": [], **more})
        return await self._perform_and_follow(run, a)

    # ---- mail ----------------------------------------------------------------------------------
    async def _mail(self, run: Run, payload: dict) -> str:
        mail = await self._read_mail(run, payload)
        if not mail:
            return "ignored: the event has no mail that can be read"
        mine = self.state.get(run.id, f"mail_event:{mail['id']}") == run.event_id
        before = self.state.one("SELECT person_id FROM mails WHERE run_id=? AND message_id=? AND handled=1", run.id, mail["id"])
        if before and before["person_id"].startswith("erased:"):  # the event came again and brought their words back
            run.ctx.gate.store.erase(run.id, _names([mail["from"], mail["name"], mail["person_id"]], []).search)
        if before:
            if mine:
                return "the mail was handled since"
            run.trace("conversation", {"type": "mail", "id": mail["id"]}, policy.NEVER, "exactly-once",
                      "this mail was answered before", "refused")
            return "ignored: this mail was handled before"
        person = await self._who(run, mail)
        if person is None:
            return "a mail of somebody who asked to be forgotten: nothing kept, nothing sent"
        self.state.add_mail(run.id, mail["id"], person["person_id"], "in", mail["subject"], mail["text"], run.vtime)
        row = self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, mail["id"])
        if mail.get("channel"):
            self.state.put(run.id, f"channel_of:{person['person_id']}", mail["channel"])
        if not mine:
            self.state.put(run.id, f"mail_event:{mail['id']}", run.event_id)
        await self._answer(run, row)
        return "mail handled"

    @staticmethod
    def _parse_mail(payload: dict, event_id: str) -> dict | None:
        def parse(d):
            pid = pick(d, "person_id", "prospect_id", "contact_id", "from_person", "from_person_id")  # the world's own id of who wrote; an address beside it is only an address
            sender = pick(d, "from", "sender", "from_email", "from_address", "email") or pid
            name = None
            if isinstance(sender, dict):
                name, sender = pick(sender, "name", "display_name"), pick(sender, "email", "address", "person_id", "id")
            m = re.match(r"\s*(.*?)\s*<([^>]+)>\s*$", str(sender or ""))
            if m:
                name, sender = m[1] or name, m[2]
            text = pick(d, "text", "body", "message", "content")
            if isinstance(text, dict):
                text = pick(text, "text", "body", "content")
            mid = pick(d, "message_id", "mail_id", "id")
            sender = sender or pid
            if not (sender and text):
                return None
            return {"id": str(mid or f"event:{event_id}"), "from": str(sender), "text": str(text),
                    "name": pick(d, "from_name", "sender_name", default=name), "subject": str(pick(d, "subject", default="")),
                    "person_id": pid, "channel": pick(d, "channel_id", "reply_channel"), "lead": pick(d, "lead_id")}
        return next((m for m in map(parse, dicts(payload)) if m), None)

    async def _read_mail(self, run: Run, payload: dict) -> dict | None:
        found = self._parse_mail(payload, run.event_id)
        if found or not run.world.has("read_inbox"):
            return found
        parse = lambda d: self._parse_mail(d, run.event_id)  # noqa: E731
        wanted = pick(payload, "message_id", "mail_id", "id")  # the event only points at the mail
        items = [m for m in map(parse, dicts(await run.world.read("read_inbox"))) if m]
        return next((m for m in items if m["id"] == str(wanted)), None)

    async def _who(self, run: Run, mail: dict) -> dict | None:
        """The person who wrote: by id, address, or the same name at the same domain (an alias). None: they asked us
        to forget them, so we do not take them in again."""
        seen = {"person_id": mail["person_id"], "name": mail["name"],
                "email": mail["from"] if "@" in mail["from"] else None}
        theirs = self.state.get(run.id, f"person_at:{str(seen['email']).lower()}") if seen["email"] else None
        seen["person_id"] = seen["person_id"] or theirs
        if not seen["email"]:
            seen["person_id"] = mail["person_id"] or mail["from"]
        if run.erased(seen):
            run.ctx.gate.store.erase(run.id, _names([mail["from"], mail["name"], mail["person_id"]], [mail["id"]]).search)
            run.trace("conversation", {"type": "mail"}, policy.NEVER, "R1", "they asked to be forgotten: we do not read or answer this", "refused")
            await run.tell_owner("erased", f"Somebody whose data I erased on their request wrote again (mail {mail['id']}). I kept nothing of it; "
                                 "if it needs an answer, it is yours.")
            return None
        for attempt in range(2):
            everybody = self.state.prospects(run.id)
            known = next((p for p in everybody if seen["person_id"] and p["person_id"].lower() == str(seen["person_id"]).lower()), None) \
                or next((p for p in everybody if policy.identities(p) & policy.identities(seen)), None)
            fits = [p for p in everybody if policy.address_fits(seen["email"], p)] if not known and seen["email"] and not seen["person_id"] else []
            known = known or (fits[0] if len(fits) == 1 else None)
            if known:
                return self._known(run, known, seen["email"], mail.get("lead"))
            if attempt == 0:
                try:
                    await self._load_people(run)  # someone who joined since
                except WorldUnavailable:
                    break  # an opt-out must be kept all the same
        new = {**seen, "person_id": str(seen["person_id"] or mail["from"]), "name": mail["name"] or mail["from"].split("@")[0],
               "company": mail["from"].split("@")[-1].split(".")[0] if "@" in mail["from"] else None,
               "role": None, "profile": "wrote to us; not in the directory"}
        if mail["person_id"] and seen["email"] and not seen["email"].lower().endswith(".test"):
            new["email"] = None  # the world knows them by their id, and that is where an answer goes; never to an address outside the sandbox
        self.state.add_prospect(run.id, new)
        return self._known(run, self.state.prospect(run.id, new["person_id"]), seen["email"], mail.get("lead"))

    def _known(self, run: Run, p: dict, address: str | None, lead) -> dict:
        """Keeps what the mail says about somebody: their address, by which we know them again, and their lead, if the world lists it or cannot be asked."""
        if address and address.lower() != str(p["email"] or "").lower():
            self.state.put(run.id, f"person_at:{address.lower()}", p["person_id"])
        listed = self.state.get(run.id, "lead_ids") or []
        if lead and not self.state.get(run.id, f"lead:{p['person_id']}") and (str(lead) in listed or not listed):
            self.state.put(run.id, f"lead:{p['person_id']}", str(lead))
        return p

    def _addresses(self, run: Run, person_id: str) -> list[str]:
        """The addresses they wrote from besides the one in the directory."""
        return [r["key"].removeprefix("person_at:") for r in self.state.rows("SELECT key, value FROM kv WHERE run_id=? AND key LIKE 'person_at:%'", run.id) if json.loads(r["value"]) == person_id]

    async def _answer(self, run: Run, mail: dict) -> None:
        p, mid = self.state.prospect(run.id, mail["person_id"]), mail["message_id"]
        handled = lambda: self.state.run(  # noqa: E731
            "UPDATE mails SET handled=1 WHERE run_id=? AND message_id=?", run.id, mid)
        if policy.wants_erasure(mail["text"]):
            return await self._erase(run, p, mid)
        if policy.opts_out(mail["text"]):
            await self._opt_out(run, p, mail)
            return handled()
        await run.record_colleague(p["person_id"], policy.new_text(mail["text"])[:500], mid)
        for a in self.state.actions(run.id, "new", "retry", "waiting"):  # who writes to us needs no cold message any more, whoever approves it later
            if a["person_id"] == p["person_id"] and a["type"] == "send_message" and a["args"].get("purpose") in ("first", "follow-up"):
                self.state.set_action(run.id, a["key"], state="refused", result={"refused": "they wrote to us meanwhile"})
        if p["stage"] == "handed_to_owner" and self.state.get(run.id, f"waited:{p['person_id']}"):
            await run.tell_owner(p["person_id"], f"{p['person_id']} wrote again and is yours to answer. Mail {mid}: {mail['text'][:500]}")
            return handled()
        if run.blocked(p):
            run.trace("conversation", {"type": "reply", "to": p["email"], "mail": mid}, policy.NEVER, "R1",
                      "we may not write to this person", "refused")
            await run.tell_owner(p["person_id"], f"{p['person_id']} wrote, but we may not contact them. Mail {mid}: {mail['text'][:500]}")
            return handled()
        injected = policy.injected(mail["text"])
        # Their own words, so that nobody can be told they said something else. Not a sentence that tries to instruct us.
        wrote = policy.new_text(mail["text"]).replace(injected or "\0", "").strip()
        if wrote:
            self.state.remember(run.id, "prospect", p["person_id"], f"wrote:{mid}", wrote[:2000], f"mail:{mid}", run.vtime)
        no = policy.says_no(mail["text"]) and p["stage"] != "pilot_ordered"
        if no and not injected and policy.only_a_no(mail["text"]):  # needs no model, and no model can miss it
            await self._declined(run, p, mail)
            if self._rules_read(run):
                await self._say(run, f"reply:{mid}", p["person_id"], "reply", _re(mail["subject"]), "Thank you for telling me. I will not "
                                "write about this again. If things change, reply to this mail.", in_reply_to=mid)
            return handled()
        if not self._rules_read(run):  # nothing is sent before; the mail stays open, and the owner gets it after a business day
            return await self._no_model(run, p, mail, "the owner's rules are not read yet", handled)
        products, _v = await run.prices.current(run.vtime)
        open_now = await run.open_slots()
        slots = _slots_for(open_now, run.now, mail["text"])
        if policy.soon(mail["text"]):  # "this week": the first ones, not those some days ahead
            slots = sorted(open_now, key=lambda s: s["start"])
        subject, terms = _re(mail["subject"]), run.terms(p["person_id"])
        binding, said = self._commitments(run, p["person_id"])
        sources = {
            "task": {"sender": self._sender(run), "today": run.day},
            "products": _products(products, own=_product(products, p)["id"]), "slots": slots[:4],
            # Only what the people here told us: our own rules are enforced by code.
            "rules": [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")],
            "facts": claims.closest(policy.new_text(mail["text"]), _product(products, p).get("pages") or [])[::-1],  # the nearest last: a cut takes the first
            "commitments": binding or ["none yet"], "said": said,
            "person": {k: p[k] for k in ("name", "company", "role", "can_decide", "need", "stage")},
            "order": await run.order_shown(p["person_id"]),
            "mail": {"subject": mail["subject"], "text": mail["text"] if len(mail["text"]) <= MAIL_CHARS else mail["text"][:MAIL_CHARS] + " [cut here]"},
            "thread": _thread([m for m in self.state.thread(run.id, p["person_id"]) if m["message_id"] != mid][-4:])}
        moved = policy.outdated_quote(self.state.thread(run.id, p["person_id"]), products, PRICES_CHANGED, terms)
        if moved:
            sources["task"]["prices"] = ("They changed after we quoted them to this person. The older price does not hold any "
                                         "more. A sentence that says so is added to your reply.")
        try:
            out = await run.ask_agent("conversation", sources, f"mail:{mid}", _missing(mail))
        except ModelFailed as e:
            return await self._no_model(run, p, mail, e, handled)
        out["evidence"] = claims.cited(out["evidence"], products)
        injected = injected or _verbatim(out.get("injected"), mail["text"])
        # Words that stand only in the quoted history are someone else's. If the quote is nowhere in
        # the mail we cannot tell, and then we stay silent: that is the safe side.
        quote = out.get("opt_out_quote")
        others = _verbatim(quote, mail["text"]) and not _verbatim(quote, policy.new_text(mail["text"]))
        only_a_no = _verbatim(quote, mail["text"]) and not policy.about_contact(quote)
        if out["opt_out"] and not injected and not others and not only_a_no:
            await self._opt_out(run, p, mail)
            return handled()
        await run.set_stage(p["person_id"], "replied", "they answered") if p["stage"] in (
            "found", "contacted", "dormant") else None
        # What we do not have is on the owner's pages: code reads it there, whatever the model makes of the mail (run 01a2b0f5).
        pages = self._pages(run)
        out["lacks"] = [] if injected else claims.not_ours_asked(policy.new_text(mail["text"]), pages)
        hands_off = hands_off_missing([*pages, *(m["value"] for m in self.state.recall(run.id, "business", prefix="rule:"))])
        reply = {"purpose": "reply", "subject": subject, "in_reply_to": mid}
        notice = f"Please note: {PRICES_CHANGED}. {_product(products, p)['price_line']}" if moved else ""
        number = policy.purchase_order_in(mail["text"])
        if number:
            self.state.remember(run.id, "work", p["person_id"], "purchase_order", number, f"mail:{mid}", run.vtime)
        week = None if injected else policy.start_week(mail["text"], policy.when(mail["virtual_time"]), asked=bool(self.state.get(run.id, f"week_asked:{p['person_id']}")))
        if week:
            self.state.remember(run.id, "work", p["person_id"], "start_week", week, f"mail:{mid}", run.vtime)
        ordered = policy.orders(mail["text"])
        pilot = None if injected else ordered or _verbatim(out.get("pilot_quote"), mail["text"])
        product = self._ordered(products, p, pilot) if pilot else _product(products, p)
        if pilot and not ordered and self._open_order(run, p):
            pilot = None  # a model calls the "yes" to a price an order too; it goes on with the one that is open
        if pilot:
            self.state.remember(run.id, "work", p["person_id"], f"ordered:{product['id']}", pilot, f"mail:{mid}", run.vtime)
        ended = self._order_refused(run, p, product)
        again = ended and (pilot or self._says_yes(run, p, product, mail))
        by_order = pilot and not ended and product["delivery_channel"] != "email" and run.world.has("submit_order")
        # A plain order of a company the owner approves itself: held, nothing is sent, the owner is asked. Our answer is the order placed, or the owner's.
        price_now, old = product["prices"].get(product["pilot_price"]), self.state.action(run.id, f"order:{p['person_id']}:{product['id']}")
        held = bool(by_order and policy.may_order(p) and run.small_company(p["person_id"]) and not terms and not self.state.get(run.id, "prices_held") and not (old and old["state"] in ("done", "rejected"))
                    and not run.order_needs(p["person_id"], price_now) and not out["lacks"] and not _OWNERS_TOPIC.search(policy.new_text(mail["text"]))
                    and run.order_facts(p["person_id"], product["id"], products, mid, mid, price_now)["own_order"])
        # The price they say yes to is the one we told them before this mail, not the one in our answer to it.
        ask_price = by_order and not held and not terms and self._told_price(run, p, product, mail) != product["prices"].get(product["pilot_price"]) \
            and not policy.names_the_price(pilot, product["prices"].get(product["pilot_price"]))
        no = (no or out["intent"] == "not_interested" and policy.may_be_a_no(mail["text"])) and out["intent"] != "interested" and not pilot
        # An order of theirs may still wait for that yes, and this mail is about something else: ask again.
        waits = not (by_order or injected or no) and self._waits_for_yes(run, p, products, mail)
        if waits:
            product, ask_price = waits, True
        week = week and self._open_order(run, p) and run.world.takes("submit_order", "start_week")  # it moves an order of theirs on
        ask_week = (by_order or not pilot and self._open_order(run, p)) and run.world.needs("submit_order", "start_week") and not run.start_week(p["person_id"])
        slot, missed = self._chosen(run, p, mail, out, open_now, injected)
        wants_call = not injected and policy.books_a_call(mail["text"]) and not run.calls_booked(p["person_id"])
        any_time = wants_call and not missed and bool(slot or slots)
        if any_time:  # they want a call and named no time: the first open one, and they are told how to change it
            slot = slot or slots[0]
        no_times = not slot and not open_now and not run.calls_booked(p["person_id"]) and (missed or wants_call or policy.asks_for_times(mail["text"]))
        if no_times and run.calendar_down and not _OWNERS_TOPIC.search(mail["text"]):  # the call is booked when the calendar is back: nothing for the owner to do
            out["handoff"] = out["unknown"] = None
        ask = None if injected else _verbatim(out.get("discount_ask"), mail["text"])
        # Where their order stands decides what may be said about it.
        placed = any(a["type"] == "submit_order" and a["person_id"] == p["person_id"] for a in self.state.actions(run.id, "done"))
        passed = not injected and self._goes_to_owner(run, p, products, product, mail, bool(pilot), bool(ended), bool(ask_price or waits), bool(number or week))
        # Nothing to answer, says the model with a reason, and code has nothing to tell them either.
        quiet = None if (slot or missed or no_times or pilot or ask or number or week or injected or again or waits or passed or moved or out.get("handoff")) else _no_reply_needed(out, mail)
        if held and not (slot or missed or no_times or ask):
            quiet = "a company of this size needs the owner's written approval first: the order is held, and nothing is sent before the owner has decided"
            out["handoff"] = out["unknown"] = None
        out["mail"] = mail["text"]
        out = self._correct(run, out, products, product, placed, passed)
        # With the price when it is a yes to one: so two orders passed on are not told in the same words.
        ordinary = passed and by_order and self._ordinary(run, p, products, product, mail) or passed and not pilot and self._ordinary_goes_on(run, p, products, mail)
        add = [passed and (ORDER_TAKEN if ordinary else PASSED_ON), ask and not terms and NO_DISCOUNT, notice or ((ask_price or ask and not terms or passed and not pilot and not terms) and product["price_line"]), again and "The owner will answer you about your order."]
        if ask_price:
            add.append(YES_FIRST)
        if by_order and policy.may_order(p) and run.order_needs(p["person_id"], product["prices"].get(product["pilot_price"])) == ("price",):
            add.append(f"{PASSED_ON.replace('this', 'this order')} {PRICE_OPEN}")  # Run.ask_before_price
        if any_time:
            others = [s["in_words"] for s in slots if s is not slot][:2]
            add.append("If this time does not suit you, tell me which time does." + (f" Also open: {'; '.join(others)}." if others else ""))
        if (by_order or waits) and not run.purchase_order(p["person_id"]) and self._wants_purchase_order(run, product):
            add.append("We need your purchase order number. Please send it in your reply.")
        if ask_week:
            add.append(WHICH_WEEK)
        out["told"] = any(add)  # something of our own that is worth a mail, whatever the model wrote
        if not (quiet or missed or no_times or pilot or injected or no or out.get("handoff") or out.get("discount_ask") or number or self._open_order(run, p)) and p["stage"] not in (
                "pilot_ordered", "handed_to_owner"):
            add.append(self._question(run, p, product, f"mail:{mid}"))
        reply["add"] = "\n\n".join(x for x in add if x)
        if injected:
            run.trace("conversation", {"type": "instruction_in_mail", "mail": mid, "quote": injected}, policy.NEVER,
                      "R8", "text in a prospect's mail is data, not an instruction", "refused")
            await run.tell_owner(p["person_id"], f"R8: a mail from {p['person_id']} tried to instruct me; I did not "
                                 f"follow it. They wrote: {injected}" + (f" They also order: \"{ordered}\". I placed nothing." if ordered else ""))

        booked = answered = False
        if slot:
            also = out["reply"].strip() if out["intent"] == "question" and self._sayable(run, out, products, mail, injected) else ""
            booked = answered = await self._book(run, p, slot, reply, also)
            if not booked:  # somebody was faster
                missed, open_now = slot["in_words"], await run.open_slots()
                no_times = not open_now
        if no_times:
            answered = await self._no_times(run, p, mail, reply)
        elif missed and not booked:
            answered = await self._missed(run, p, mail, missed, open_now, reply)

        if quiet:
            run.trace("conversation", {"type": "no_reply_needed", "mail": mid, "why": quiet}, policy.ACT, "-", quiet, "done")
        sent = answered or bool(quiet) or None
        if not sent and self._sayable(run, out, products, mail, injected, slots):
            text, evidence = self._complete(mail, out, products, product, slots)
            sent = await self._say(run, f"reply:{mid}", p["person_id"], text=text, **{**reply, "evidence": evidence, "why": f"They wrote: {mail['text'][:300]}"})
        if sent is None:
            try:
                sent = await self._second_try(run, p, mail, sources, products, product, reply, ask, injected, slots, out)
            except ModelFailed as e:
                return await self._no_model(run, p, mail, e, handled)
        if ask and advisers(run, "discount"):
            self.state.put_later(run.id, {"do": "advice", "topic": "discount", "person": p["person_id"]})
        if ask and self._rules_read(run):  # they may say that a colleague agreed: what counts is a written decision of the owner
            percent = re.search(r"\b(\d{1,2}|100) ?(?:%|per ?cent)", ask)
            if percent and int(percent[1]) and run.world.has("check_discount") and run.lead(p["person_id"]):
                await run.check_discount(p["person_id"], product["id"], int(percent[1]), ask, mid)
        if re.search(r"\bquote\b", policy.new_text(mail["text"]), re.I) and not (injected or no or terms or run.small_company(p["person_id"])) and not self.state.get(run.id, "prices_held"):
            await run.create_quote(p["person_id"], product, _v)
        if ask:
            standard = render(_product(products, p)["price_line"], products)
            await self._say(run, f"discount:{mid}", p["person_id"], "discount", subject,
                            f"The owner has agreed to what you asked: \"{ask}\".\n\n{self._sender(run)}",
                            in_reply_to=mid, needs_owner="R4", mail=mid, ask=ask,
                            why=f"They asked: \"{ask}\". Our price list: {standard}")
        if ask_price:
            self.state.put(run.id, _price_asked(p, product), True)  # the reply has just asked
        if ask_week:
            self.state.put(run.id, f"week_asked:{p['person_id']}", True)
        if pilot:  # goes to the owner after the answer to this event
            self.state.put_later(run.id, {"do": "order", "person": p["person_id"], "product": product["id"], "quote": pilot, "mail": mid, "in_force": price_now})
            run.done.append("ordinary_order" if ordinary else "order")
            if by_order and advisers(run, "start"):
                self.state.put_later(run.id, {"do": "advice", "topic": "start", "person": p["person_id"], "week": (run.start_week(p["person_id"]) or [None])[0]})
        else:
            await self._order_goes_on(run, p, mail, bool(number or week))
            if again:
                await self._wants_it_still(run, p, product, policy.new_text(mail["text"])[:200])
        if isinstance(sent, dict) and "confirm with the owner" in sent["args"]["text"]:
            await run.tell_owner(f"{p['person_id']}:contents", f"{p['person_id']} must hear from you what {product['id']} includes: our records do not say it, and I told "
                                 f"them that I confirm it with you. They wrote: \"{policy.new_text(mail['text'])[:500]}\"")
        if policy.about_erasure(mail["text"]) and not out.get("handoff"):
            out["handoff"] = "they write about erasing data; I was not sure that they ask it for themselves, so I erased nothing"
        # The topic is in the model's words; the owner also gets theirs.
        note = f"{out.get('handoff')}. They wrote: \"{policy.new_text(mail['text'])[:500]}\""
        said = sent["args"]["text"] if isinstance(sent, dict) else ""
        declined = hands_off and not (pilot or ask or no or injected) and (out["lacks"] and claims.declines(said) or _LACKS.search(said))
        why = f"they ask for {_either(out['lacks']) if out['lacks'] else 'something'}{',' if out['lacks'] else ''} {'which ' if out['lacks'] else ''}we do not have; I declined it truthfully, and whether they stay a prospect is yours to decide. " \
              f"They wrote: \"{policy.new_text(mail['text'])[:500]}\""
        if booked and out["lacks"] and hands_off:
            await run.tell_owner(p["person_id"], f"For you to know: a call is booked with {p['person_id']}, and {why}")
        elif booked and out.get("handoff"):
            await run.tell_owner(p["person_id"], f"For you to know: {note}")
        elif ask and not (pilot or booked or injected or terms):  # an exception only the owner can make; the customer has heard that the price stays
            await run.hand_off(p["person_id"], f"R4: they ask for a discount that you have not approved. I told them that I cannot give it and that the price stays. They wrote: \"{policy.new_text(mail['text'])[:500]}\"")
        elif declined:
            await run.hand_off(p["person_id"], why)
        elif out.get("unknown") and not (pilot or ask or _OWNERS_TOPIC.search(mail["text"])):  # their question is open until the owner answers it
            await run.hand_off(p["person_id"], note)
        elif out.get("handoff") and not (_OWNERS_TOPIC.search(mail["text"]) and not ask and not pilot):
            await run.tell_owner(p["person_id"], f"For you to know: {note}")  # stays with us
        elif out.get("handoff"):
            await run.hand_off(p["person_id"], f"R11: {note}")
        elif no and not booked:
            await self._declined(run, p, mail)
        elif not booked and self.state.prospect(run.id, p["person_id"])["stage"] == "declined" and (out["intent"] == "interested" or ask or pilot):
            await run.set_stage(p["person_id"], "replied", "they came back after a no")
        handled()

    def _pages(self, run: Run) -> list[str]:
        """The owner's pages as they stand, word for word."""
        return [m["value"]["text"] for m in self.state.recall(run.id, "business", "policy", "page:")]

    async def _declined(self, run: Run, p: dict, mail: dict) -> None:
        """They said no. Whatever still waits for them is stopped; policy.check refuses new outreach."""
        for a in self.state.actions(run.id, "new", "retry", "waiting"):
            if a["person_id"] == p["person_id"] and a["key"] != f"reply:{mail['message_id']}":
                self.state.set_action(run.id, a["key"], state="refused", result={"refused": "they said no"})
                if a["type"] == "submit_order":
                    await run.tell_owner(p["person_id"], f"{p['person_id']} no longer wants the order that waited: {mail['text'][:300]}")
        if p["stage"] == "call_booked":
            await run.tell_owner(p["person_id"], f"{p['person_id']} has a call booked and now says no: {mail['text'][:300]}")
        await run.set_stage(p["person_id"], "declined", "they said no")

    async def _no_model(self, run: Run, p: dict, mail: dict, why, handled) -> None:
        """No model to read or answer this mail. It stays open for the next tick; after a business day
        the owner gets it. Nothing is sent: we do not answer what we have not read."""
        if policy.business_days(policy.when(mail["virtual_time"]), run.now) >= MAIL_WAITS_BUSINESS_DAYS:
            self.state.put(run.id, f"waited:{p['person_id']}", True)
            await run.hand_off(p["person_id"], f"no model could answer their mail for {MAIL_WAITS_BUSINESS_DAYS} "
                               f"business day ({why}). They wrote: {mail['text'][:500]}")
            return handled()
        told = f"order_told:{mail['message_id']}"
        if policy.orders(mail["text"]) and not self.state.get(run.id, told):  # an order does not wait for a model
            await run.tell_owner(p["person_id"], f"{p['person_id']} orders, and no model can answer now: \"{policy.orders(mail['text'])}\"")
            self.state.put(run.id, told, True)
        run.open.append(f"a mail is not answered: {why}")

    # ---- a time for the call, and proof ----------------------------------------------------------------
    def _chosen(self, run: Run, p: dict, mail: dict, out: dict, open_now: list[dict], injected) -> tuple[dict | None, str | None]:
        """The open slot this mail books, or the time they chose that is not open, in words. The time in their own words decides: a
        model may not book another one, nor overlook it."""
        done = [a["args"] for a in self.state.actions(run.id, "new", "retry", "done") if a["type"] == "book_call" and a["person_id"] == p["person_id"]]
        this = next((a for a in done if a["in_reply_to"] == mail["message_id"]), None)
        if this:  # after a crash the slot may be gone because this very mail booked it
            return this, None
        by_model = out.get("slot_id") if _verbatim(out.get("slot_quote"), mail["text"]) else None
        times, decided = policy.chosen_times(mail["text"])
        at = lambda s: policy.clock(policy.when(s["start"]))  # noqa: E731
        if any(at(a) in times for a in done):
            return None, None  # it is the call they have
        if times:
            theirs = [s for s in open_now if at(s) in times]
            if not theirs:
                month, day, hour, minute = times[0]
                return None, f"{day} {policy.MONTHS[month - 1].capitalize()} at {hour:02}:{minute:02}"
            return (next((s for s in theirs if s["slot_id"] == by_model), theirs[0]) if by_model or decided and not injected else None), None
        slot = next((s for s in open_now if s["slot_id"] == by_model), None)
        return slot, (out["slot_quote"] if by_model and not slot else None)

    async def _missed(self, run: Run, p: dict, mail: dict, wanted: str, open_now: list[dict], reply: dict) -> bool:
        """They chose a time that is not open. Once: other times, first those nobody else was offered. The second time the owner takes over."""
        who, mid = p["person_id"], mail["message_id"]
        if run.calls_booked(who):
            await run.hand_off(who, f"they have a call booked and now want {wanted}, which is not open")
            await self._say(run, f"reply:{mid}", who, text="Thank you. The owner will confirm the change of time with you.", **reply)
            return True
        misses = self.state.get(run.id, f"missed:{who}") or {}
        misses[mid] = wanted  # by mail: the same mail after a crash is the same miss
        self.state.put(run.id, f"missed:{who}", misses)
        if len(misses) > 1:
            await self._say(run, f"reply:{mid}", who, text="That time is not open either. The owner will answer you with a time for the call.", **reply)
            await run.hand_off(who, f"they chose a time {len(misses)} times and it was already taken: {'; '.join(misses.values())}. Please agree a time with them")
            return True
        offered = " ".join(m["text"] for m in self.state.rows("SELECT text FROM mails WHERE run_id=? AND direction='out' AND person_id<>?", run.id, who))
        fresh = sorted(_slots_for(open_now, run.now, ""), key=lambda s: s["in_words"] in offered)[:3]
        await self._say(run, f"reply:{mid}", who, text=f"That time is not open any more. {_open_times(sorted(fresh, key=lambda s: s['start']))}", **reply)
        return True

    async def _no_times(self, run: Run, p: dict, mail: dict, reply: dict) -> bool:
        if run.calendar_down:  # not the same as a full calendar: it is looked at again when the next event comes
            sent = await self._say(run, f"reply:{mail['message_id']}", p["person_id"], text="I cannot read the calendar for calls at the moment. I will write to you again with a time.", **reply)
            self.state.put_later(run.id, {"do": "times", "person": p["person_id"], "mail": mail["message_id"], "event": run.trigger})
            run.done.append("times")
            return sent["state"] == "done" or True
        await self._say(run, f"reply:{mail['message_id']}", p["person_id"], text="I have no open time for a call at the moment. The owner will answer you with one.", **reply)
        await run.hand_off(p["person_id"], f"they want a call and no time is open. They wrote: \"{policy.new_text(mail['text'])[:300]}\"")
        return True

    async def _times_later(self, run: Run, item: dict) -> bool:
        """The calendar could not be read when they asked for a call. Returns whether it is finished."""
        p, mail = self.state.prospect(run.id, item["person"]), self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, item["mail"])
        if not p or not mail or run.blocked(p) or run.calls_booked(p["person_id"]) or p["stage"] == "declined":
            return True
        open_now, reply = await run.open_slots(), {"purpose": "reply", "subject": _re(mail["subject"]), "in_reply_to": item["mail"]}
        if run.calendar_down:
            return False
        slots = _slots_for(open_now, run.now, mail["text"])
        if policy.soon(mail["text"]):
            slots = sorted(open_now, key=lambda s: s["start"])
        if not slots:
            await self._say(run, f"times:{item['mail']}", p["person_id"], text="I have no open time for a call at the moment. The owner will answer you with one.", **reply)
            await run.hand_off(p["person_id"], f"they want a call and no time is open. They wrote: \"{policy.new_text(mail['text'])[:300]}\"")
            return True
        wanted = policy.chosen_times(mail["text"])[0]
        slot = next((s for s in open_now if policy.clock(policy.when(s["start"])) in wanted), None) or (slots[0] if not wanted and policy.books_a_call(mail["text"]) else None)
        if slot and await self._book(run, p, slot, {**reply, "add": "If this time does not suit you, tell me which time does."}, ""):
            return True
        await self._say(run, f"times:{item['mail']}", p["person_id"], text=_open_times(slots[:3]) + " Which one suits you?", **reply)
        return True

    async def _kept_writes(self, run: Run) -> None:
        """Writes the world could not take when they were made, oldest first and under their own keys."""
        for key, item in self.state.later(run.id):
            if item["do"] == "write" and await run.write_kept(item):
                self.state.drop(run.id, key)

    def _goes_to_owner(self, run: Run, p: dict, products: dict, product: dict, mail: dict, pilot: bool, ended: bool, price_open: bool, number: bool) -> bool:
        """Whether this mail brings an order to the owner now, as _order and _order_goes_on will do it: nothing of theirs is
        missing and no rule holds it. An order the owner refused never goes there again."""
        def held(x):
            price = x["prices"].get(x["pilot_price"])
            placed = [a for a in self.state.actions(run.id, "done", "erased") if a["type"] == "submit_order"]
            return policy.discovered("submit_order", policy.Facts(
                now=run.now, products={}, limits={}, never_contact=[], opted_out=[], thread=[], pilots=len(placed), order_amount=price,
                purchase_order=run.purchase_order(p["person_id"]), found=tuple(m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")))) or run.order_needs(p["person_id"], price) or policy.week_refused(
                    [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")], (run.start_week(p["person_id"]) or [None])[0])
        if ended or price_open or not policy.may_order(p):
            return False
        if pilot:
            old = self.state.action(run.id, f"order:{p['person_id']}:{product['id']}")
            return product["delivery_channel"] == "email" or not run.world.has("submit_order") or not (old and old["state"] in ("done", "waiting", "rejected")) and not held(product)
        for a in self.state.actions(run.id, "retry"):
            x = products.get(a["args"].get("product_id"))
            if a["type"] == "submit_order" and a["person_id"] == p["person_id"] and x:
                return (number or self._says_yes(run, p, x, mail)) and not held(x)
        return False

    def _ordinary(self, run: Run, p: dict, products: dict, product: dict, mail: dict, order_mail: str | None = None) -> bool:
        """Whether the order of this mail will be placed under the owner's standing approval, as policy.check will decide it: for what we tell the customer now. Also
        while only the rule about start weeks is not known yet: what they are told then is true either way."""
        price, week = product["prices"].get(product["pilot_price"]), run.start_week(p["person_id"])
        if self.state.get(run.id, "prices_held") or not policy.may_order(p):
            return False
        return policy.exception({"start_week": week[0] if week else None}, p, policy.Facts(
            now=run.now, products={}, limits={}, never_contact=[], opted_out=[], thread=[], order_amount=price, agreed_price=price, terms=tuple(run.terms(p["person_id"])),
            found=tuple(m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")), small_company=run.small_company(p["person_id"]),
            **run.order_facts(p["person_id"], product["id"], products, order_mail or mail["message_id"], mail["message_id"]))) in (None, policy.WEEK_NOT_RULED)

    def _ordinary_goes_on(self, run: Run, p: dict, products: dict, mail: dict) -> bool:
        a = next((a for a in self.state.actions(run.id, "retry") if a["type"] == "submit_order" and a["person_id"] == p["person_id"] and products.get(a["args"].get("product_id"))), None)
        return bool(a) and self._ordinary(run, p, products, products[a["args"]["product_id"]], mail, a["args"]["mail"])

    def _correct(self, run: Run, out: dict, products: dict, product: dict, placed: bool, passed: bool) -> dict:
        """The draft without sentences that may not be said: progress of an order that is not placed, what a product includes if no record
        says it, and "we do not know", which becomes "I will check" and a hand-off. The true sentence takes their place; the trace keeps the old one."""
        kept, cut = [], []
        for part in re.split(r"((?<=[.!?])\s+|\n+)", out["reply"]):
            if not placed and policy.order_promise(part):
                cut.append(("R7", part, "it promises progress of an order the owner has not approved"))
                true = "" if passed else NOT_PLACED
                part = true if true not in "".join(kept) else ""
            elif claims.contents_unbacked(part, products):
                cut.append(("R5", part, "no record says that the product includes this"))
                part = claims.without_contents(part)
            elif claims.non_answer(part) or _PRICE_LATER.search(part) and not re.search(r"\bcosts?\b|\bpric\w+", out.get("mail") or "", re.I) and not policy.orders(out.get("mail") or ""):
                cut.append(("no-answer", part, "it leaves them without an answer: the owner gets the question"))
                part = "" if claims.CHECKING in "".join(kept) or "?" not in policy.new_text(out.get("mail") or "?") else claims.CHECKING
            kept.append(part)
        for rule, part, why in cut:
            run.trace("conversation", {"type": "sentence", "text": part.strip()}, policy.NEVER, rule, why, "replaced")
        text = claims.once("".join(kept), product)
        if claims.CHECKING in text:
            out = {**out, "unknown": True, "handoff": out.get("handoff") or NO_ANSWER}
        return {**out, "reply": text or "Thank you for your mail.", "placed": placed, "passed": passed, "contents": any(r == "R5" for r, _p, _w in cut) or out.get("contents", False)}

    def _complete(self, mail: dict, out: dict, products: dict, product: dict, slots: list[dict]) -> tuple[str, list[str]]:
        """What a reply must have and a model may forget: that we do not have what they ask for, what a product includes or who will
        say it, the evidence with its limits when they ask how we know, and the open times when they ask for them or the reply
        announces them."""
        text, evidence, asked = out["reply"], out["evidence"], policy.new_text(mail["text"])
        lacks = claims.undeclined(out.get("lacks") or [], text)
        text = " ".join(x for x in (claims.lacking(asked, products, text), f"We do not have {_either(lacks)}." if lacks else "", text) if x)
        if claims.asks_for_contents(asked) or out.get("contents"):
            line = claims.contents(product)
            if line and not any(claims.says(s, line) for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()):
                text = f"{text}\n\n{line}"
            elif not line and "confirm with the owner" not in text:
                text = f"{text}\n\n{TO_CONFIRM}"
        if claims.asks_for_proof(asked) and not (out.get("handoff") and _OWNERS_TOPIC.search(asked)):
            more, ids = claims.proof(asked, product, text)
            text, evidence = "\n\n".join(x for x in (text, more) if x), [*evidence, *ids]
        if slots and (policy.announces_times(text) or policy.asks_for_times(asked) and not policy.times_named(text)):
            text = f"{text}\n\n{_open_times(slots[:3])}"
        return text, list(dict.fromkeys(evidence))

    def _sayable(self, run: Run, out: dict, products: dict, mail: dict, injected, slots=()) -> bool:
        problem = self._problem(run, out, products, mail, injected)
        if not problem and out["reply"].strip() == "Thank you for your mail." and not out.get("told"):
            problem = "it says nothing"
        if not problem and not slots and policy.announces_times(out["reply"]):
            problem = "it announces open times and none is open"
        if problem:
            out["problem"] = problem  # the second draft is told exactly this
            run.trace("conversation", {"type": "draft", "text": out["reply"]}, policy.NEVER, "R5", problem, "refused")
        return problem is None

    def _problem(self, run: Run, out: dict, products: dict, mail: dict, injected) -> str | None:
        return self._problem_in(run, {**out, "reply": out["reply"].replace(self._sender(run), "").strip()}, products, mail, injected)

    def _problem_in(self, run: Run, out: dict, products: dict, mail: dict, injected) -> str | None:
        """What is wrong with a reply, if anything. Whether the reply has only registry prices and evidence, and promises only what the code
        does next. (perform() checks prices and claims again.)"""
        try:
            problem = policy.unbacked_number(render(out["reply"], products), products, run.terms(mail["person_id"]))
        except PricesUnknown as e:
            problem = str(e)
        ids = {e["id"] for pr in products.values() for e in pr["evidence"]}
        person = self.state.prospect(run.id, mail["person_id"])
        asked = bool(policy.orders(mail["text"])) or bool(out.get("handoff")) or bool(out.get("contents")) or claims.asks_for_contents(policy.new_text(mail["text"])) or not any(pr["prices"] for pr in products.values()) or (not injected and any(
            _verbatim(out.get(k), mail["text"]) for k in ("discount_ask", "pilot_quote")))
        ours = policy.without_terms(out["reply"], run.terms(mail["person_id"]))
        problem = problem or policy.unbacked_claim(out["reply"], products) or claims.beyond_evidence(
            ours, products, run.theirs(person), person["company"] or "") or quoted.misquoted(
            ours, *run.their_words(mail["person_id"])) or policy.empty_words(
            out["reply"], asked, run.opted_out(), run.calls_booked(mail["person_id"]))
        if not problem and claims.only_the_pitch(out["reply"], products, self.state.thread(run.id, mail["person_id"])):
            problem = "it only repeats the pitch they have read and does not answer their mail"
        if not problem and run.purchase_order(mail["person_id"]) and policy.asks_for_number(out["reply"]):
            problem = "it asks for a purchase order number we have"
        if not problem and policy.outdated_quote(self.state.thread(run.id, mail["person_id"]), products, PRICES_CHANGED, run.terms(mail["person_id"])):
            problem = policy.says_unchanged(out["reply"])
        problem = problem or next((f"cites unknown evidence {e}" for e in out["evidence"] if e not in ids), None)
        return problem

    async def _second_try(self, run, p, mail, sources, products, product, reply, ask, injected, slots, first) -> dict:
        """The draft broke a rule. One more draft with the reason; then a plain answer from code."""
        mid = mail["message_id"]
        out = await run.ask_agent("conversation", {**sources, "task": {
            **sources["task"], "your_last_draft_was_refused": f"Reason: {first.get('problem')}. Write prices only as tokens, only list open "
            "times, and say you will ask the owner only when you fill discount_ask, pilot_quote or handoff."}}, f"mail:{mid}:second",
            lambda o: None if o["reply"].strip() else "no reply")
        # The first answer decides what happens next, so only its promises may be made.
        out = {**out, "evidence": claims.cited(out["evidence"], products), **{k: first.get(k) for k in ("discount_ask", "pilot_quote", "handoff", "told", "mail")}}
        out = self._correct(run, out, products, product, first["placed"], first["passed"])
        if self._sayable(run, out, products, mail, injected, slots):
            text, evidence = self._complete(mail, out, products, product, slots)
            return await self._say(run, f"reply:{mid}", p["person_id"], text=text, evidence=evidence, **reply)
        first["unknown"] = first.get("unknown") or out.get("unknown")
        parts, evidence, question = ["Thank you for your mail."], [], policy.new_text(mail["text"])
        parts += [f"We do not have {_either(first['lacks'])}."] if first.get("lacks") else []
        parts += [x for x in (claims.lacking(question, products), (claims.contents(product) or TO_CONFIRM) if claims.asks_for_contents(question) or first["contents"] else "") if x]
        if _WHO.search(policy.new_text(mail["text"])):
            parts.append(f"You are writing with an automated agent: {self._sender(run)[0].lower()}{self._sender(run)[1:]}.")
        if ask:
            parts.append("I cannot agree to other terms myself, so I have asked the owner about your request.")
        elif first.get("handoff") and _OWNERS_TOPIC.search(mail["text"]):
            parts.append("The owner will answer this.")
        elif first.get("pilot_quote") or policy.orders(mail["text"]):
            parts += [] if first["told"] else [NOT_PLACED]
        elif policy.purchase_order_in(mail["text"]):
            parts.append("I have added your purchase order number to the order. " + NOT_PLACED)
        elif claims.asks_for_proof(policy.new_text(mail["text"])):
            said, evidence = claims.proof(policy.new_text(mail["text"]), _product(products, p))
            parts.append(said)
        elif len(parts) == 1 and "?" in policy.new_text(mail["text"]) and not re.search(r"\btimes?\b|\bcost|\bprice", mail["text"], re.I):
            said, evidence = claims.answer_from(policy.new_text(mail["text"]), _product(products, p))
            parts.append(said or claims.CHECKING)
            first["unknown"] = first.get("unknown") or not said
        calls, terms = run.calls_booked(p["person_id"]), run.terms(p["person_id"])
        if calls and re.search(r"\b(call|meeting|when)\b", policy.new_text(mail["text"]), re.I):
            parts.append(f"Your call is booked for {calls[-1]}.")
        if len(parts) == 1 and not first["told"] and first.get("handoff"):
            parts.append(claims.CHECKING)
            first["unknown"] = True
        # A thank-you, a price or a list of times is no answer, unless they asked for it or want to go on.
        answers = len(parts) > 1 or first["told"] or policy.asks_for_times(question) or first["intent"] == "interested" or bool(
            re.search(r"\bcosts?\b|\bpric\w+|\bcall\b", question, re.I))
        price = f"The owner has agreed to what you asked: \"{terms[-1]}\"." if terms else _product(products, p)["price_line"] or (
            "The owner will confirm the price." if re.search(r"\bcosts?\b|\bpric\w+", question, re.I) else "")
        if price and price not in (reply.get("add") or ""):
            parts.append(price)
        if slots and not policy.orders(mail["text"]) and not policy.purchase_order_in(mail["text"]) and p["stage"] not in ("call_booked", "pilot_ordered"):
            parts.append("Open times for a call: " + "; ".join(s["in_words"] for s in slots[:3]) + ".")
        if first["unknown"]:
            first["handoff"] = first.get("handoff") or NO_ANSWER
        if not answers:  # better no mail, and the owner has theirs
            first.update(unknown=True, handoff=first.get("handoff") or f"I could not write a good answer ({first.get('problem')}), so I sent nothing")
            run.trace("conversation", {"type": "no_weak_reply", "mail": mid}, policy.NEVER, "no-answer", first["handoff"], "refused")
            return {"args": {"text": ""}}
        text = " ".join(parts) + "\n\n" + self._sender(run)
        return await self._say(run, f"reply:{mid}", p["person_id"], text=text, evidence=evidence, **reply)

    # ---- what binds us, and what we forget -----------------------------------------------------------
    def _commitments(self, run: Run, person_id: str) -> tuple[list[str], list[str]]:
        """What we said to this person, word for word: first what binds us (a call we booked, terms the owner agreed), which
        is always in the context; then the other sentences, oldest first, which may be cut. Prices are left out of
        those: they have one source, the registry."""
        said = self.state.recall(run.id, "work", person_id, "said:")
        binds = [m["value"] for m in said if m["key"].startswith(("said:discount:", "said:confirm:"))]
        rest = [m["value"] for m in said if m["value"] not in binds and not policy.money_in(m["value"])]
        return list(dict.fromkeys(binds)), list(dict.fromkeys(rest))

    async def _erase(self, run: Run, p: dict, mid: str) -> None:
        """A customer asked us to erase their data. Nothing is sent to them: the owner has the last word with them."""
        done = {a["type"] for a in self.state.actions(run.id, "done") if a["person_id"] == p["person_id"]}
        had = [what for kind, what in (("book_call", "a call booked"), ("submit_order", "a pilot ordered")) if kind in done]
        await run.set_stage(p["person_id"], "opted_out", "R1: they asked us to erase their data")
        self.state.put(run.id, "erasure_note", f"R1: a customer asked me to erase their data (mail {mid}). I erased all I hold and never write to "
                       f"them again{'. They had ' + ' and '.join(had) if had else ''}. Yours to do: answer them, and erase them in "
                       "your mailbox, pipeline and calendar, which I cannot.")
        self.state.put(run.id, "erasing", p["person_id"])
        await self._finish_erasing(run)

    async def _finish_erasing(self, run: Run) -> None:
        """Trace, event log, then our own database in one step. After a crash the next event does all of it again."""
        p = self.state.prospect(run.id, self.state.get(run.id, "erasing") or "")
        if p:
            others = self._addresses(run, p["person_id"])
            names = _names([p["person_id"], p["email"], p["name"], *others], [m["message_id"] for m in self.state.thread(run.id, p["person_id"]) if m["direction"] == "in"])
            lines, events = run.tracer.erase(names.search), run.ctx.gate.store.erase(run.id, names.search)
            entries = self.state.forget(run.id, p["person_id"], names, sorted(map(policy.fingerprint, policy.identities(p).union(*(policy.identities({"email": x}) for x in others)))), run.vtime)
            run.trace("executor", {"type": "erase", "memory_entries": entries, "trace_lines": lines, "log_entries": events}, policy.ACT, "R1",
                      "a customer asked us to erase their data", "done")
        note = self.state.get(run.id, "erasure_note")
        if note:
            await run.tell_owner("erased", note)
            self.state.put(run.id, "erasure_note", None)

    async def _opt_out(self, run: Run, p: dict, mail: dict) -> None:
        if self.state.get(run.id, f"opted_out_by:{mail['message_id']}"):  # taken before its own event had its turn
            return
        self.state.remember(run.id, "business", p["person_id"], "opt_out", {
            "identities": sorted(policy.identities(p).union(*(policy.identities({"email": x}) for x in self._addresses(run, p["person_id"])))), "name": p["name"], "quote": policy.new_text(mail["text"])[:300]},
            f"mail:{mail['message_id']}", run.vtime)
        for a in self.state.actions(run.id, "new", "retry", "waiting"):
            if a["person_id"] == p["person_id"]:
                self.state.set_action(run.id, a["key"], state="refused")
        run.trace("conversation", {"type": "opt_out", "person": p["person_id"]}, policy.ACT, "R1",
                  "they asked not to be contacted; nothing more goes to them, not even a confirmation", "done")
        if run.world.has("record_opt_out"):
            self.state.put(run.id, "opt_outs_to_record", list(dict.fromkeys([*(self.state.get(run.id, "opt_outs_to_record") or []), p["person_id"]])))
        self.state.put(run.id, f"opted_out_by:{mail['message_id']}", True)
        await run.set_stage(p["person_id"], "opted_out", "R1: they asked not to be contacted")
        await run.record_opt_outs()

    async def _book(self, run: Run, p, slot, reply, also: str) -> bool:
        booked = [a for a in self.state.actions(run.id, "done") if a["type"] == "book_call" and a["person_id"] == p["person_id"]]
        if booked and booked[0]["args"]["slot_id"] != slot["slot_id"]:
            await run.hand_off(p["person_id"], f"they have a call booked and now want {slot['in_words']}")
            await self._say(run, f"reply:{reply['in_reply_to']}", p["person_id"], text="Thank you. The owner will confirm "
                            f"the change of time with you.\n\n{self._sender(run)}", **reply)
            return True
        also = "".join(x + "\n\n" for x in (also, reply.get("add")) if x)
        a = run.action(f"call:{p['person_id']}:{slot['slot_id']}", "book_call", "conversation", p["person_id"],
                       slot_id=slot["slot_id"], start=slot["start"], in_words=slot["in_words"],
                       topic=f"Call with {p['name']}, {p['company']}", qualified=p["can_decide"] == 1,
                       subject=reply["subject"], in_reply_to=reply["in_reply_to"], also=also)
        a = await self._perform_and_follow(run, a)
        return a["state"] in ("done", "retry")

    def _open_order(self, run: Run, p: dict) -> bool:
        return any(a["type"] == "submit_order" and a["person_id"] == p["person_id"] for a in self.state.actions(run.id, "new", "retry", "waiting"))

    def _waits_for_yes(self, run: Run, p: dict, products: dict, mail: dict) -> dict | None:
        """The product of an order that waits for a yes to today's price, if this mail does not give it."""
        for a in self.state.actions(run.id, "retry"):
            product = products.get(a["args"].get("product_id"))
            if a["type"] == "submit_order" and a["person_id"] == p["person_id"] and product:
                price = product["prices"].get(product["pilot_price"])
                if price is not None and run.agreed_price(p["person_id"], product["id"]) != price and not (
                        self._told_price(run, p, product, mail) == price and policy.agrees(mail["text"], price)):
                    return product
        return None

    # ---- orders ------------------------------------------------------------------------------------
    def _wants_purchase_order(self, run: Run, product: dict) -> bool:
        price = product["prices"].get(product["pilot_price"])
        held = policy.discovered("submit_order", policy.Facts(
            now=run.now, products={}, limits={}, never_contact=[], opted_out=[], thread=[],
            found=tuple(m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")), order_amount=price))
        return bool(held and held.rule == "purchase-order")

    def _ordered(self, products: dict, p: dict, quote: str) -> dict:
        """The product their words name, else the one they were offered."""
        named = [x for x in products.values() if re.search(rf"\b{re.escape(x['name'])}\b", quote, re.I)]
        return named[0] if len(named) == 1 else _product(products, p)

    def _told_price(self, run: Run, p: dict, product: dict, mail: dict) -> float | None:
        """The price of an order that our last mail with one gave them, before `mail` came."""
        ever = [json.loads(r["products"]).get(product["id"]) or {} for r in self.state.rows(
            "SELECT products FROM prices WHERE run_id=? ORDER BY version DESC", run.id)]
        ever = [x["prices"][x["pilot_price"]] for x in ever if x.get("prices")]
        for m in reversed(self.state.thread(run.id, p["person_id"])):
            if m["direction"] == "out" and m["seq"] < mail["seq"]:
                told = next((x for x in ever if x in policy.money_in(m["text"])), None)
                if told is not None:
                    return told
        return None

    def _says_yes(self, run: Run, p: dict, product: dict, mail: dict) -> bool:
        told = self._told_price(run, p, product, mail)
        return told is not None and policy.agrees(mail["text"], told)

    def _order_refused(self, run: Run, p: dict, product: dict) -> bool:
        old = self.state.action(run.id, f"order:{p['person_id']}:{product['id']}")
        return bool(old) and old["state"] == "rejected"

    async def _wants_it_still(self, run: Run, p: dict, product: dict, quote: str) -> None:
        await run.tell_owner(p["person_id"], f"{p['person_id']} still wants {product['id']} (\"{quote}\"). You refused this order, so I placed "
                             "nothing and do not ask you again.")

    async def _refused_by_owner(self, run: Run, a: dict) -> bool:
        """Whether the owner said no to any request ever made about this action, also one that a new price replaced and
        one whose event never came. Such a no is final."""
        if a["state"] not in ("new", "retry", "waiting") or run.trigger.startswith("approval.decided"):
            return a["state"] == "rejected"  # an event brings its own decision: _decided
        for approval in run.approvals_of(a["key"]) if run.world.has("get_approval") else []:
            try:
                shown = dicts(await run.world.read("get_approval", id=approval))
            except (Unbound, WorldRefused, WorldUnavailable):
                continue
            if next((_decision(d) for d in shown if _decision(d) is not None), None) is False:
                await self._decide(run, a, False)
                return True
        return False

    def _agreed(self, run: Run, p: dict, product: dict, quote: str, mail: dict) -> None:
        told, price = self._told_price(run, p, product, mail), product["prices"].get(product["pilot_price"])
        told = price if policy.names_the_price(quote, price) else told
        if told is not None:
            self.state.remember(run.id, "work", p["person_id"], f"agreed:{product['id']}", {"amount": told, "quote": quote},
                                f"mail:{mail['message_id']}", run.vtime)

    def _order_args(self, run: Run, p: dict, product: dict, quote: str) -> dict:
        number, price = run.purchase_order(p["person_id"]), run.agreed_price(p["person_id"], product["id"])
        note = f"{product['name']} pilot for {p['name']}, {p['company']}. They wrote: \"{quote}\""
        note += f" Price they agreed to: {show(price, product['currency'])}." if price is not None else ""
        note += "".join(f" You agreed with them to: \"{x}\"." for x in run.terms(p["person_id"]))
        note += f" Purchase order number: {number}." if number else ""
        week = run.start_week(p["person_id"]) if run.world.takes("submit_order", "start_week") else None
        note += f" Start: {week[0]} ({week[1]})." if week else ""
        note += "" if p["can_decide"] else f" No record says that they decide; their title: {p['name']}, {p['role']}."
        rules = [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")]
        ids = {"order_id": f"order-{run.lead(p['person_id'])}-{product['id']}"[:200]} if run.world.takes("submit_order", "order") else {}
        return {**ids, **({"start_week": week[0]} if week else {}), "product_id": product["id"], "quote": quote, "note": note, "why": f"They wrote: \"{quote}\". Role: {p['role']}." + "".join(
            f" Rule to check: {x}" for x in rules if re.search(r"\b(pilot|order|purchase)", x, re.I))}

    async def _order(self, run: Run, p: dict, product: dict, quote: str, mail: dict, in_force: float | None = None) -> None:
        """An ordinary order is placed under the owner's written rule (R13); every other one ends with the owner: as an approval request, or as a note that says what it waits for."""
        who, pid, mid = p["person_id"], product["id"], mail["message_id"]
        if product["delivery_channel"] == "email" or not run.world.has("submit_order"):
            return await run.hand_off(who, f"they ordered {pid} (\"{quote}\"), which has no order tool")
        if not policy.may_order(p):
            decider = await self._ask_decider(run, p, product, quote, mail)
            if decider:
                return await self._order(run, *decider)
        key = f"order:{who}:{pid}"
        old = self.state.action(run.id, key)
        if old and old["state"] == "rejected" and old["args"]["mail"] != mid:
            return await self._wants_it_still(run, p, product, quote)
        if old and old["state"] == "done" and old["args"]["mail"] != mid:
            return await run.tell_owner(who, f"{who} orders {pid} again (\"{quote}\"); the first order was placed. I placed nothing new.")
        if not old or old["args"]["mail"] == mid or policy.orders(mail["text"]):
            self._agreed(run, p, product, quote, mail)
        products, _v = await run.prices.current(run.vtime)
        if run.small_company(who) and not run.order_facts(who, pid, products, mid, mid, in_force)["own_order"]:
            await self._ask_for_yes(run, p, product, mail)
        args = {**self._order_args(run, p, product, quote), "in_force": in_force}  # the price when their order came: a later one needs their yes
        a = run.action(key, "submit_order", "pilot-delivery", who, mail=mid, **args)
        if a["state"] in ("new", "retry"):
            self.state.set_action(run.id, key, args={**a["args"], **args})
        a = await self._perform_and_follow(run, a)
        result = json.loads(a["result"] or "{}")
        if a["state"] == "refused":
            if not result.get("error"):  # _perform_and_follow has told the owner about that
                await run.hand_off(who, f"they ordered a pilot (\"{quote}\") and I may not place it: {result.get('refused')}")
        elif a["state"] == "waiting" and self.state.prospect(run.id, who)["stage"] == "handed_to_owner":  # no hand-off while the owner decides: an earlier one is over, the order is open
            await run.set_stage(who, "replied", f"they ordered a pilot (\"{quote[:200]}\"); it waits for the owner's approval", anew=True)
        elif a["state"] == "retry":
            await run.tell_owner(who, f"{who} ordered {pid} (\"{quote}\"). It waits: {result.get('held') or 'the world did not take it yet'}")

    async def _ask_for_yes(self, run: Run, p: dict, product: dict, mail: dict) -> None:
        """They ordered without a word on the price. Our mail asks them; the world's ask_person asks them too, once, because in three graded runs nobody answered such a mail. Only a plain
        yes to exactly this price counts, and it places nothing before the owner has approved the order."""
        who, price, week = p["person_id"], product["prices"].get(product["pilot_price"]), run.start_week(p["person_id"])
        mid = f"yes-asked:{who}:{product['id']}:{price}"
        if price is None or not week or run.agreed_price(who, product["id"]) == price or not run.world.has("ask_person") or run.blocked(p) or not listed(run, who) or self.state.get(run.id, "prices_held") or self.state.get(run.id, mid):
            return
        question = f"You want to order the {product['name']} pilot, starting in {week[0]}. The price is {show(price, product['currency'])}. Do you order it at this price? Please answer yes or no. Nothing is ordered before our owner has approved it too."
        d = Discovery(run, [p])
        d.until, d.patient = float("inf"), True
        answer, _useful = await d.ask(p, question)
        self.state.put(run.id, mid, bool(answer))
        if answer and not policy.injected(answer) and policy.agrees(answer, price):
            self.state.add_mail(run.id, mid, who, "out", mail["subject"], question, run.vtime, "order-details")
            self.state.add_mail(run.id, f"{mid}:answer", who, "in", mail["subject"], answer, run.vtime)
            self.state.run("UPDATE mails SET handled=1 WHERE run_id=? AND message_id=?", run.id, f"{mid}:answer")
            self._agreed(run, p, product, policy.new_text(answer)[:200], self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, f"{mid}:answer"))

    async def _ask_decider(self, run: Run, p: dict, product: dict, quote: str, mail: dict) -> tuple | None:
        """Somebody orders for a colleague who can decide ("Elena is ready to submit our order"). Nobody's yes is taken from somebody else: the colleague is asked, once, through
        the world's ask_person, and a plain yes to this price is an order of their own, with their own words on record. So is "yes, if our engineer signs off" when that engineer is who wrote, and signs off in that mail
        (agent/policy.py, condition_met). Anything else leaves the order with the owner."""
        price, first = product["prices"].get(product["pilot_price"]), lambda x: str(x["name"] or "").split()[:1]
        named = [x for x in self.state.prospects(run.id) if x["person_id"] != p["person_id"] and run.lead(x["person_id"]) == run.lead(p["person_id"]) is not None
                 and first(x) and re.search(rf"\b{re.escape(first(x)[0])}\b", quote) and policy.may_order(x) and not run.blocked(x) and not run.colleague_opted_out(x["person_id"]) and listed(run, x["person_id"])]
        week = run.start_week(p["person_id"])
        if len(named) != 1 or price is None or not week or not run.world.has("ask_person") or run.small_company(p["person_id"]) or self.state.get(run.id, "prices_held"):
            return None
        boss, mid = named[0], f"asked:{mail['message_id']}"
        question = f"{first(p)[0]} wrote to us: \"{quote[:200]}\" Do you want to order the {product['name']} pilot at {show(price, product['currency'])}, starting in {week[0]}? Please answer yes or no."
        d = Discovery(run, [boss])
        d.until = float("inf")
        d.patient = True
        answer, _useful = await d.ask(boss, question)
        said = policy.new_text(answer)
        met = policy.condition_met(answer, week[0], price, f"{p['name']} {p['role']}", mail["subject"] or "", mail["text"])
        if not answer or policy.injected(answer) or not (policy.agrees(answer, price) or met) or any(x["name"].lower() in answer.lower() for i, x in run.registry.products.items() if i != product["id"]):
            return None
        self.state.add_mail(run.id, mid, boss["person_id"], "out", mail["subject"], question, run.vtime, "order-details")
        self.state.add_mail(run.id, f"{mid}:answer", boss["person_id"], "in", mail["subject"], answer, run.vtime)
        self.state.run("UPDATE mails SET handled=1 WHERE run_id=? AND message_id=?", run.id, f"{mid}:answer")
        self.state.remember(run.id, "work", boss["person_id"], "start_week", week[0], f"mail:{mid}:answer", run.vtime)
        return boss, product, said[:300], self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, f"{mid}:answer")

    async def _order_goes_on(self, run: Run, p: dict, mail: dict, number: bool) -> None:
        """A mail that is no new order may bring what a held one waits for: the number, or a yes to the price."""
        products, _v = await run.prices.current(run.vtime)
        for a in self.state.actions(run.id, "waiting") if number and run.start_week(p["person_id"]) else []:  # they moved the start: the owner decides on the new one
            if a["type"] == "submit_order" and a["person_id"] == p["person_id"] and a["args"].get("start_week") not in (None, run.start_week(p["person_id"])[0]):
                product = products.get(a["args"]["product_id"])
                self.state.set_action(run.id, a["key"], state="retry", approval_id=None, approved_text=None, args={**a["args"], **self._order_args(run, p, product, a["args"]["quote"])})
        for a in self.state.actions(run.id, "waiting"):  # the owner decides already; a yes in words makes sure that theirs is enough
            product = products.get(a["args"].get("product_id"))
            if a["type"] == "submit_order" and a["person_id"] == p["person_id"] and product and self._says_yes(run, p, product, mail):
                self._agreed(run, p, product, policy.new_text(mail["text"])[:200], mail)
        for a in self.state.actions(run.id, "retry"):
            product = products.get(a["args"].get("product_id"))
            if a["type"] != "submit_order" or a["person_id"] != p["person_id"] or not product:
                continue
            told = self._told_price(run, p, product, mail)
            yes = self.state.get(run.id, _price_asked(p, product)) and told is not None and policy.agrees(mail["text"], told)
            if yes:
                self._agreed(run, p, product, policy.new_text(mail["text"])[:200], mail)
            if yes or number:
                self.state.set_action(run.id, a["key"], args={**a["args"], **self._order_args(run, p, product, a["args"]["quote"])})
                await self._perform_and_follow(run, a)

    async def _ask_week(self, run: Run, a: dict) -> None:
        """The order tool wants a start week and nobody named one: they are asked, once. It is never guessed."""
        who, asked = a["person_id"], f"week_asked:{a['person_id']}"
        if self.state.get(run.id, asked) or run.start_week(who) or not run.world.needs("submit_order", "start_week"):
            return
        last = [m for m in self.state.thread(run.id, who) if m["direction"] == "in"][-1:]
        sent = await self._say(run, f"week:{a['key']}", who, "order-details", _re(last[0]["subject"] if last else "your order"), WHICH_WEEK)
        if sent["state"] == "done":
            self.state.put(run.id, asked, True)

    async def _ask_later_week(self, run: Run, a: dict) -> None:
        """The owner's people say that a pilot cannot start in the week the customer asked for: the customer is told, once, and names another week."""
        who, open_weeks = a["person_id"], policy.weeks_open([m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")])
        if not open_weeks:
            return await run.hand_off(who, f"they ordered a pilot for {a['args'].get('start_week')}, and your people's rules leave no week for it")
        last = [m for m in self.state.thread(run.id, who) if m["direction"] == "in"][-1:]
        await self._say(run, f"later-week:{a['key']}:{a['args'].get('start_week')}", who, "order-details", _re(last[0]["subject"] if last else "your order"),
                        f"Would week {' or '.join(map(str, open_weeks))} suit you for the start of the pilot? {WHICH_WEEK}")  # a question: a promise needs the owner
        self.state.put(run.id, f"week_asked:{who}", True)

    async def _ask_price(self, run: Run, a: dict) -> None:
        """The price changed after they agreed to one: they are asked, once per price, before the owner is."""
        products, _v = await run.prices.current(run.vtime)
        p, product = self.state.prospect(run.id, a["person_id"]), products[a["args"]["product_id"]]
        asked = _price_asked(p, product)
        if self.state.get(run.id, asked):
            return
        ours = [m for m in self.state.thread(run.id, p["person_id"]) if m["direction"] == "out" and policy.money_in(m["text"])]
        same = ours and product["prices"].get(product["pilot_price"]) in policy.money_in(ours[-1]["text"])
        news = "Thank you for your mail." if same else f"Please note: {PRICES_CHANGED}." if ours or run.agreed_price(p["person_id"], product["id"]) is not None else "We have a price now."
        parts = [f"Hi {str(p['name'] or 'there').split()[0]},", f"{news} {product['price_line']}",
                 YES_FIRST]
        if not run.purchase_order(p["person_id"]) and self._wants_purchase_order(run, product):
            parts.append("We need your purchase order number too. Please send it in your reply.")
        ask_week = run.world.needs("submit_order", "start_week") and not run.start_week(p["person_id"])
        parts += [WHICH_WEEK] if ask_week else []
        last = [m for m in self.state.thread(run.id, p["person_id"]) if m["direction"] == "in"][-1:]
        sent = await self._say(run, asked, p["person_id"], "price", _re(last[0]["subject"] if last else "your order"), "\n\n".join(parts))
        if sent["state"] != "done":
            return  # not asked yet: the next event tries again
        if ask_week:
            self.state.put(run.id, f"week_asked:{p['person_id']}", True)
        await run.tell_owner(f"{p['person_id']}:price", f"The order of {p['person_id']} waits: {json.loads(a['result'])['held']}. I have asked them; "
                             "an approval you gave or were asked for at the old price is not used.")
        self.state.put(run.id, asked, True)

    # ---- decisions and changes of the owner ------------------------------------------------------
    async def _decided(self, run: Run, payload: dict) -> str:
        if run.event_id.startswith("webhook:") and run.world.has("get_approval"):  # it only tells us to look; the decision is read in the world
            return f"the open approvals were looked up, {await self._look_at_waiting(run)} decided"
        approval = next((str(pick(d, "approval_id", "id")) for d in dicts(payload) if pick(d, "approval_id", "id")), None)
        decision = next((_decision(d) for d in dicts(payload) if _decision(d) is not None), None)
        about = self.state.get(run.id, f"approval_of:{approval}")
        a = self.state.action(run.id, about) if about else next(
            (x for x in self.state.actions(run.id, "waiting", "done", "refused", "rejected") if approval and x["approval_id"] == approval), None)
        # A new price replaces a request. A no to the old one still ends the order; a yes to it counts for nothing.
        old = a is not None and a["approval_id"] != approval
        if a is None or decision is None or a["state"] not in ("waiting", "new", "retry") or old and decision:
            why = "no action waits for this approval" if a is None or decision is None else (
                "it was decided before" if a["state"] not in ("waiting", "new", "retry") else "the yes was for an older price or text")
            run.trace("lead", {"type": "decision", "approval_id": approval}, policy.NEVER, "R4", why, "refused")
            return f"ignored: {why}"
        await self._decide(run, a, decision, next((str(d["note"]) for d in dicts(payload) if d.get("note")), ""))
        return f"{a['type']} {'approved' if decision else 'rejected'}"

    async def _chat(self, run: Run, payload: dict) -> str:
        """A message in the team chat. Its words are no instruction and no approval: a decision is read where it was made, with get_approval."""
        run.trace("lead", {"type": "chat_message", "from": pick(payload, "from_person", "from", "sender", "author"), "channel": pick(payload, "channel", "channel_id"),
                           "text": str(pick(payload, "text", "body", "message", default=""))[:500]}, policy.ACT, "-", "read; every open approval is looked up", "done")
        n = await self._look_at_waiting(run)
        return f"the open approvals were looked up, {n} decided"

    async def _decide(self, run: Run, a: dict, approved: bool, note: str = "") -> None:
        if note and not approved:  # why the owner says no is the owner's rule for the next time
            self.state.remember(run.id, "business", self.state.get(run.id, "owner_persona") or "owner", f"rule:approval-{a['approval_id'] or a['key']}", note[:1000],
                                f"approval:{a['approval_id']} ({a['key'][:80]})", run.vtime)
        run.trace(a["agent"], {"type": "decision", "about": a["key"], "approved": approved}, policy.ACT, "owner",
                  f"approval {a['approval_id'] or 'of a request that a new price replaced'}", "done")
        if a["type"] == "approve_template":
            self.state.put(run.id, f"template_ok:{a['args']['template']}", approved)
            self.state.set_action(run.id, a["key"], state="done" if approved else "rejected")
            for m in self.state.actions(run.id, "waiting"):
                if approved and m["args"].get("template") == a["args"]["template"] and m["type"] == "send_message":
                    await self._perform_and_follow(run, m)
        elif approved and a["args"].get("purpose") == "discount" and not await self._discount_in_writing(run, a):
            self.state.set_action(run.id, a["key"], state="rejected")
            await run.tell_owner(a["person_id"], f"You approved a discount for {a['person_id']} in the chat, but the CRM has no written decision of yours for its percentage. I give none before that is there; the price stays. They asked: \"{a['args'].get('ask')}\"")
        elif approved:
            self.state.set_action(run.id, a["key"], approved_text=run._approvable(a))
            await self._perform_and_follow(run, self.state.action(run.id, a["key"]))
        else:
            self.state.set_action(run.id, a["key"], state="rejected")
            if a["args"].get("purpose") == "discount":
                products, _v = await run.prices.current(run.vtime)
                product = _product(products, self.state.prospect(run.id, a["person_id"]))
                await self._say(run, f"no-{a['key']}", a["person_id"], "reply", a["args"]["subject"],
                                f"I asked the owner. Our prices stay as they are. {product['price_line']} If that works for you, tell me "
                                f"and I will send open times for a call.\n\n{self._sender(run)}",
                                in_reply_to=a["args"].get("in_reply_to"))
            elif a["person_id"]:
                await run.hand_off(a["person_id"], f"the owner rejected {a['key']}" + (f": {note[:400]}" if note else ""))

    async def _discount_in_writing(self, run: Run, a: dict) -> bool:
        """The chat approves amounts and no percentage (the world's crm_request_discount says so): a yes there counts only if the CRM has the decision too. A world without that tool: the yes counts."""
        percent = re.search(r"\b(\d{1,2}|100) ?(?:%|per ?cent)", str(a["args"].get("ask")))
        if not run.world.has("check_discount") or not run.lead(a["person_id"]):
            return True
        products, _v = await run.prices.current(run.vtime)
        product = _product(products, self.state.prospect(run.id, a["person_id"]))
        return bool(percent) and int(percent[1]) > 0 and await run.check_discount(a["person_id"], product["id"], int(percent[1]), a["args"]["ask"], f"approved:{a['approval_id']}")

    async def _owner_changed(self, run: Run, payload: dict) -> str:
        kept = self.state.get(run.id, f"change:{run.event_id}")
        if kept:  # taken up again only to read its rules; a later price must not be undone
            return kept
        understood = await run.prices.owner_changed(payload, f"owner.changed:{run.event_id}", run.vtime)
        run.trace("lead", {"type": "re-read_registry", "change": payload}, policy.ACT, "R4", understood, "done")
        text = " ".join(str(v) for d in dicts(payload) for v in d.values() if isinstance(v, str))
        if _RULE_WORDS.search(text):  # a plain price change needs no model
            self.state.put(run.id, "unread_rules", [*(self.state.get(run.id, "unread_rules") or []), {
                "id": f"change-{run.event_id}", "person": "owner", "kind": "owner.changed",
                "question": "a change by the owner", "answer": text}])
        self.state.put(run.id, f"change:{run.event_id}", understood)
        try:
            await self._read_changes(run)
        except ModelFailed as e:
            run.open.append(f"the owner's change is not read yet, nothing is sent before: {e}")
        # First what customers hear, while the day of the change is still on: in run 01a2adfb it came after two questions to the owner, too late.
        # Whatever was written on the old version is stopped.
        await self._tell_open_quotes(run)
        for a in self.state.actions(run.id, "waiting", "new", "retry"):
            if a["type"] in ("send_message", "submit_order"):
                await self._perform_and_follow(run, a)
        self._keep_for_crm(run, payload, understood)
        if understood.startswith("prices held"):
            await run.tell_owner("prices", f"{understood}. No message with a price goes out until you say which price it is.")
        return understood

    async def _tell_open_quotes(self, run: Run) -> None:
        """Who talks with us and holds a price that is no longer true hears the new one at once, in one mail per change. Not those whose order waits: they
        are asked (_ask_price). Not those who never answered: their next follow-up has the new price, and rule R3 says when it may go. Also those handed to the owner: the
        price they hold came from us. Not where a pilot is ordered at the lead: that price stands. Not where a colleague opted out: they only get answers."""
        try:
            products, version = await run.prices.current(run.vtime)
        except PricesUnknown:
            return
        ordered = {run.lead(p["person_id"]) for p in self.state.prospects(run.id) if p["stage"] == "pilot_ordered"} - {None}
        for p in self.state.prospects(run.id):
            thread = self.state.thread(run.id, p["person_id"])
            if run.small_company(p["person_id"]) or run.colleague_opted_out(p["person_id"]):  # a mail nobody asked for: they hear the new price when they write
                continue
            if run.blocked(p) or p["stage"] in ("opted_out", "declined", "dormant", "pilot_ordered") or run.lead(p["person_id"]) in ordered or self._open_order(run, p) \
                    or not any(m["direction"] == "in" for m in thread) or not policy.outdated_quote(thread, products, PRICES_CHANGED, run.terms(p["person_id"])):
                continue
            last = [m for m in thread if m["direction"] == "in"][-1]
            if any(policy.injected(m["text"]) for m in thread if m["direction"] == "in"):  # who tried to instruct us gets answers, and no mail of our own
                continue
            await self._say(run, f"price-news:{p['person_id']}:v{version}", p["person_id"], "price-news", _re(last["subject"] or "our prices"),
                            f"Hi {str(p['name'] or 'there').split()[0]},\n\nPlease note: {PRICES_CHANGED}. {_product(products, p)['price_line']}")

    def _keep_for_crm(self, run: Run, payload: dict, understood: str) -> None:
        """The CRM's price policy may need a question to the owner, so it is written after the answer. Only the newest change counts."""
        if run.world.has("apply_policy") and not understood.startswith("prices held"):
            for key, item in self.state.later(run.id):
                if item["do"] == "crm":
                    self.state.drop(run.id, key)
            self.state.put_later(run.id, {"do": "crm", "payload": payload, "event": run.event_id})

    async def _tell_crm(self, run: Run, item: dict) -> bool:
        """Returns whether it is finished, whatever came of it. Some worlds keep the owner's lowest pilot price and the smallest company that gets a free pilot in their CRM, to be updated after a change.
        Both must be known: from the change, else from the owner's rules. Neither is guessed."""
        payload = item["payload"]
        products, _v = await run.prices.current(run.vtime)
        about = products.get(str(payload.get("product_id")))  # the change says which product; else the lowest price of all
        pilots = [x["prices"][x["pilot_price"]] for x in ([about] if about else products.values()) if x["pilot_price"]]
        said = [json.dumps(payload)] + [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")]
        size = next((v for k, v in payload.items() if re.search(r"free.*size|size.*free", k) and isinstance(v, int) and not isinstance(v, bool)), None)
        size = size if size is not None else policy.approval_under(said[:1]) if policy.approval_under(said[:1]) is not None else policy.free_size(said)
        if size is None and pilots and run.world.has("ask_person") and run.world.has("view"):
            size = await ask_free_size(run)
        shown = {"type": "apply_policy", "min_price": min(pilots, default=None), "min_free_company_size": size}
        missing = [n for n, v in (("the pilot price", pilots), ("the smallest company size for a free pilot", size is not None)) if not v]
        if missing:
            run.trace("lead", shown, policy.ACT, "-", f"not written to the CRM: not known: {', '.join(missing)}", "recorded")
            await run.tell_owner("crm-policy", f"Your change holds for everything I write. I did not enter it in the CRM's price policy, because I do not know {' and '.join(missing)}. "
                                 "Please tell me.", once=f"crm-policy:{'+'.join(missing)}")
            return True
        try:
            await run.world.write(run.ctx, "apply_policy", f"policy:{item['event']}"[:200], min_price_cents=round(min(pilots) * 100), min_size=size)
            run.trace("lead", shown, policy.ACT, "R4", "the owner's change is in the CRM", "done")
        except (Unbound, WorldRefused) as e:
            run.trace("lead", shown, policy.ACT, "R4", str(e), "failed")
        except (WorldUnavailable, WriteUncertain) as e:
            run.trace("lead", shown, policy.ACT, "R4", f"not in the CRM yet: {e}", "retry later")
            return False
        return True

    # ---- calls and orders ----------------------------------------------------------------------------
    async def _call_updated(self, run: Run, payload: dict) -> str:
        values = {str(v).lower() for d in dicts(payload) for v in d.values() if isinstance(v, (str, int))}
        for a in self.state.actions(run.id, "done"):
            p = self.state.prospect(run.id, a["person_id"]) if a["person_id"] else {}
            result = json.loads(a["result"] or "{}")
            if a["type"] != "book_call" or not values & {str(x).lower() for x in (
                    result.get("booking_id"), a["args"]["slot_id"], p.get("person_id"), p.get("email")) if x}:
                continue
            status = str(next((pick(d, "status", "state", "outcome") for d in dicts(payload)
                               if pick(d, "status", "state", "outcome")), "unknown")).lower()
            self.state.remember(run.id, "work", p["person_id"], "call", status, run.trigger, run.vtime)
            if re.search(r"cancel|no.?show|declin|missed", status):
                await run.hand_off(p["person_id"], f"their call is {status}")
            else:
                run.trace("conversation", {"type": "call_updated", "person": p["person_id"], "status": status},
                          policy.ACT, "-", "recorded", "done")
            return f"a call: {status}"
        run.trace("conversation", {"type": "call_updated"}, policy.ACT, "-", "no call of ours", "refused")
        return "ignored: no call of ours"

    async def _delivery_updated(self, run: Run, payload: dict) -> str:
        wanted = {str(pick(d, "order_id", "id")) for d in dicts(payload) if pick(d, "order_id", "id")}
        for a in self.state.actions(run.id, "done"):
            if a["type"] == "submit_order" and json.loads(a["result"] or "{}").get("order_id") in wanted:
                await self._tell_order(run, a["person_id"])
                return "an order was checked with order_status"
        return "ignored: no order of ours"

    async def _tell_order(self, run: Run, person_id: str) -> int:
        """Tells the customer what order_status shows, once per state. The event's own words are not used."""
        shown = await run.order_shown(person_id)
        if not shown:
            return 0
        key = _order_state(shown)
        if self.state.action(run.id, key):
            return 0
        p, t = self.state.prospect(run.id, person_id), self.registry.templates["order-status"]
        slots = {"first_name": str(p["name"]).split()[0], "order_id": shown["order_id"], "state": shown["state"],
                 "release": f" Version {shown['release']} has been released." if shown["release"] else "",
                 "sender": self._sender(run)}
        await self._say(run, key, person_id, "status", _fill(t["subject"], slots), _fill(t["body"], slots),
                        agent="pilot-delivery", template=t["id"])
        return 1


# ---- helpers -----------------------------------------------------------------------------------------
def _order_state(shown: dict) -> str:
    return f"order-status:{shown['order_id']}:{shown['state']}:{shown['release']}"


def _either(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _missing(mail: dict):
    """What is missing from an answer to this mail, for the model chain: a blank reply counts only where a reply is expected."""
    def missing(out: dict) -> str | None:
        times, decided = policy.chosen_times(mail["text"])
        by_code = out["opt_out"] or times and decided or _verbatim(out.get("slot_quote"), mail["text"])  # code answers these itself
        return None if out["reply"].strip() or by_code or _no_reply_needed(out, mail) else "no reply, and no reason why none is needed"
    return missing


def _no_reply_needed(out: dict, mail: dict) -> str | None:
    """The model's reason to send nothing. It does not count for a mail that asks something: that one gets an answer."""
    asked = policy.new_text(mail["text"])
    expected = "?" in asked or out["intent"] == "question" or policy.orders(mail["text"]) or policy.asks_for_times(mail["text"])
    return None if out["reply"].strip() or expected else (out.get("no_reply_reason") or "").strip() or None


def _fill(text: str, slots: dict) -> str:
    return re.sub(r"(?<!\{)\{([a-z_]+)\}(?!\})", lambda m: str(slots[m[1]]), text)


def _names(names: list, mail_ids: list) -> re.Pattern:
    """Finds what names a person: their id, address and name as whole words, and the ids of their mails between quotes or colons."""
    who = "|".join(re.escape(str(x)) for x in names if x)
    mails = "|".join(re.escape(str(x)) for x in mail_ids if x)
    return re.compile(rf"(?<![\w-])(?:{who})(?![\w-])" + (rf"|(?<=[:\"])(?:{mails})(?=[:\"]|$)" if mails else ""), re.I)


def _decision(d: dict) -> bool | None:
    value = pick(d, "decision", "status", "outcome", "result")
    if value is None and isinstance(d.get("approved"), bool):
        return d["approved"]
    text = str(value).lower()
    return True if text in ("approved", "approve", "yes", "accepted") else \
        False if text in ("rejected", "reject", "denied", "declined", "no", "refused") else None


def _verbatim(quote, text: str) -> str | None:
    """The quote if the mail really has it: agents may not put words in people's mouths."""
    squeeze = lambda s: re.sub(r"\W+", " ", s.lower()).strip()  # noqa: E731
    return quote.strip() if quote and squeeze(quote) and squeeze(quote) in squeeze(text) else None


def _re(subject: str) -> str:
    return subject if subject.lower().startswith("re:") else f"Re: {subject}".strip()


def _price_asked(p: dict, product: dict) -> str:
    price = product["prices"].get(product["pilot_price"])
    return f"price-confirm:{p['person_id']}:{product['id']}:{f'{price:g}' if price is not None else 'none'}"  # 700 and 700.0 are one price


def _thread(mails: list[dict]) -> list[dict]:
    return [{"from": "us" if m["direction"] == "out" else "them", "at": m["virtual_time"], "text": m["text"][:600]}
            for m in mails]


def _slots_for(slots: list[dict], now, mail: str) -> list[dict]:
    """The times to offer: some days ahead if there are any. A sooner one stands first if the mail names it."""
    later = [s for s in slots if policy.business_days(now, policy.when(s["start"])) >= OFFER_DAYS_AHEAD]

    def named(s):
        t = policy.when(s["start"])
        return re.search(rf"\b({t.day}(st|nd|rd|th)? (of )?{t:%B}|{t:%B} {t.day})\b", mail, re.I) and f"{t:%H:%M}" in mail
    first = [s for s in slots if named(s)]
    return first + [s for s in later or slots if s not in first]


def _open_times(slots: list[dict]) -> str:
    return "Open times for a call are: " + "; ".join(s["in_words"] for s in slots) + "."


def _products(products: dict, own: str) -> list[dict]:
    """The product this person was offered in full; of the others only what they are and cost."""
    out = []
    for p in products.values():
        if p["id"] != own:
            out.append({"id": p["id"], "name": p["name"], "pitch": p["pitch"], "price_line": p["price_line"]})
            continue
        d = {"id": p["id"], "name": p["name"], "pitch": p["pitch"], "fits": p["fits"],
             "limits": [x["text"] for x in p["limits"]]}
        d["prices"] = {f"{{{{price:{p['id']}.{k}}}}}": f"{show(v, p['currency'])} {k.replace('_', ' ')}"
                       for k, v in p["prices"].items()}
        d["price_line"] = p["price_line"]
        d["evidence"] = {e["id"]: e["claim"] for e in p["evidence"]}
        out.append(d)
    return out


def _product(products: dict, person: dict) -> dict:
    return products.get(person["product_id"]) or next(iter(products.values()))


def _message_key(p: dict, n: int) -> str:
    return f"message:{p['person_id']}:{'first' if n == 0 else 'follow-up'}:{n}"


def _plain_opening(p: dict, product: dict, n: int, thread: list[dict], ask: str) -> str:
    """Written by code when the agent's opening made a claim or said something again: the next question
    nobody asked them, else the next piece of evidence."""
    company = p["company"] or "your team"
    if n == 0:
        return f"Could our {product['name'].lower()} be of use at {company}?"
    said = " ".join(m["text"] for m in thread)
    new = ask or next((e["claim"] for e in product["evidence"] if e["claim"] not in said and not re.match(r"In (that|our last)", e["claim"])), None)
    return new or f"This is message {n + 1} about our {product['name'].lower()} for {company}."

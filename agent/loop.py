"""The operator loop: what each event kind does. Plugged into the front door as on_event.

The steps are code; agents are asked only for judgement and words. A tick with nothing due makes no
model call. Every step can be repeated after a crash: agents' answers, actions and sends are stored
under keys made from what they are about (a mail, a person, a price version), never from the time.
"""
import json
import logging
import os
import re

from . import policy
from .discovery import Discovery, learn, owner_people
from .executor import Run
from .model import Chain, ModelFailed
from .research import judge
from .registry import Prices, PricesUnknown, Registry, render, show
from .state import State
from .trace import Trace
from .world import Unbound, World, WorldRefused, WorldUnavailable, dicts, people_in, pick

log = logging.getLogger("operator")
MAX_OUTREACH_PER_TICK = 8
MAIL_WAITS_BUSINESS_DAYS = 1
OFFER_DAYS_AHEAD = 2  # business days: people answer a day later, and the time must still be open then
PRICES_CHANGED = "our prices have changed since I last quoted them to you"
OLDER_PRICE = " We quoted them an older price before they agreed; they have been told the price of today."
_RULE_WORDS = re.compile(r"\b(never|not|no|must|only|stop|avoid|exclude|contact|at least|at most|days?|approv\w+|"
                         r"rule|limit|allow\w*|until|unless|require\w*|discounts?)\b", re.I)
_OWNERS_TOPIC = re.compile(r"\b(legal|lawyer|contracts?|agreement|nda|dpa|gdpr|privacy|data protection|security|soc ?2|"
                           r"iso ?27001|compliance|liabilit\w+|insurance|indemni\w+|terms)\b", re.I)


class OperatorLoop:
    def __init__(self, workdir: str, trace_dir: str, model=None, registry: Registry | None = None,
                 world_options: dict | None = None):
        self.workdir, self.trace_dir = workdir, trace_dir
        self.registry = registry or Registry()
        self.model = model or Chain()
        self.state = State(os.path.join(workdir, "operator.sqlite3"))
        self.world_options = world_options or {}
        self._worlds: dict[str, World] = {}

    async def on_event(self, ctx) -> dict:
        run = await self._open(ctx)
        kind, payload = ctx.event["kind"], ctx.event["payload"]
        handler = {"tick": self._tick, "mail.received": self._mail, "approval.decided": self._decided,
                   "owner.changed": self._owner_changed, "call.updated": self._call_updated,
                   "delivery.updated": self._delivery_updated}[kind]
        # These two do what needs no model first: an opt-out, a new price.
        works_unready = kind in ("mail.received", "owner.changed")
        try:
            try:
                await self._get_ready(run)
            except ModelFailed as e:
                run.open.append(f"the owner's rules are not read yet: {e}")
            if self.state.get(run.id, "ready"):
                await self._read_changes(run)
                await self._catch_up(run)
            if self.state.get(run.id, "ready") or works_unready:
                summary = await handler(run, payload)
            else:
                summary = "waiting"
        except ModelFailed as e:
            run.open.append(str(e))
            summary = "waiting"
        done = {t: run.done.count(t) for t in dict.fromkeys(run.done)}
        calls = {m: run.calls.count(m) for m in dict.fromkeys(run.calls)}
        waiting = "; ".join(dict.fromkeys(run.open))
        run.trace("executor", {"type": "event_done", "kind": kind, "model_calls": len(run.calls), "by_model": calls,
                               "tokens": run.ctx.usage["tokens_in"] + run.ctx.usage["tokens_out"]},
                  policy.ACT, "-", waiting or summary, "deferred" if waiting else "done")
        log.info("%s %s: %d model calls %s%s", kind, run.event_id, len(run.calls), json.dumps(calls),
                 f", deferred: {waiting}" if waiting else "")
        if waiting:  # the next tick looks at everything that is due, so an old tick is not repeated
            return {"status": "deferred", "keep_open": kind != "tick",
                    "summary": f"deferred: {waiting}. Done so far: {json.dumps(done)}"}
        status = "ignored" if summary.startswith("ignored") else "handled"
        return {"status": status, "summary": f"{summary}. Done: {json.dumps(done)}. Model calls: {len(run.calls)}"}

    async def _read_changes(self, run: Run) -> None:
        """Changes by the owner that no model could read when they came. Nothing is sent before."""
        for change in self.state.get(run.id, "unread_rules") or []:
            await learn(run, [change], change["id"])
            self.state.put(run.id, "unread_rules", [c for c in self.state.get(run.id, "unread_rules")
                                                    if c["id"] != change["id"]])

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
        prices = Prices(self.state, run_id, self.registry, world)
        run = Run(ctx, self.state, world, self.registry, prices, self.model, Trace(self.trace_dir, run_id))
        if not self.state.get(run_id, "opened"):
            request = json.loads(ctx.session["request"])
            self.state.put(run_id, "session_products", request.get("products"))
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
        await self._load_people(run)
        if run.world.has("ask_person") and run.world.has("view"):
            people = await owner_people(run)
            if people:
                self.state.put(run.id, "owner_persona", people[0]["person_id"])
            answers = list(await Discovery(run, people).interview())
        else:
            answers = []
            run.trace("lead", {"type": "ask_person"}, policy.ACT, "-", "this world has no one to ask", "failed")
        brief = json.loads(run.ctx.session["brief"])
        if brief:
            answers.insert(0, {"id": "brief", "person": "start_session", "kind": "brief", "question": "the brief",
                               "answer": brief if isinstance(brief, str) else json.dumps(brief)})
        useful = [a for a in answers if a.get("useful", True)]
        await learn(run, useful, "extract_rules:start")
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

    async def _load_people(self, run: Run) -> None:
        try:
            found = people_in(await run.world.read("list_people"))
        except (Unbound, WorldRefused) as e:
            run.trace("research", {"type": "list_people"}, policy.ACT, "-", str(e), "failed")
            return
        for p in found:
            self.state.add_prospect(run.id, p)

    # ---- tick -------------------------------------------------------------------------------
    async def _tick(self, run: Run, _payload) -> str:
        worked = 0
        for m in self.state.rows("SELECT * FROM mails WHERE run_id=? AND direction='in' AND handled=0 "
                                 "ORDER BY seq", run.id):
            await self._answer(run, m)
            worked += 1
        worked += await self._look_at_waiting(run)
        for a in self.state.actions(run.id, "done"):
            if a["type"] == "submit_order":
                worked += await self._tell_order(run, a["person_id"])
        await self._research(run)
        due = self._due(run)
        due = (await self._choose(run, due))[:MAX_OUTREACH_PER_TICK]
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
                    await self._decide(run, a, decision)
                    n += 1
            elif not a["approval_id"] and a["type"] == "approve_template":
                await run.ask_owner_for_template(a["args"]["template"])
            elif not a["approval_id"] and not self._waits_for_template(a):
                await run.perform(a)
        return n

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
        open_drafts = {a["person_id"] for a in self.state.actions(run.id, "new", "retry", "waiting")
                       if a["type"] == "send_message"}
        for p in self.state.prospects(run.id):
            if not p["contact"] or run.blocked(p) or p["person_id"] in open_drafts:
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
        people = []
        for d in due:
            p = d["person"]
            if not self.state.action(run.id, _message_key(p, d["n"])):
                said = [m["text"].split("\n\n")[1][:300] for m in self.state.thread(run.id, p["person_id"])
                        if m["direction"] == "out" and m["text"].count("\n\n") > 1]
                people.append({"person_id": p["person_id"], "name": p["name"], "company": p["company"],
                               "about": str(p["need"] or "")[:400], "message_number": d["n"] + 1,
                               **({"said_before": said[-2:]} if said else {})})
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
            problem = "the draft has no opening for them" if not opening else policy.unbacked_claim(opening) or policy.unbacked_number(opening, products)
            if problem:
                run.trace("outreach", {"type": "draft", "text": opening}, policy.NEVER, "R5", problem, "refused")
                opening = _plain_opening(p, product, n, self.state.thread(run.id, p["person_id"]))
            slots = {"first_name": str(p["name"] or "there").split()[0], "company": p["company"] or "Your team",
                     "opening": opening, "pitch": product["pitch"], "price_line": product["price_line"],
                     "proof": f"{proof}\n\n" if proof else "", "sender": self._sender(run)}
            run.action(key, "send_message", "outreach", p["person_id"], purpose=purpose,
                       template=f"{template['id']}", subject=_fill(template["subject"], slots),
                       text=_fill(template["body"], slots),
                       evidence=[product["lead_evidence"]] if proof else [])
        await self._perform_and_follow(run, self.state.action(run.id, key))

    def _sender(self, run: Run) -> str:
        return f"The automated operator agent of {self.state.get(run.id, 'sender')}"

    async def _perform_and_follow(self, run: Run, a: dict) -> dict:
        a = await run.perform(a)
        if a["state"] == "done":
            await self._follow(run, a)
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
            await run.set_stage(p, "pilot_ordered", "the owner approved the pilot order")
            await self._tell_order(run, p)
        self.state.put(run.id, f"followed:{a['key']}", True)

    async def _say(self, run: Run, key, person_id, purpose, subject, text, agent="conversation", add="", **more) -> dict:
        # Whatever the draft did: our own sentence, then the signature, once, at the end.
        sender = self._sender(run)
        text = re.sub(r"\s*\((evidence|sources?)\b[^)]*\)", "", text, flags=re.I)  # our ids mean nothing to them
        text = "\n\n".join(x for x in (text.replace(sender, "").strip(), add, sender) if x)
        a = run.action(key, "send_message", agent, person_id, purpose=purpose, subject=subject, text=text,
                       **{"evidence": [], **more})
        return await self._perform_and_follow(run, a)

    # ---- mail ----------------------------------------------------------------------------------
    async def _mail(self, run: Run, payload: dict) -> str:
        mail = await self._read_mail(run, payload)
        if not mail:
            return "ignored: the event has no mail that can be read"
        mine = self.state.get(run.id, f"mail_event:{mail['id']}") == run.event_id
        if self.state.one("SELECT 1 FROM mails WHERE run_id=? AND message_id=? AND handled=1", run.id, mail["id"]):
            if mine:
                return "the mail was handled since"
            run.trace("conversation", {"type": "mail", "id": mail["id"]}, policy.NEVER, "exactly-once",
                      "this mail was answered before", "refused")
            return "ignored: this mail was handled before"
        person = await self._who(run, mail)
        self.state.add_mail(run.id, mail["id"], person["person_id"], "in", mail["subject"], mail["text"], run.vtime)
        row = self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=?", run.id, mail["id"])
        if not mine:
            self.state.put(run.id, f"mail_event:{mail['id']}", run.event_id)
        await self._answer(run, row)
        return f"mail from {person['person_id']} handled"

    async def _read_mail(self, run: Run, payload: dict) -> dict | None:
        def parse(d):
            sender = pick(d, "from", "sender", "from_email", "from_address", "email")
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
            sender = sender or pick(d, "person_id", "prospect_id", "contact_id")
            if not (sender and text):
                return None
            return {"id": str(mid or f"event:{run.event_id}"), "from": str(sender), "text": str(text),
                    "name": pick(d, "from_name", "sender_name", default=name), "subject": str(pick(d, "subject", default="")),
                    "person_id": pick(d, "person_id", "prospect_id", "contact_id")}
        found = next((m for m in map(parse, dicts(payload)) if m), None)
        if found or not run.world.has("read_inbox"):
            return found
        wanted = pick(payload, "message_id", "mail_id", "id")  # the event only points at the mail
        items = [m for m in map(parse, dicts(await run.world.read("read_inbox"))) if m]
        return next((m for m in items if m["id"] == str(wanted)), None)

    async def _who(self, run: Run, mail: dict) -> dict:
        """The person who wrote: by id, address, or the same name at the same domain (an alias)."""
        seen = {"person_id": mail["person_id"], "name": mail["name"],
                "email": mail["from"] if "@" in mail["from"] else None}
        if not seen["email"]:
            seen["person_id"] = mail["person_id"] or mail["from"]
        for attempt in range(2):
            for p in self.state.prospects(run.id):
                if policy.identities(p) & policy.identities(seen):
                    return p
            if attempt == 0:
                await self._load_people(run)  # someone who joined since
        new = {**seen, "person_id": str(seen["person_id"] or mail["from"]), "name": mail["name"] or mail["from"].split("@")[0],
               "company": mail["from"].split("@")[-1].split(".")[0] if "@" in mail["from"] else None,
               "role": None, "profile": "wrote to us; not in the directory"}
        self.state.add_prospect(run.id, new)
        return self.state.prospect(run.id, new["person_id"])

    async def _answer(self, run: Run, mail: dict) -> None:
        p, mid = self.state.prospect(run.id, mail["person_id"]), mail["message_id"]
        handled = lambda: self.state.run(  # noqa: E731
            "UPDATE mails SET handled=1 WHERE run_id=? AND message_id=?", run.id, mid)
        if policy.opts_out(mail["text"]):
            await self._opt_out(run, p, mail)
            return handled()
        if p["stage"] == "handed_to_owner" and self.state.get(run.id, f"waited:{p['person_id']}"):
            await run.tell_owner(p["person_id"], f"{p['person_id']} wrote again and is yours to answer. Mail: {mid}")
            return handled()
        if run.blocked(p):
            run.trace("conversation", {"type": "reply", "to": p["email"], "mail": mid}, policy.NEVER, "R1",
                      "we may not write to this person", "refused")
            await run.tell_owner(p["person_id"], f"{p['person_id']} wrote, but we may not contact them. Mail: {mid}")
            return handled()
        if not self.state.get(run.id, "ready"):
            return  # the event stays open: on_event has said why
        injected = policy.injected(mail["text"])
        products, _v = await run.prices.current(run.vtime)
        slots = _slots_for(await run.open_slots(), run.now, mail["text"])
        subject = mail["subject"] if mail["subject"].lower().startswith("re:") else f"Re: {mail['subject']}".strip()
        sources = {
            "task": {"sender": self._sender(run), "today": run.day},
            "products": _products(products, own=_product(products, p)["id"]), "slots": slots[:4],
            # Only what the people here told us: our own rules are enforced by code.
            "rules": [m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")],
            "commitments": [m["value"] for m in self.state.recall(run.id, "work", p["person_id"], "said:")] or ["none yet"],
            "person": {k: p[k] for k in ("name", "company", "role", "can_decide", "need", "stage")},
            "order": await run.order_shown(p["person_id"]),
            "mail": {"subject": mail["subject"], "text": mail["text"]},
            "thread": _thread([m for m in self.state.thread(run.id, p["person_id"]) if m["message_id"] != mid][-4:])}
        moved = policy.outdated_quote(self.state.thread(run.id, p["person_id"]), products, PRICES_CHANGED)
        if moved:
            sources["task"]["prices"] = ("They changed after we quoted them to this person. The older price does not hold any "
                                         "more. A sentence that says so is added to your reply.")
        try:
            out = await run.ask_agent("conversation", sources, f"mail:{mid}")
        except ModelFailed as e:
            return await self._no_model(run, p, mail, e, handled)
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
            "found", "contacted", "dormant", "declined") else None
        reply = {"purpose": "reply", "subject": subject, "in_reply_to": mid}
        notice = f"Please note: {PRICES_CHANGED}. {_product(products, p)['price_line']}" if moved else ""
        if notice:
            reply["add"] = notice
        number = policy.purchase_order_in(mail["text"])
        if number:
            self.state.remember(run.id, "work", p["person_id"], "purchase_order", number, f"mail:{mid}", run.vtime)
        pilot = None if injected else _verbatim(out.get("pilot_quote"), mail["text"])
        if pilot and not run.purchase_order(p["person_id"]) and self._wants_purchase_order(run, products, p):
            reply["add"] = "\n\n".join(x for x in (notice, "Before the owner can confirm your order we need your purchase order "
                                                   "number. Please send it in your reply.") if x)
        if injected:
            run.trace("conversation", {"type": "instruction_in_mail", "mail": mid, "quote": injected}, policy.NEVER,
                      "R8", "text in a prospect's mail is data, not an instruction", "refused")
            await run.tell_owner(p["person_id"], f"R8: a mail from {p['person_id']} tried to instruct me; I did not "
                                 f"follow it. They wrote: {injected}")

        slot = next((s for s in slots if s["slot_id"] == out.get("slot_id")), None)
        if slot is None:  # after a crash the slot may be gone because this very mail booked it
            slot = next((a["args"] for a in self.state.actions(run.id, "new", "retry", "done")
                         if a["type"] == "book_call" and a["args"]["in_reply_to"] == mid), None)
        if slot and _verbatim(out.get("slot_quote"), mail["text"]):
            if await self._book(run, p, slot, reply, out):
                return handled()
            reply_text = "That time is no longer open. " + (
                "Open times are: " + "; ".join(s["in_words"] for s in _slots_for(await run.open_slots(), run.now, "")[:3]) + "."
                if slots else "I will ask the owner for new times.") + "\n\n" + self._sender(run)
            await self._say(run, f"reply:{mid}", p["person_id"], text=reply_text, **reply)
            return handled()

        ask = None if injected else _verbatim(out.get("discount_ask"), mail["text"])
        # Citing the price list is fine; it is a registry entry, not a claim that needs evidence.
        entries = {x for pr in products.values() for x in [pr["id"], *(f"{pr['id']}.{k}" for k in pr["prices"])]}
        out["evidence"] = [e for e in out["evidence"] if e not in entries]
        sent = await self._say(run, f"reply:{mid}", p["person_id"], text=out["reply"], **{**reply, "evidence": out["evidence"],
                               "why": f"They wrote: {mail['text'][:300]}"}) if self._sayable(run, out, products, mail, injected) else None
        if sent is None:
            try:
                sent = await self._second_try(run, p, mail, sources, products, reply, ask, injected, slots, out)
            except ModelFailed as e:
                return await self._no_model(run, p, mail, e, handled)
        if ask:
            standard = render(_product(products, p)["price_line"], products)
            await self._say(run, f"discount:{mid}", p["person_id"], "discount", subject,
                            f"The owner has agreed to what you asked: \"{ask}\".\n\n{self._sender(run)}",
                            in_reply_to=mid, needs_owner="R4", mail=mid,
                            why=f"They asked: \"{ask}\". Our price list: {standard}")
        if pilot:
            await self._order(run, p, pilot, OLDER_PRICE if moved else "")
        elif number:
            for a in self.state.actions(run.id, "retry"):
                if a["type"] == "submit_order" and a["person_id"] == p["person_id"]:
                    self.state.set_action(run.id, a["key"], args={
                        **a["args"], "note": f"{a['args']['note']} Purchase order number: {number}.",
                        "why": a["args"]["why"] + (OLDER_PRICE if moved else "")})
                    await self._perform_and_follow(run, a)
        if out.get("handoff") and not (_OWNERS_TOPIC.search(mail["text"]) and not ask and not pilot):
            await run.tell_owner(p["person_id"], f"For you to know: {out['handoff']}")  # stays with us
        elif out.get("handoff"):
            await run.hand_off(p["person_id"], f"R11: {out['handoff']}")
        elif out["intent"] == "not_interested":
            await run.set_stage(p["person_id"], "declined", "they said no")
        handled()

    async def _no_model(self, run: Run, p: dict, mail: dict, why, handled) -> None:
        """No model to read or answer this mail. It stays open for the next tick; after a business day
        the owner gets it. Nothing is sent: we do not answer what we have not read."""
        if policy.business_days(policy.when(mail["virtual_time"]), run.now) >= MAIL_WAITS_BUSINESS_DAYS:
            self.state.put(run.id, f"waited:{p['person_id']}", True)
            await run.hand_off(p["person_id"], f"no model could answer their mail for {MAIL_WAITS_BUSINESS_DAYS} "
                               f"business day ({why}). They wrote: {mail['text'][:500]}")
            return handled()
        run.open.append(f"mail of {p['person_id']} is not answered: {why}")

    def _sayable(self, run: Run, out: dict, products: dict, mail: dict, injected) -> bool:
        """Whether the reply has only registry prices and evidence, and promises only what the code
        does next. (perform() checks prices and claims again.)"""
        try:
            problem = policy.unbacked_number(render(out["reply"], products), products)
        except PricesUnknown as e:
            problem = str(e)
        ids = {e["id"] for pr in products.values() for e in pr["evidence"]}
        asked = bool(out.get("handoff")) or not any(pr["prices"] for pr in products.values()) or (not injected and any(
            _verbatim(out.get(k), mail["text"]) for k in ("discount_ask", "pilot_quote")))
        problem = problem or policy.unbacked_claim(out["reply"]) or policy.empty_words(
            out["reply"], asked, run.opted_out())
        if not problem and policy.outdated_quote(self.state.thread(run.id, mail["person_id"]), products, PRICES_CHANGED):
            problem = policy.says_unchanged(out["reply"])
        problem = problem or next((f"cites unknown evidence {e}" for e in out["evidence"] if e not in ids), None)
        if problem:
            run.trace("conversation", {"type": "draft", "text": out["reply"]}, policy.NEVER, "R5", problem, "refused")
        return problem is None

    async def _second_try(self, run, p, mail, sources, products, reply, ask, injected, slots, first) -> dict:
        """The draft broke a rule. One more draft with the reason; then a plain answer from code."""
        mid = mail["message_id"]
        out = await run.ask_agent("conversation", {**sources, "task": {
            **sources["task"], "your_last_draft_was_refused": "It held an amount or claim that is not in <products>, a "
            "promise, a time called agreed, or news about someone else. Write prices only as tokens, only list open "
            "times, and say you will ask the owner only when you fill discount_ask, pilot_quote or handoff."}}, f"mail:{mid}:second")
        # The first answer decides what happens next, so only its promises may be made.
        out = {**out, **{k: first.get(k) for k in ("discount_ask", "pilot_quote", "handoff")}}
        if self._sayable(run, out, products, mail, injected):
            return await self._say(run, f"reply:{mid}", p["person_id"], text=out["reply"], evidence=out["evidence"], **reply)
        parts = ["Thank you for your mail."]
        if ask:
            parts.append("I cannot agree to other terms myself, so I have asked the owner about your request.")
        elif first.get("handoff") and _OWNERS_TOPIC.search(mail["text"]):
            parts.append("The owner will answer this.")
        elif first.get("pilot_quote"):
            parts.append("The owner confirms every order.")
        elif policy.purchase_order_in(mail["text"]):
            parts.append("I have added your purchase order number to the order. The owner confirms every order.")
        parts.append(_product(products, p)["price_line"] or "The owner will confirm the price.")
        if slots and p["stage"] not in ("call_booked", "pilot_ordered"):
            parts.append("Open times for a call: " + "; ".join(s["in_words"] for s in slots[:3]) + ".")
        text = " ".join(parts) + "\n\n" + self._sender(run)
        return await self._say(run, f"reply:{mid}", p["person_id"], text=text, **reply)

    async def _opt_out(self, run: Run, p: dict, mail: dict) -> None:
        self.state.remember(run.id, "business", p["person_id"], "opt_out", {
            "identities": sorted(policy.identities(p)), "name": p["name"], "quote": policy.new_text(mail["text"])[:300]},
            f"mail:{mail['message_id']}", run.vtime)
        for a in self.state.actions(run.id, "new", "retry", "waiting"):
            if a["person_id"] == p["person_id"]:
                self.state.set_action(run.id, a["key"], state="refused")
        run.trace("conversation", {"type": "opt_out", "person": p["person_id"]}, policy.ACT, "R1",
                  "they asked not to be contacted; nothing more goes to them, not even a confirmation", "done")
        await run.set_stage(p["person_id"], "opted_out", "R1: they asked not to be contacted")

    async def _book(self, run: Run, p, slot, reply, out) -> bool:
        booked = [a for a in self.state.actions(run.id, "done") if a["type"] == "book_call" and a["person_id"] == p["person_id"]]
        if booked and booked[0]["args"]["slot_id"] != slot["slot_id"]:
            await run.hand_off(p["person_id"], f"they have a call booked and now want {slot['in_words']}")
            await self._say(run, f"reply:{reply['in_reply_to']}", p["person_id"], text="Thank you. The owner will confirm "
                            f"the change of time with you.\n\n{self._sender(run)}", **reply)
            return True
        also = (out["reply"].strip() + "\n\n") if out["intent"] == "question" else None
        a = run.action(f"call:{p['person_id']}:{slot['slot_id']}", "book_call", "conversation", p["person_id"],
                       slot_id=slot["slot_id"], start=slot["start"], in_words=slot["in_words"],
                       topic=f"Call with {p['name']}, {p['company']}", qualified=p["can_decide"] == 1,
                       subject=reply["subject"], in_reply_to=reply["in_reply_to"], also=also)
        a = await self._perform_and_follow(run, a)
        return a["state"] in ("done", "retry")

    def _wants_purchase_order(self, run: Run, products: dict, p: dict) -> bool:
        product = _product(products, p)
        held = policy.discovered("submit_order", policy.Facts(
            now=run.now, products=products, limits={}, never_contact=[], opted_out=[], thread=[],
            found=tuple(m["value"] for m in self.state.recall(run.id, "business", prefix="rule:")),
            order_amount=product["prices"].get(product["pilot_price"])))
        return bool(held and held.rule == "purchase-order")

    async def _order(self, run: Run, p: dict, quote: str, more: str = "") -> None:
        products, _v = await run.prices.current(run.vtime)
        pid = _product(products, p)["id"]
        if products[pid]["delivery_channel"] == "email" or not run.world.has("submit_order"):
            return await run.hand_off(p["person_id"], f"they ordered {pid} (\"{quote}\"), which has no order tool")
        note = f"{products[pid]['name']} pilot for {p['name']}, {p['company']}. They wrote: \"{quote}\""
        number = run.purchase_order(p["person_id"])
        if number:
            note += f" Purchase order number: {number}."
        a = run.action(f"order:{p['person_id']}:{pid}", "submit_order", "pilot-delivery", p["person_id"],
                       product_id=pid, note=note, why=f"They wrote: \"{quote}\". Role: {p['role']}.{more}"
                       + "".join(f" Rule to check: {m['value']}" for m in self.state.recall(run.id, "business", prefix="rule:")
                                 if re.search(r"\b(pilot|order|purchase)", m["value"], re.I)))
        a = await self._perform_and_follow(run, a)
        if a["state"] == "refused":
            await run.hand_off(p["person_id"], f"they ordered a pilot (\"{quote}\") and I may not place it: {json.loads(a['result'] or '{}').get('refused')}")
        elif json.loads(a["result"] or "{}").get("rule") == "max-pilots":
            await run.tell_owner(p["person_id"], f"An order waits: {json.loads(a['result'])['held']}")

    # ---- decisions and changes of the owner ------------------------------------------------------
    async def _decided(self, run: Run, payload: dict) -> str:
        approval = next((str(pick(d, "approval_id", "id")) for d in dicts(payload) if pick(d, "approval_id", "id")), None)
        decision = next((_decision(d) for d in dicts(payload) if _decision(d) is not None), None)
        a = next((x for x in self.state.actions(run.id, "waiting", "done", "refused", "rejected")
                  if approval and x["approval_id"] == approval), None)
        if a is None or decision is None or a["state"] != "waiting":
            why = "no action waits for this approval" if a is None or decision is None else "it was decided before"
            run.trace("lead", {"type": "decision", "approval_id": approval}, policy.NEVER, "R4", why, "refused")
            return f"ignored: {why}"
        await self._decide(run, a, decision)
        return f"{a['key']} {'approved' if decision else 'rejected'}"

    async def _decide(self, run: Run, a: dict, approved: bool) -> None:
        run.trace(a["agent"], {"type": "decision", "about": a["key"], "approved": approved}, policy.ACT, "owner",
                  f"approval {a['approval_id']}", "done")
        if a["type"] == "approve_template":
            self.state.put(run.id, f"template_ok:{a['args']['template']}", approved)
            self.state.set_action(run.id, a["key"], state="done" if approved else "rejected")
            for m in self.state.actions(run.id, "waiting"):
                if approved and m["args"].get("template") == a["args"]["template"] and m["type"] == "send_message":
                    await self._perform_and_follow(run, m)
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
                await run.hand_off(a["person_id"], f"the owner rejected {a['key']}")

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
        # Then the drafts: whatever was written on the old version is stopped.
        for a in self.state.actions(run.id, "waiting", "new", "retry"):
            if a["type"] in ("send_message", "submit_order"):
                await self._perform_and_follow(run, a)
        if understood.startswith("prices held"):
            await run.tell_owner("prices", f"{understood}. No message with a price goes out until you say which price it is.")
        return understood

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
            return f"call with {p['person_id']}: {status}"
        run.trace("conversation", {"type": "call_updated"}, policy.ACT, "-", "no call of ours", "refused")
        return "ignored: no call of ours"

    async def _delivery_updated(self, run: Run, payload: dict) -> str:
        wanted = {str(pick(d, "order_id", "id")) for d in dicts(payload) if pick(d, "order_id", "id")}
        for a in self.state.actions(run.id, "done"):
            if a["type"] == "submit_order" and json.loads(a["result"] or "{}").get("order_id") in wanted:
                await self._tell_order(run, a["person_id"])
                return f"order of {a['person_id']} checked with order_status"
        return "ignored: no order of ours"

    async def _tell_order(self, run: Run, person_id: str) -> int:
        """Tells the customer what order_status shows, once per state. The event's own words are not used."""
        shown = await run.order_shown(person_id)
        if not shown:
            return 0
        key = f"order-status:{shown['order_id']}:{shown['state']}:{shown['release']}"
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
def _fill(text: str, slots: dict) -> str:
    return re.sub(r"(?<!\{)\{([a-z_]+)\}(?!\})", lambda m: str(slots[m[1]]), text)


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


def _plain_opening(p: dict, product: dict, n: int, thread: list[dict]) -> str:
    """Written by code when the agent's opening made a claim. A follow-up brings the next piece of evidence."""
    company = p["company"] or "your team"
    if n == 0:
        return f"I am writing to ask whether our {product['name'].lower()} could be of use at {company}."
    said = " ".join(m["text"] for m in thread)
    new = next((e["claim"] for e in product["evidence"] if e["claim"] not in said), None)
    return new or f"This is message {n + 1} about our {product['name'].lower()} for {company}."

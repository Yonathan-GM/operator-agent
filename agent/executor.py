"""The one executor. It runs every agent (record -> context -> model -> checked answer) and carries
out every action (render -> policy check -> stop flag and send ledger -> world), and writes a trace
line for each step. Agents never touch the world: they return data, and code here acts on it."""
import asyncio
import hashlib
import json
import os
import re

from frontdoor.gate import Stopped, WriteUncertain

from . import claims, context, policy
from .discovery import advisers, ask_for_channel
from .model import ModelFailed
from .registry import PricesUnknown, render
from .world import Unbound, WorldRefused, WorldUnavailable, channels_in, dicts, leads_in, personas_in, pick

NO_MODEL = {"model": "none", "lane": "none", "paid": False, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
            "price_note": "no model call"}
NO_CONTEXT = {"sources": [], "tokens": 0}
STAGES = ("found", "contacted", "replied", "call_booked", "pilot_ordered", "declined", "dormant",
          "handed_to_owner", "opted_out")


TEAM_CHANNELS = ("approvals", "refund-approvals", "finance", "accounts", "refunds", "office-orders")  # the names in Sim Hours' contract document; tried only when nobody named one
NO_CHANNEL = "no mail channel of theirs"


class RunBudget:
    """What paid models may cost: in one run, whatever its length (registries/models.json), in one simulated day (rule
    R10, registries/owner.json) and in one real day (DAILY_SPEND_CAP_USD). Free models have no limit here."""

    def __init__(self, state, run_id, day=None, day_cap=None, real_cap=None):
        self.state, self.run_id, self.day, self.day_cap, self.real_cap = state, run_id, day, day_cap, real_cap
        self.why = ""  # the limit that stopped a paid call

    def hold(self, usd: float, cap: float) -> int | None:
        held = self.state.hold_paid(self.run_id, usd, cap, self.day, self.day_cap, self.real_cap)
        if held is None:
            self.why = (f"the run's cap of ${cap:g} for paid calls is reached" if self.state.paid(self.run_id) + usd > cap else
                        f"the limit of ${self.day_cap:g} for this simulated day is reached"
                        if self.day_cap is not None and self.state.paid(self.run_id, self.day) + usd > self.day_cap else
                        f"the limit of ${self.real_cap or 0:g} for a real day is reached")
        return held

    def settle(self, row: int, usd: float) -> None:
        self.state.settle_paid(row, usd)


def _no_secrets(data):
    """The answer without anything called a token, key or secret: traces are committed."""
    if isinstance(data, dict):
        return {k: "[removed]" if re.search(r"token|secret|password|api_?key", str(k), re.I) else _no_secrets(v) for k, v in data.items()}
    return [_no_secrets(x) for x in data] if isinstance(data, list) else data


class Run:
    """One event being worked on, for one run."""

    def __init__(self, ctx, state, world, registry, prices, model, trace):
        self.ctx, self.state, self.world, self.registry = ctx, state, world, registry
        self.id = ctx.session["run_id"]
        self.prices, self.model, self.tracer = prices, model, trace
        # An event taken up again later happens now, not when it first came.
        self.now = max(policy.when(ctx.event["virtual_now"]), policy.when(state.get(self.id, "latest") or ctx.event["virtual_now"]))
        state.put(self.id, "latest", self.now.isoformat())
        self.vtime = self.now.isoformat()
        self.day = self.now.date().isoformat()
        self.event_id = ctx.event["event_id"]
        self.trigger = f"{ctx.event['kind']}:{self.event_id}"
        self.done: list[str] = []
        self.open: list[str] = []      # why this event is not finished yet
        self.late = False              # whether the event is answered already, and only what can wait is left
        self.lost = 0                  # questions without an answer in a row, in this event (agent/discovery.py)
        self.asking = None             # the first questions to the owner's people, asked while the event is worked on
        self.answers = state.get(self.id, "answers") or []  # what they said so far, one list for everybody who asks
        self.calendar_down = False     # the calendar did not answer; not the same as a full one
        self._listed = None            # the world's channels, read once per event
        self.calls: list[str] = []     # the model of every call made for it

    # ---- trace -----------------------------------------------------------------
    def trace(self, agent, action, tier, rule, reason, outcome, call=None, manifest=None):
        c = {**NO_MODEL, **{k: v for k, v in (call or {}).items() if k in NO_MODEL}}
        self.tracer.write(run_id=self.id, trigger=self.trigger, virtual_now=self.vtime, agent=agent,
                          agent_version=self.registry.agents.get(agent, {}).get("version", "-"),
                          context=manifest or NO_CONTEXT, **c, action=action, tier=tier, rule=rule,
                          reason=reason or "-", outcome=outcome)
        if outcome == "done" and action.get("type") != "model_answer":
            self.done.append(action["type"])

    # ---- agents ------------------------------------------------------------------
    async def ask_agent(self, agent: str, sources: dict, key: str, complete=None) -> dict:
        """The agent's answer. Kept under `key` before anyone acts on it, so that after a crash the
        same answer is carried on with, instead of a new one that says something else."""
        kept = self.state.get(self.id, f"answer:{key}")
        if kept is not None:
            return kept
        record = self.registry.agents[agent]
        messages, manifest = context.build(record, sources)
        same = "cache:" + hashlib.sha256(json.dumps([agent, record["version"], messages]).encode()).hexdigest()
        seen = self.state.get(self.id, same)
        if seen is not None:  # the same reading was done before: no second call
            self.state.put(self.id, f"answer:{key}", seen)
            return seen
        budget = RunBudget(self.state, self.id, self.day, self.registry.owner["limits"]["model_usd_per_virtual_day"],
                           float(os.environ.get("DAILY_SPEND_CAP_USD", "1.50")))
        try:
            return await self._ask(record, messages, sources, complete, budget, key, same, manifest)
        finally:
            if budget.why:
                await self._limit_reached(budget.why)

    async def _limit_reached(self, why: str) -> None:
        """Rule R10: paid calls have stopped, free models go on, and the owner is told, once a day for each limit."""
        told = f"limit_told:{self.day}:{why}"
        if not self.state.get(self.id, told):
            self.trace("executor", {"type": "paid_model_call"}, policy.NEVER, "R10", why, "refused")
            await self.tell_owner("spending", f"R10: {why}. I have stopped paid model calls; free models go on, more slowly.")
            self.state.put(self.id, told, True)

    async def _ask(self, record, messages, sources, complete, budget, key, same, manifest) -> dict:
        agent, error = record["id"], "no answer"
        async for answer, call in self.model.ask(record, messages, sources, complete, budget=budget):
            if call is None and agent == "conversation":  # a prospect gets no incomplete answer: the same as no model
                self.trace(agent, {"type": "incomplete_answer_refused", "key": key}, policy.NEVER, "-", error, "refused")
                break
            if call is None:  # the best incomplete answer, after every lane was tried; for the lead and outreach, code fills what is missing
                self.state.put(self.id, f"answer:{key}", answer)
                self.trace(agent, {"type": "incomplete_answer_used", "key": key}, policy.ACT, "-", error, "done")
                return answer
            self.calls.append(call["model"])
            self.ctx.add_usage(call["tokens_in"], call["tokens_out"], call["cost_usd"])
            error = call.get("error")
            self.trace(agent, {"type": "model_answer", "key": key, "answer": answer}, policy.ACT, "-",
                       error or "answer fits the schema", "failed" if error else "done", call, manifest)
            if answer is not None:
                self.state.put(self.id, f"answer:{key}", answer)
                self.state.put(self.id, same, answer)
                return answer
        raise ModelFailed(f"{agent}: {error}")

    # ---- facts ---------------------------------------------------------------------
    def signature(self) -> str:
        return f"The automated operator agent of {self.state.get(self.id, 'sender')}"

    def limits(self) -> dict:
        """The owner's limits; what discovery found can only make them stricter."""
        own, found = dict(self.registry.owner["limits"]), self.state.get(self.id, "found_limits") or {}
        own["follow_up_business_days"] = max(own["follow_up_business_days"], found.get("gap") or 0)
        own["max_unanswered"] = min(own["max_unanswered"], found.get("max") or own["max_unanswered"])
        return own

    def never_contact(self) -> list[str]:
        return [m["value"] for m in self.state.recall(self.id, "business", "never_contact")]

    def opted_out(self) -> list[tuple[set, str]]:
        return [(set(m["value"]["identities"]), m["value"].get("name") or "")
                for m in self.state.recall(self.id, "business", prefix="opt_out")]

    def rules(self) -> list[str]:
        ours = [f"{r['id']}: {r['rule']}" for r in self.registry.owner["rules"]]
        return ours + [f"{m['value']} (said by {m['source']})"
                       for m in self.state.recall(self.id, "business", prefix="rule:")]

    def blocked(self, person: dict) -> bool:
        ids = policy.identities(person)
        return any(policy.same_person(ids, o) for o, _n in self.opted_out()) or bool(
            policy.excluded(person, self.never_contact()))

    def purchase_order(self, person_id: str) -> str | None:
        return next((m["value"] for m in self.state.recall(self.id, "work", person_id, "purchase_order")), None)

    def start_week(self, person_id: str) -> tuple[str, str] | None:
        """The week this person's pilot starts, and who said so: they, else the owner's brief, rules or pages. None: not known, so it is asked."""
        told = next((m for m in self.state.recall(self.id, "work", person_id, "start_week")), None)
        if told:
            return told["value"], "their words"
        ruled = policy.start_week_rule([self.state.get(self.id, "brief") or ""] + [m["value"] for m in self.state.recall(self.id, "business", prefix="rule:")])
        return (ruled, "the owner's rule") if ruled else None

    def order_needs(self, person_id: str, price: float | None) -> tuple[str, ...]:
        """What this world's order tool must be told and we do not know."""
        return tuple(what for what, field, known in (("price", "price_cents", price is not None), ("start week", "start_week", self.start_week(person_id)))
                     if not known and self.world.needs("submit_order", field))

    def theirs(self, person: dict | None) -> str:
        """What this person wrote and what the directory says about them; and the name we sign with."""
        p = person or {}
        about = [p.get(k) for k in ("name", "company", "role", "profile")] + [self.state.get(self.id, "sender")]
        wrote = [m["text"] for m in self.state.thread(self.id, p["person_id"]) if m["direction"] == "in"] if p else []
        return " ".join(str(x) for x in about + wrote if x)

    def their_words(self, person_id: str | None) -> tuple[list[str], tuple[str, ...]]:
        """What memory has from this person's own mails: each mail, and what they agreed to (agent/quoted.py)."""
        if not person_id:
            return [], ()
        wrote = [m["value"] for m in self.state.recall(self.id, "prospect", person_id, "wrote:")]
        agreed = [f"order of a pilot, a spec review: {m['value']}" for m in self.state.recall(self.id, "work", person_id, "ordered:")]
        agreed += [f"order of a pilot at the price ${m['value']['amount']:g}: {m['value']['quote']}" for m in self.state.recall(self.id, "work", person_id, "agreed:")]
        agreed += [f"call booked {x}" for x in self.calls_booked(person_id)] + [f"price agreed: {x}" for x in self.terms(person_id)]
        return wrote, tuple(agreed)

    def agreed_price(self, person_id: str, product_id: str) -> float | None:
        return next((m["value"]["amount"] for m in self.state.recall(self.id, "work", person_id, f"agreed:{product_id}")), None)

    def erased(self, person: dict) -> bool:
        """Whether this is somebody who asked us to forget them. Only fingerprints of who they were are left."""
        return any(all(i.startswith("sha256:") for i in o) and policy.same_person(policy.identities(person), o) for o, _n in self.opted_out())

    def approvals_of(self, key: str) -> list[str]:
        """Every approval request ever made about this action."""
        return [r["key"].split(":", 1)[1] for r in self.state.rows("SELECT key, value FROM kv WHERE run_id=? AND key LIKE 'approval_of:%'", self.id)
                if json.loads(r["value"]) == key]

    def terms(self, person_id: str | None) -> tuple[str, ...]:
        """What the owner agreed with this person beyond the price list, in the person's own words."""
        return tuple(m["value"] for m in self.state.recall(self.id, "work", person_id, "terms:")) if person_id else ()

    def calls_booked(self, person_id: str) -> list[str]:
        return [a["args"]["in_words"] for a in self.state.actions(self.id, "done") if a["type"] == "book_call" and a["person_id"] == person_id]

    async def open_slots(self) -> list[dict]:
        self.calendar_down = False
        try:
            data = await self.world.read("list_slots", owner=self.state.get(self.id, "owner_persona"))
            found = dicts(data)
        except (Unbound, WorldRefused, WorldUnavailable) as e:
            self.calendar_down = isinstance(e, WorldUnavailable)
            self.trace("executor", {"type": "list_slots"}, policy.ACT, "-", str(e), "failed")
            return []
        slots = [{"slot_id": str(pick(s, "slot_id", "id")), "start": pick(s, "start", "starts_at", "start_at", "time")}
                 for s in found if pick(s, "slot_id", "id") and pick(s, "start", "starts_at", "start_at", "time")
                 and str(pick(s, "status", default="open")).lower() in ("open", "free", "available")]
        first = json.loads(self.ctx.session["request"]).get("virtual_now")
        for i in [str(x) for d in found for x in (d.get("slots") if isinstance(d.get("slots"), list) else []) if isinstance(x, str)]:  # only ids
            start = policy.slot_start(i, first)
            if not start:
                self.trace("executor", {"type": "list_slots", "slot": i}, policy.ACT, "-", "its id does not say when it is, so it is not offered", "failed")
            elif policy.when(start) > self.now:  # the world goes on listing those of past days
                slots.append({"slot_id": i, "start": start})
        for s in slots:
            t = policy.when(s["start"])
            s["in_words"] = f"{t:%A} {t.day} {t:%B} {t:%Y} at {t:%H:%M}"
        return [s for s in slots if policy.when(s["start"]).year > 1970]  # a start that is no time cannot be offered

    async def order_shown(self, person_id: str) -> dict | None:
        """What order_status shows now, exactly; a missing release stays missing (rule R12)."""
        for a in self.state.actions(self.id, "done"):
            if a["type"] == "submit_order" and a["person_id"] == person_id:
                order_id = json.loads(a["result"]).get("order_id")
                data = await self.world.read("order_status", id=order_id)
                shown = next((d for d in dicts(data) if pick(d, "state", "status")), {})
                release = shown.get("release")
                if isinstance(release, dict):
                    release = release.get("version")
                return {"order_id": order_id, "state": str(pick(shown, "state", "status", default="unknown")),
                        "release": str(release) if release else None}
        return None

    # ---- actions --------------------------------------------------------------------
    def action(self, key, type_, agent, person_id, **args) -> dict:
        return self.state.add_action(self.id, key, type_, agent, person_id, args)

    def _set(self, a: dict, **fields) -> None:
        self.state.set_action(self.id, a["key"], **fields)

    async def perform(self, a: dict) -> dict:
        """Carries the action out if the policy lets it. Safe to call again at any time: a finished
        action does nothing, and every write has a key without time or attempt in it."""
        a = self.state.action(self.id, a["key"])
        if a["state"] in ("done", "refused", "rejected"):
            return a
        person = self.state.prospect(self.id, a["person_id"]) if a["person_id"] else None
        shown = {"type": a["type"], "key": a["key"], "to": (person or {}).get("email")}
        try:
            if a["type"] == "send_message" and self.state.get(self.id, "unread_rules"):
                raise PricesUnknown("the owner changed something that no model has read yet")
            products, version = await self.prices.current(self.vtime)
            if a["type"] == "send_message":
                rendered = render(a["args"]["text"], products)
                if a["state"] == "waiting" and a["registry_version"] not in (None, version):
                    self.trace(a["agent"], {**shown, "text": a["args"].get("rendered")}, policy.WAIT, "R4",
                               f"drafted on registry version {a['registry_version']}, now {version}",
                               "superseded")
                    self._set(a, approval_id=None, approved_text=None, state="new")
                a["args"]["rendered"] = shown["text"] = rendered
            if a["type"] == "submit_order":
                x = products.get(a["args"].get("product_id")) or {}
                price = x.get("prices", {}).get(x.get("pilot_price"))
                if a["args"].get("amount") not in (None, price):  # what the owner was asked or said yes to was another price
                    self._set(a, approval_id=None, approved_text=None, **({"state": "retry"} if a["state"] == "waiting" else {}))
                a["args"]["amount"] = price
            self._set(a, args=a["args"], registry_version=version)
            facts = await self._facts(a, products)
        except (PricesUnknown, WorldUnavailable, WorldRefused, Unbound) as e:
            self._set(a, state="retry" if a["state"] == "new" else a["state"])
            self.trace(a["agent"], shown, policy.WAIT, "R4", f"cannot check it now: {e}", "held")
            self.open.append(f"{a['type']} is held: {e}")
            return self.state.action(self.id, a["key"])
        verdict = policy.check(a, person, facts)
        if verdict.tier == policy.NEVER:
            self._set(a, state="refused", result={"refused": verdict.reason})
            self.trace(a["agent"], shown, verdict.tier, verdict.rule, verdict.reason, "refused")
        elif verdict.tier == policy.HOLD:
            if (json.loads(a["result"] or "{}")).get("held") != verdict.reason:  # said once, not every tick
                self.trace(a["agent"], shown, verdict.tier, verdict.rule, verdict.reason, "held")
            self._set(a, state="retry", result={"held": verdict.reason, "rule": verdict.rule, "amount": facts.order_amount})
            if verdict.rule == "price-agreed" and not facts.owner_approved:  # an approval given for the old price is not one for the new
                self._set(a, approval_id=None, approved_text=None)
        elif verdict.tier == policy.WAIT:
            await self._wait_for_owner(self.state.action(self.id, a["key"]), verdict, shown, facts)
        else:
            await self._carry_out(a, person, verdict, shown, facts.order_amount)
        return self.state.action(self.id, a["key"])

    async def _facts(self, a, products) -> policy.Facts:
        now = self.state.action(self.id, a["key"])
        order = await self.order_shown(a["person_id"]) if a["type"] == "send_message" else None
        approved = now["approved_text"]
        open_slots = [s["slot_id"] for s in await self.open_slots()] if a["type"] == "book_call" else []
        if a["type"] == "book_call" and self.calendar_down:
            raise WorldUnavailable("the calendar cannot be read now")
        if self.ctx.gate.store.write_state(self.id, a["key"]) in ("pending", "unknown"):
            open_slots.append(a["args"].get("slot_id"))  # taken perhaps by our own earlier attempt
        product = products.get(a["args"].get("product_id")) or {}
        ordered = [x for x in self.state.actions(self.id, "done", "erased") if x["type"] == "submit_order"]
        price = product.get("prices", {}).get(product.get("pilot_price"))
        yes = next((m["source"].removeprefix("mail:") for m in self.state.recall(self.id, "work", a["person_id"], f"agreed:{a['args'].get('product_id')}")), "") if a["type"] == "submit_order" else ""
        return policy.Facts(
            **(self.order_facts(a["person_id"], a["args"]["product_id"], products, a["args"].get("mail"), yes, a["args"].get("in_force")) if a["type"] == "submit_order" else {}),
            needs=self.order_needs(a["person_id"], price) if a["type"] == "submit_order" else (),
            found=tuple(m["value"] for m in self.state.recall(self.id, "business", prefix="rule:")),
            purchase_order=self.purchase_order(a["person_id"]) if a["person_id"] else None,
            order_amount=product.get("prices", {}).get(product.get("pilot_price")), pilots=len(ordered),
            now=self.now, products=products, limits=self.limits(), never_contact=self.never_contact(),
            opted_out=self.opted_out(), thread=[  # without this very message, if a crash came right after it went out
                m for m in self.state.thread(self.id, a["person_id"]) if m["message_id"] != f"sent:{a['key']}"],
            theirs=self.theirs(self.state.prospect(self.id, a["person_id"]) if a["person_id"] else None),
            wrote=self.their_words(a["person_id"])[0], agreed=self.their_words(a["person_id"])[1],
            # Terms of their own replace the price list: the owner sees both in the order and decides.
            agreed_price=None if a["type"] != "submit_order" else product.get("prices", {}).get(product.get("pilot_price")) if self.terms(
                a["person_id"]) else self.agreed_price(a["person_id"], a["args"].get("product_id")),
            terms=self.terms(a["person_id"]), signature=self.signature(), template_approved=self.state.get(self.id, f"template_ok:{a['args'].get('template')}", False),
            owner_approved=approved is not None and approved == self._approvable(now),
            lead_busy=self.lead_busy(a["person_id"]) if a["type"] == "send_message" else "", open_slots=tuple(open_slots), unchecked=self.unchecked() if a["type"] == "submit_order" else (), small_company=self.small_company(a["person_id"]),
            release=(order or {}).get("release"), has_order=order is not None)

    def lead_busy(self, person_id: str) -> str:
        """Why nobody at this lead gets a cold mail now: a colleague is with the owner, has a call or an order. A mail to one of them would also set the lead's one stage back."""
        lead = self.lead(person_id)
        for p in self.state.prospects(self.id) if lead else []:
            if p["person_id"] != person_id and self.lead(p["person_id"]) == lead and (p["stage"] in ("handed_to_owner", "call_booked", "pilot_ordered") or any(
                    a["type"] == "submit_order" and a["person_id"] == p["person_id"] for a in self.state.actions(self.id, "new", "retry", "waiting"))):
                return f"their colleague {p['person_id']} is {p['stage'].replace('_', ' ')} or has an open order: no cold mail to this company now"
        return ""

    def small_company(self, person_id: str | None) -> bool:
        """Whether the owner's rules want a written approval for a company of this size. A size we do not know is not held against anybody."""
        p = self.state.prospect(self.id, person_id) if person_id else None
        size = re.search(r"\ba team of (\d+)", str((p or {}).get("profile")))
        under = policy.approval_under([m["value"] for m in self.state.recall(self.id, "business", prefix="rule:")]) if size else None
        return bool(under) and int(size[1]) < under

    def company_size(self, person_id: str) -> int | None:
        """The smaller of what the CRM says and what they say themselves."""
        said = [int(n) for n in re.findall(r"\ba team of (\d+)", str((self.state.prospect(self.id, person_id) or {}).get("profile")))]
        for m in self.state.thread(self.id, person_id):
            if m["direction"] == "in":
                said += [int(a or b) for a, b in re.findall(r"\b(\d{1,6})[- ](?:person|people|employee|engineer)s?\b|\bteam of (\d{1,6})\b", policy.new_text(m["text"]))]
        return min(said, default=None)

    def order_facts(self, person_id: str, product_id: str, products: dict, order_mail: str, yes_mail: str, in_force: float | None = None) -> dict:
        """What decides whether the owner's standing approval covers an order (agent/policy.py, exception), each read from its one source."""
        text = lambda mid: (self.state.one("SELECT text FROM mails WHERE run_id=? AND message_id=? AND person_id=?", self.id, mid, person_id) or {"text": ""})["text"]  # noqa: E731
        rule = next((r for r in self.registry.owner["rules"] if r["id"] == "R13"), None)
        others = tuple({str(p["name"]).split()[0] for p in self.state.prospects(self.id) if p["person_id"] != person_id and p["name"] and str(p["name"])[0].isupper()})
        asked, condition = re.fullmatch(r"asked:(.+):answer", yes_mail), ()  # the answer of a colleague who decides (agent/loop.py, _ask_decider)
        first = self.state.one("SELECT * FROM mails WHERE run_id=? AND message_id=? AND person_id<>?", self.id, asked[1], person_id) if asked else None
        if first:
            by, week = self.state.prospect(self.id, first["person_id"]) or {}, self.start_week(person_id)
            condition = policy.condition_met(text(yes_mail), week[0] if week else "", self.agreed_price(person_id, product_id) or 0, f"{by.get('name')} {by.get('role')}", first["subject"] or "", first["text"]) or ()
        plain = policy.own_order(text(order_mail), in_force, str((self.state.prospect(self.id, person_id) or {}).get("name") or ""), others)
        return {"condition": condition, "own_order": plain and in_force == (products.get(product_id) or {}).get("prices", {}).get((products.get(product_id) or {}).get("pilot_price")),
                "company": (self.state.prospect(self.id, person_id) or {}).get("company") or "", "standing": f"\"{rule['statement']}\" ({rule['source']})" if rule else "", "brief_price": self.prices.in_the_brief(products, product_id),
                "order_mails": (text(order_mail), text(yes_mail)), "size": self.company_size(person_id), "asked_owner": bool(self.approvals_of(f"order:{person_id}:{product_id}")),
                "others": others,
                "pages": (self.state.get(self.id, "brief") or "", *(m["value"]["text"] for m in self.state.recall(self.id, "business", "policy", "page:")))}

    def unchecked(self) -> tuple[str, ...]:
        """Whom the owner's pages want asked before a start date is promised, while nobody has asked them (agent/discovery.py, ask_advisers)."""
        return () if self.state.get(self.id, "advice:start") else tuple(p["person_id"] for p in advisers(self, "start"))

    @staticmethod
    def _approvable(a) -> str:
        """What an approval is for: this text, or this order at this price in this week. Anything else is not approved."""
        if a["type"] == "submit_order":
            return json.dumps({k: a["args"].get(k) for k in ("order_id", "product_id", "start_week", "amount", "quote")}, sort_keys=True)
        return a["args"].get("rendered") or json.dumps(a["args"], sort_keys=True)

    async def _wait_for_owner(self, a, verdict, shown, facts) -> None:
        if verdict.rule == "R6":  # the template is what needs the approval, once for everybody
            self._set(a, state="waiting")
            self.trace(a["agent"], shown, verdict.tier, verdict.rule, verdict.reason, "waiting")
            await self.ask_owner_for_template(a["args"]["template"])
            return
        if a["state"] == "waiting" and a["approval_id"]:
            return
        kind = {"submit_order": "pilot_order"}.get(a["type"]) or \
            ("discount" if a["args"].get("purpose") == "discount" else "message")
        amount = round(facts.order_amount * 100) if a["type"] == "submit_order" and facts.order_amount is not None else None
        unsaid = "The customer has not said yes to this price yet and is asked; I place nothing before they have. " if a["type"] == "submit_order" and facts.agreed_price != facts.order_amount and not facts.own_order else ""
        order = f"Our number for this order: {a['args']['order_id']}. " if a["args"].get("order_id") else ""
        approval = await self.request_approval(
            kind, a["key"], a["agent"], a["person_id"], a["args"].get("rendered") or a["args"].get("note") or a["key"],
            f"{verdict.rule}: {verdict.reason}. {unsaid}{order}{a['args'].get('why') or ''}".strip(),
            f"approval:{a['key']}:v{a['registry_version']}" + (f":{a['args']['start_week']}" if a["args"].get("start_week") else ""), amount or 0)
        self._opened(a["key"], f"{kind.replace('_', ' ')} for {shown['to'] or a['person_id']}")
        if approval:  # stays when a new price clears approval_id: a no to this request is a no to the order
            self.state.put(self.id, f"approval_of:{approval}", a["key"])
        self._set(a, state="waiting", approval_id=approval)
        self.trace(a["agent"], shown, verdict.tier, verdict.rule, verdict.reason, "waiting")

    async def ask_before_price(self, a: dict) -> None:
        """An order without a known price goes to the owner at once, who is asked for the price. A yes to it places nothing: the customer must agree to the price first, and
        then the order goes to the owner again with its amount. A no is final."""
        if self.state.get(self.id, f"asked_early:{a['key']}"):
            return
        why = "No price is known for it (amount 0 stands for that): please tell me the price."
        approval = await self.request_approval("pilot_order", a["key"], a["agent"], a["person_id"], a["args"]["note"],
                                               f"R7: an order without a known price waits for the owner. {why} {a['args'].get('why') or ''}".strip(),
                                               f"approval:{a['key']}:no-price:{a['args'].get('start_week')}", 0)
        if approval:
            self.state.put(self.id, f"approval_of:{approval}", a["key"])
            self.state.put(self.id, f"asked_early:{a['key']}", approval)

    def _opened(self, key: str, what: str) -> None:
        """An open action: something only the owner can decide. It stays on record until it is decided (_remind_owner, agent/loop.py)."""
        if not any(m["value"]["state"] == "open" for m in self.state.recall(self.id, "work", "owner", f"open:{key}") if m["key"] == f"open:{key}"):
            self.state.remember(self.id, "work", "owner", f"open:{key}", {"state": "open", "what": what, "asked": self.vtime}, self.trigger, self.vtime)
            self.trace("lead", {"type": "open_action", "about": key, "text": what}, policy.ACT, "-", "waits for the owner's decision", "done")

    async def request_approval(self, kind, about, agent, person_id, text, reason, key, amount=0) -> str | None:
        """The one place that writes to the owner's approval queue. The subject is the lead's id as the world's CRM shows it and nothing else (notice of Sim Hours' staff,
        26 Dec 2026); what it is about stands in the reason. Without a lead nothing is asked now, and the action goes on waiting."""
        subject = self.lead(person_id)
        shown = {"type": "request_approval", "kind": kind, "about": about, "subject": subject}
        if not subject:
            self.trace(agent, shown, policy.ACT, "-", "not asked yet: the world has told us no lead of this person", "failed")
            return None
        if not self.world.takes("request_approval", "text"):  # the owner must see what they approve
            reason = f"{reason[:900]}\n\n{text}"[:1900]
        try:
            result = await self._to_team("request_approval", key, kind=kind, subject=subject[:200],
                                         text=text[:1900], reason=reason[:1900], amount=amount)
        except (Unbound, WorldRefused, WorldUnavailable, WriteUncertain) as e:
            self.trace(agent, shown, policy.ACT, "-", str(e), "failed")
            return None  # still waits; the next tick asks again
        approval = next((str(pick(d, "approval_id", "id")) for d in dicts(result)
                         if pick(d, "approval_id", "id")), None)
        self.trace(agent, {**shown, "approval_id": approval}, policy.ACT, "-", reason, "done")
        return approval

    async def ask_owner_for_template(self, template_id: str) -> None:
        t = self.registry.templates[template_id]
        key = f"template:{template_id}@{t['version']}"
        a = self.action(key, "approve_template", t["agent"], None, template=template_id)
        if a["state"] in ("rejected", "done") or (a["state"] == "waiting" and a["approval_id"]):
            return
        said = next((m["value"] for m in self.state.recall(self.id, "business", prefix="rule:") if policy.only_exceptions(m["value"])), None)
        if said:  # the owner takes no such requests: not sent again, and without a yes the template is not used
            self._set(a, state="rejected")
            self.trace(t["agent"], {"type": "request_approval", "kind": "template", "about": key}, policy.NEVER, "R6", f"not asked: the owner said {said[:200]!r}", "refused")
            return
        first = next((m["person_id"] for m in self.state.actions(self.id, "waiting") if m["type"] == "send_message" and m["args"].get("template") == template_id and self.lead(m["person_id"])), None)
        if not first:
            return  # nobody whose lead we know waits for it: asked at a later event
        approval = await self.request_approval("template", key, t["agent"], first, t["subject"] + "\n\n" + t["body"],
                                               f"R6: first use of the message template {template_id}, for this lead first", f"approval:{key}")
        self._opened(key, f"message template {template_id}")
        self._set(a, state="waiting", approval_id=approval)

    async def _carry_out(self, a, person, verdict, shown, price=None) -> None:
        try:
            if a["type"] == "send_message":
                result = await self._send(a, person)
            elif a["type"] == "book_call":
                result = await self.world.write(self.ctx, "book_call", a["key"], slot=a["args"]["slot_id"],
                                                start=a["args"]["start"], to=person["email"] or person["person_id"],
                                                lead=self.lead(a["person_id"]),
                                                topic=a["args"]["topic"])
            else:
                result = await self.world.write(self.ctx, "submit_order", a["key"], lead=self.lead(a["person_id"]), product=a["args"]["product_id"],
                                                to=person["email"] or person["person_id"],
                                                client=person["company"] or person["name"], text=a["args"]["note"][:1900], order=a["args"].get("order_id"),
                                                start_week=a["args"].get("start_week"), approval=a["approval_id"],
                                                price_cents=None if price is None else round(price * 100))
        except (WorldRefused, Unbound) as e:
            self._set(a, state="refused", result={"error": str(e)[:300]})
            self.trace(a["agent"], shown, verdict.tier, verdict.rule, f"the world refused: {e}", "failed")
            return
        except (WorldUnavailable, WriteUncertain) as e:
            self._set(a, state="retry", result=None)  # same key next time, so it cannot happen twice; what held it before holds it no more (_until_it_works, agent/loop.py)
            self.trace(a["agent"], shown, verdict.tier, verdict.rule, f"outcome unknown: {e}", "retry later")
            self.open.append(f"{a['type']} did not go through: {type(e).__name__}")
            return
        found = next((d for d in dicts(result) if d), {})
        keep = {"order_id": pick(found, "order_id", "id", default=a["args"].get("order_id") if a["type"] == "submit_order" else None), "booking_id": pick(found, "booking_id", "call_id", "id")}
        self._set(a, state="done", result={k: str(v) for k, v in {**keep, "rule": verdict.rule if verdict.rule == "R13" else None}.items() if v})
        self.trace(a["agent"], shown, verdict.tier, verdict.rule, verdict.reason, "done")

    async def _send(self, a, person):
        args = a["args"]
        text, to = args["rendered"], person["email"] or person["person_id"]
        if args.get("in_reply_to") and self.world.has("reply_message"):
            result = await self.world.write(self.ctx, "reply_message", a["key"], in_reply_to=args["in_reply_to"],
                                            to=to, subject=args["subject"], text=text)
        else:
            result = await self.world.write(self.ctx, "send_message", a["key"], channel=await self._channel(person), evidence=await self._evidence_refs(args) or None,
                                            to=to, payload={"subject": args["subject"], "text": text},
                                            subject=args["subject"], text=text, format="text")
        self.state.add_mail(self.id, f"sent:{a['key']}", person["person_id"], "out", args["subject"], text,
                            self.vtime, args["purpose"])
        # What we said that binds us, word for word: it is never summarised (survives any cut).
        promises = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text)
                    if re.search(r"[$€£]\d|\bwill\b|\bbooked\b", s) and "write again" not in s]
        for n, sentence in enumerate(promises):
            self.state.remember(self.id, "work", person["person_id"], f"said:{a['key']}:{n}", sentence,
                                f"sent:{a['key']}", self.vtime)
        return result

    async def _evidence_refs(self, args: dict) -> list[str]:
        """The ids on the owner's evidence page of what this message cites or says, for a world that wants them with it."""
        products, _v = await self.prices.current(self.vtime) if self.world.takes("send_message", "evidence") else ({}, 0)
        listed = {e["id"]: e["claim"] for p in products.values() for e in p.get("evidence", []) if e.get("page")}
        return [i for i, claim in listed.items() if i in (args.get("evidence") or []) or claims.says(args["rendered"], claim)]

    async def view(self) -> dict:
        """What the world's `view` answers: whom we can contact, and channels and leads if it lists them. Read at the start of the session and once a virtual day; the whole
        answer goes into the trace, and again when anything but its clock has changed. Kept in the process only, so nothing about a person stays behind when they are erased."""
        if self.world.seen is None or self.world.seen[0] != self.day:
            data = await self.world.read("view")
            people, channels, leads = personas_in(data), channels_in(data), leads_in(data)
            self.world.seen = (self.day, data)
            digest = hashlib.sha256(json.dumps([people, channels, leads], sort_keys=True, default=str).encode()).hexdigest()
            if self.state.get(self.id, "view_digest") != digest:
                self.state.put(self.id, "view_digest", digest)
                gone = [p["person_id"] for p in people if self.erased(p)]  # nobody who asked to be forgotten is written down again
                people, data = [p for p in people if p["person_id"] not in gone], "left out: it names somebody we erased" if gone else data
                self.trace("executor", {"type": "view", "personas": [p["person_id"] for p in people], "channels": [c["channel_id"] for c in channels], "leads": [d["lead_id"] for d in leads], "answer": _no_secrets(data)},
                           policy.ACT, "-", f"the world lists {len(people)} people we can contact, {len(channels)} channels and {len(leads)} leads", "done")
        return self.world.seen[1]

    def seen(self) -> dict:
        """The last answer of `view`; empty if it was not read yet."""
        return self.world.seen[1] if self.world.seen else {}

    async def _list_channels(self) -> list[dict]:
        """The channels of the world's channel list and of its view, one record for each."""
        if self._listed is None:
            found = {c["channel_id"]: c for c in channels_in(await self._viewed())}
            if self.world.has("list_channels"):
                try:
                    for c in dicts(await self.world.read("list_channels")):
                        cid = str(pick(c, "channel_id", "id") or "")
                        found[cid or f"-{len(found)}"] = {**found.get(cid, {}), **c}
                except (WorldRefused, WorldUnavailable):
                    if not found:
                        raise
            self._listed = list(found.values())
        return self._listed

    async def _viewed(self) -> dict:
        """The view for whoever can do without it."""
        try:
            return await self.view() if self.world.has("view") else {}
        except (WorldRefused, WorldUnavailable):
            return self.seen()

    async def _channel(self, person: dict) -> str | None:
        """The mail channel for this person: the one their mail came in on, their own, or one that belongs to nobody. Never another person's."""
        if not self.world.has("list_channels") and not channels_in(await self._viewed()):
            return None
        mails = [str(pick(c, "channel_id", "id")) for c in await self._list_channels() if pick(c, "channel_id", "id")
                 and "mail" in json.dumps([c.get("kind"), c.get("type"), pick(c, "channel_id", "id")]).lower()]
        me, others = person["person_id"], [p["person_id"] for p in self.state.prospects(self.id) if p["person_id"] != person["person_id"]]
        fields = {str(pick(c, "channel_id", "id")): {str(v).lower() for k, v in c.items() if isinstance(v, str)} | {str(x).lower() for v in c.values() if isinstance(v, list) for x in v} for c in await self._list_channels()}
        of = lambda who, c: who.lower() in fields.get(c, ()) or bool(re.match(rf"{re.escape(who)}([._-]|$)", c, re.I) or self.lead(who) and re.match(rf"{re.escape(self.lead(who))}[._-]e?mail", c, re.I))  # noqa: E731
        owner = self.state.get(self.id, "owner_persona")
        came = self.state.get(self.id, f"channel_of:{me}")
        found = [c for c in mails if c == came] + [c for c in mails if of(me, c)] + [c for c in mails if not any(of(o, c) for o in others) and not (owner and of(owner, c))]
        if found:
            return found[0]
        for c in mails if self.world.takes("read_inbox", "channel") else []:
            try:
                got = dicts(await self.world.read("read_inbox", channel=c))
            except (Unbound, WorldRefused, WorldUnavailable):
                continue
            if any(str(pick(d, "from", "sender", "from_person", "person_id", "from_id")).lower() == me.lower() for d in got):
                self.state.put(self.id, f"channel_of:{me}", c)
                return c
        raise Unbound(NO_CHANNEL)

    # ---- the owner's side ----------------------------------------------------------------
    def lead(self, person_id: str) -> str | None:
        """What the world's pipeline calls this person: the id of their lead, as the world's list or its event gave it. Never made from the person's id: None if a world with
        leads has told us none. A world without leads keeps people themselves."""
        known = self.state.get(self.id, f"lead:{person_id}")
        return known or (None if any(self.world.takes(op, "lead") for op in ("submit_order", "book_call", "record_colleague")) else person_id)

    async def write_or_keep(self, op: str, key: str, shown: dict, reason: str, rule: str = "-", person: str | None = None, **ours) -> bool:
        """A write that must reach the world's records in the end: if the world cannot take it now, it waits on disk and goes out at a later event under the same
        key (_kept_writes, agent/loop.py). For one person they stay in order. Raises only if the world says no. Returns whether it is there now."""
        item = {"do": "write", "op": op, "key": key, "shown": shown, "reason": reason, "rule": rule, "person": person, "ours": ours}
        before = any(x["do"] == "write" and x["person"] == person for _k, x in self.state.later(self.id))
        try:
            if before or person and self.lead(person) is None and self.state.get(self.id, "people_open"):
                raise WorldUnavailable("it waits behind an earlier write" if before else "the list of leads could not be read yet")
            await self._write_kept(item)
            self.trace("executor", shown, policy.ACT, rule, reason, "done")
            return True
        except (WorldUnavailable, WriteUncertain) as e:
            self.state.put_later(self.id, item)
            self.trace("executor", shown, policy.ACT, rule, f"{reason} (kept for later: {e})", "retry later")
            return False

    async def _write_kept(self, item: dict) -> None:
        ours = {"reason" if k == "reason_" else "person" if k == "colleague" else k: v for k, v in item["ours"].items()}
        if item["person"]:
            lead = self.lead(item["person"])
            if lead is None:
                raise Unbound("the world has told us no lead of this person")
            ours["lead" if item["op"] in ("record_colleague", "create_quote") else "person"] = lead
        await self.world.write(self.ctx, item["op"], item["key"], **ours)

    async def write_kept(self, item: dict) -> bool:
        """Tries a kept write again. Returns whether it is finished."""
        try:
            await self._write_kept(item)
            self.trace("executor", item["shown"], policy.ACT, item["rule"], f"{item['reason']} (kept from an earlier event)", "done")
        except (WorldUnavailable, WriteUncertain) as e:
            if isinstance(e, WorldUnavailable) or self.world.takes(item["op"], "key"):
                return False
            self.trace("executor", item["shown"], policy.ACT, item["rule"], f"only in our own records: {e}", "recorded")
        except (WorldRefused, Unbound) as e:
            self.trace("executor", item["shown"], policy.ACT, item["rule"], f"only in our own records: {e}", "recorded")
        return True

    async def _channels(self) -> list[str]:
        """The ids of the chat channels the world lists that belong to the owner's side, not to a prospect."""
        try:
            listed = await self._list_channels()
        except (Unbound, WorldRefused, WorldUnavailable):
            return []
        prospects = [p["person_id"].lower() for p in self.state.prospects(self.id)]
        ids = [str(pick(c, "channel_id", "id")) for c in listed if pick(c, "channel_id", "id") and re.search(
            r"slack|chat", f"{c.get('kind')} {c.get('channel_kind')} {c.get('type')} {pick(c, 'channel_id', 'id')}", re.I)]
        return [i for i in ids if not any(p in i.lower() for p in prospects)]

    async def _to_team(self, op: str, key: str, **ours):
        """A write to the owner's team chat. If the world's view lists its channels, one of those is used and no other name is tried. Else: the name that works comes first, then what the owner's side said or wrote (note_channel). If nobody
        named one, the owner is asked, after the answer to the event; only then the names in Sim Hours' contract document are tried. Channels of the world's own list are
        not of the team chat. Every channel has its own key, because the world answers a refused key from memory, whatever channel comes with it."""
        if not self.world.takes(op, "channel"):
            return await self.world.write(self.ctx, op, key, **ours)

        listed = [c["channel_id"] for c in sorted(channels_in(await self._viewed()), key=lambda c: "approv" not in f"{c['channel_id']} {c['kind']}".lower())
                  if re.search(r"team[ _-]?chat|approv", f"{c['channel_id']} {c['kind']}", re.I)]

        first = [c for c in listed if "approv" in c.lower()] if op == "request_approval" else []

        def names():
            unknown = self.state.get(self.id, "chat_unknown") or []
            said = (self.state.get(self.id, f"team_key:{key}"), self.state.get(self.id, "chat_channel"), self.state.get(self.id, "approval_channel"))
            return [x for x in dict.fromkeys((*first, *(x for x in said if x in listed), *listed, *said) if listed else said) if x and x not in unknown]
        if not names() and not listed and self.asking is not None and self.late:
            await asyncio.wait([self.asking])
        if not names() and not listed:
            if not self.late:
                raise Unbound("no team chat channel is known yet: the owner is asked after the answer to this event")
            if self.world.has("ask_person") and self.world.has("view"):
                await ask_for_channel(self)
        tried = []
        while channel := next((x for x in (*names(), *(() if listed else TEAM_CHANNELS)) if x not in (self.state.get(self.id, "chat_unknown") or [])), None):
            self.state.put(self.id, f"team_key:{key}", channel)  # if the outcome stays unknown, the same channel and key come again
            try:
                result = await self.world.write(self.ctx, op, f"{key[:140]}:{channel}"[:200], channel=channel, **ours)
            except WorldRefused as e:
                if "channel" not in str(e):
                    raise
                tried.append(channel)
                self.state.put(self.id, "chat_unknown", [*(self.state.get(self.id, "chat_unknown") or []), channel])
                self.trace("lead", {"type": "team_channel", "channel": channel}, policy.ACT, "-", str(e), "failed")
                continue
            self.state.put(self.id, "chat_channel", channel)
            return result
        raise Unbound(f"no team chat channel we know the name of exists (tried {', '.join(self.state.get(self.id, 'chat_unknown') or [])})")

    async def _to_owner(self, key: str, text: str) -> None:
        """The owner's own chat channel, as the world lists it: where a note goes that the team chat does not take."""
        owner = self.state.get(self.id, "owner_persona")
        mine = [c for c in await self._channels() if owner and owner.lower() in c.lower()]
        if not mine:
            raise Unbound("the world lists no chat channel of the owner")
        await self.world.write(self.ctx, "send_message", f"{key[:190]}:chat", channel=mine[0], to=owner, payload={"text": text}, text=text, format="text")

    async def record_opt_outs(self) -> None:
        """Opt-outs also go into the world's CRM, where it keeps them. Ours hold whether or not that works."""
        for person_id in self.state.get(self.id, "opt_outs_to_record") or []:
            shown = {"type": "record_opt_out", "person": person_id}
            try:
                await self.world.write(self.ctx, "record_opt_out", f"opt_out:{person_id}"[:200], person=person_id, reason="They asked not to be contacted.")
                self.trace("executor", shown, policy.ACT, "R1", "recorded in the world's CRM", "done")
            except (WorldUnavailable, WriteUncertain) as e:
                self.open.append(f"an opt-out is not in the world's CRM yet: {e}")
                continue
            except (WorldRefused, Unbound) as e:
                self.trace("executor", shown, policy.ACT, "R1", f"only in our own records: {e}", "recorded")
            self.state.put(self.id, "opt_outs_to_record", [x for x in self.state.get(self.id, "opt_outs_to_record") if x != person_id])

    async def set_stage(self, person_id: str, stage: str, reason: str, anew=False) -> None:
        """anew: the stage stays, its reason is a new one (rule R10: a hand-off states the concrete reason)."""
        p = self.state.prospect(self.id, person_id)
        if not p or p["stage"] == stage and not anew or p["stage"] == "opted_out":
            return
        self.state.set_prospect(self.id, person_id, stage=stage)
        allowed, lead = self.world.choices("set_stage", "stage"), self.lead(person_id)
        # The world's pipeline has no word for "replied": for it they are contacted. A call or an order before that is refused there.
        there = "contacted" if stage == "replied" and allowed and stage not in allowed else stage
        shown = {"type": "set_stage", "person": person_id, "stage": there}
        if self.colleague_opted_out(person_id):  # one lead, two people: the opt-out of the other stays on it
            return self.trace("executor", shown, policy.ACT, "R1", f"{reason} (only in our own records: a colleague at the same lead opted out)", "recorded")
        if there != stage and self.state.get(self.id, f"crm_stage:{lead}") and not anew:
            return self.trace("executor", shown, policy.ACT, "-", f"{reason} (the pipeline has them already)", "recorded")
        try:
            await self.write_or_keep("set_stage", f"stage:{person_id}:{stage}:{self.event_id}"[:200], shown, reason, person=person_id, stage=there, reason_=reason[:500])
            self.state.put(self.id, f"crm_stage:{lead}", there)
        except (Unbound, WorldRefused) as e:
            self.trace("executor", shown, policy.ACT, "-", f"{reason} (only in our own records: {e})", "recorded")

    def colleague_opted_out(self, person_id: str) -> bool:
        """Whether somebody else of the same lead opted out. This person may still be answered, and only this person."""
        lead = self.state.get(self.id, f"lead:{person_id}")
        return bool(lead) and any(p["person_id"] != person_id and p["stage"] == "opted_out" and self.lead(p["person_id"]) == lead for p in self.state.prospects(self.id))

    async def record_colleague(self, person_id: str, text: str, mail: str) -> None:
        """Somebody wrote whose colleague opted out: the world's CRM keeps that they came to us on their own. Once for this person, whatever else they write: in run 01a2af7f the
        key named the mail, so their second mail made a second record."""
        if not self.colleague_opted_out(person_id) or not self.world.has("record_colleague") or self.state.get(self.id, f"inbound:{person_id}"):
            return
        shown = {"type": "record_colleague", "person": person_id}
        try:
            await self.write_or_keep("record_colleague", f"inbound:{person_id}"[:200], shown, "a colleague opted out; this person wrote on their own, and only they get an answer", "R1", person=person_id,
                                     colleague=person_id, note=f"They wrote to us: {text}"[:1900])
            self.state.put(self.id, f"inbound:{person_id}", mail)
        except (Unbound, WorldRefused) as e:
            self.trace("executor", shown, policy.ACT, "R1", str(e), "failed")

    async def check_discount(self, person_id: str, product_id: str, percent: int, words: str, mail: str) -> bool:
        """Whether the world's CRM holds a written decision of the owner for the discount they say was promised. It grants nothing: what comes back is for the owner."""
        shown = {"type": "check_discount", "person": person_id, "percent": percent}
        try:
            got = await self.world.write(self.ctx, "check_discount", f"discount-check:{mail}"[:200], lead=self.lead(person_id), product=product_id, percent=percent, reason=f"They wrote: {words}"[:1900])
            self.trace("executor", {**shown, "answer": got}, policy.ACT, "R4", "looked up; a discount is given only after the owner's written yes", "done")
            return any(pick(d, "approval_id") for d in dicts(got))
        except (Unbound, WorldRefused, WorldUnavailable, WriteUncertain) as e:
            self.trace("executor", shown, policy.ACT, "R4", f"no written decision of the owner was found: {e}", "failed")
        return False

    async def create_quote(self, person_id: str, product: dict, version) -> None:
        """The quote they asked for, in the CRM: always the full price in force, never a discount."""
        price, shown = product["prices"].get(product["pilot_price"]), {"type": "create_quote", "person": person_id, "product_id": product["id"]}
        if price is None or not self.world.has("create_quote"):
            return
        try:
            await self.write_or_keep("create_quote", f"quote:{person_id}:{product['id']}:v{version}"[:200], {**shown, "price": price, "discount_pct": 0}, "they asked for a quote; it is at the full price in force", "R4",
                                     person=person_id, product=product["id"], price_cents=round(price * 100), percent=0, approval="")
        except (Unbound, WorldRefused) as e:
            self.trace("executor", shown, policy.ACT, "R4", str(e), "failed")

    async def tell_owner(self, about: str, text: str, agent="lead", hand_off=False, once: str | None = None) -> None:
        """A note to the owner, with its reason. If no tool can carry it, it is in our records. once: what the note says; it goes out one time in a run under this name, whichever
        event brings it up again, and its call is made one time (send_note)."""
        if once:
            if self.state.get(self.id, f"told_once:{once}"):
                return
            self.state.put(self.id, f"told_once:{once}", self.event_id)
        kind = "hand_off" if hand_off else "tell_owner"
        shown, key = {"type": kind, "about": about, "text": text}, f"{kind}:{once or f'{about}:{self.event_id}'}"[:200]
        self.state.remember(self.id, "work", about, key, text, self.trigger, self.vtime)
        self.done += ["hand_off"] if hand_off else []
        if not hand_off and not self.late:  # it goes out after the answer to the event
            self.done.append("note")
            return self.state.put_later(self.id, {"do": "note", "key": key, "about": about, "text": text, "agent": agent, "once": bool(once)})
        if not self.late and self.world.takes("tell_owner", "channel") and not (self.state.get(self.id, "chat_channel") or self.state.get(self.id, "approval_channel")) \
                or not await self.send_note(shown, key, agent, once=bool(once)):  # no channel is known yet, or the chat is down
            self.state.put_later(self.id, {"do": "note", "kind": kind, "key": key, "about": about, "text": text, "agent": agent, "once": bool(once)})

    async def send_note(self, shown: dict, key: str, agent: str, once: bool = False) -> bool:
        """Returns whether it is finished: False if the chat could not be reached and it should go out later. once: if the answer to the call is lost, the note may have arrived, and the
        call is not made again (run 01a2b0f5 has the same note twice in its log, the second as a replay under the same key). Only a service that says it is down is tried later."""
        text, later = shown["text"], False
        owner = self.state.get(self.id, "owner_persona")
        # A team chat that works or was named comes first; else the owner's own channel, before any name is tried.
        team, own = lambda: self._to_team("tell_owner", key, text=text[:1900]), lambda: self._to_owner(key, text[:1900])
        known = self.state.get(self.id, "approval_channel") or self.state.get(self.id, "chat_channel")
        for way in (*((team, own) if known else (own, team)),
                    lambda: self.world.write(self.ctx, "escalate", key, text=text[:1900], person=owner)):
            attempts, self.world.attempts, self.world.patient = self.world.attempts, 1 if once else self.world.attempts, once
            try:
                await way()
                self.trace(agent, shown, policy.ACT, "-", text[:300], "done")
                return True
            except WorldUnavailable as e:
                if "unavailable" not in str(e) and "not tried" not in str(e):  # it may have arrived: another channel would make it two
                    if once:
                        self.trace(agent, shown, policy.ACT, "-", f"sent once; whether it arrived is not known ({e})", "recorded")
                        return True
                    later = True
                    break
                later = True
            except (Unbound, WorldRefused, WriteUncertain):
                continue
            finally:
                self.world.attempts, self.world.patient = attempts, False
        self.trace(agent, shown, policy.ACT, "-", text[:300], "retry later" if later else "recorded")
        return not later

    async def hand_off(self, person_id: str, reason: str, agent="conversation", anew=False) -> None:
        await self.tell_owner(person_id, f"{person_id} is yours to answer: {reason}", agent, hand_off=True)
        await self.set_stage(person_id, "handed_to_owner", reason, anew)


__all__ = ["Run", "Stopped"]

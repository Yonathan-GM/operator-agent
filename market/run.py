"""python -m market.run --name market-1 [--model real|scripted] [--weeks 4] [--out FOLDER]

Four simulated weeks: the real front door and operator loop against the market of teams.json, with the
owner of owner.json. Writes, under --out (default: the repository):
  traces/<name>.jsonl           every step of the operator
  memory/week1..4/              the operator's memory at the end of each week
  market/runs/<name>.json       what the world saw: raw records, no figures
Figures come from scripts/make_results.py, which reads these files."""
import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time

from agent import trace as tracing
from agent.loop import OperatorLoop
from evals.fakeworld import serving
from evals.rig import Rig
from evals.scripted import Scripted
from frontdoor.store import Store
from frontdoor.tools import Tools

from .prospects import Prospect
from .world import START, MarketWorld, load

BRIEF = ("Sell pilots of the delivery harness, and spec reviews where they fit better, to teams with a ticket backlog. "
         "Book calls in my calendar. Ask me or Hana when a rule is not clear.")


class MarketRig(Rig):
    def __init__(self, folder, traces, name, world, model):
        self.trace_dir, self.name, self.failed, self.dead, self.restarts = traces, name, [], False, 0
        super().__init__(folder, world, model)
        self.start = START

    def _boot(self):
        self.loop = OperatorLoop(self.folder, self.trace_dir, model=self.model, world_options={"base_delay": 0.05})
        self.tools = Tools(Store(os.path.join(self.folder, "frontdoor.sqlite3")), self.loop.on_event,
                           deliver_wait_s=0.01, stop_wait_s=5)

    def now(self):
        return self.world.now()

    async def open(self):
        await self.tools.call("start_session", {
            "run_id": self.name, "client_name": "Yonathan", "brief": BRIEF,
            "goal": {"text": "6 qualified calls booked in 4 weeks", "measure": "qualified calls booked"},
            "world": {"mcp_url": self.world.url, "operator_token": self.world.TOKEN, "expires_at": "2027-03-01T00:00:00Z"},
            "virtual_now": self.now()})

    def die_after(self, tool):
        super().die_after(tool)
        dying = self.tools.store.end_write

        def noted(run_id, key, outcome, result=None):
            try:
                return dying(run_id, key, outcome, result)
            except asyncio.CancelledError:
                self.dead = True
                raise
        self.tools.store.end_write = noted

    async def settle(self):
        while self.tools._work:
            await asyncio.wait([t for t, _c in self.tools._work.values()])
        if self.dead:
            self.dead, self.restarts = False, self.restarts + 1
            self._boot()
            self.tools.recover()
            return await self.settle()
        for e in self.tools.store.unfinished_events(self.name):
            if e["state"] == "failed" and e["event_id"] not in {f["event_id"] for f in self.failed}:
                self.failed.append({"event_id": e["event_id"], "kind": e["kind"], "day": self.world.day, "result": e["result"]})


class Market:
    def __init__(self, rig: MarketRig, world: MarketWorld, teams: dict, owner: dict):
        self.rig, self.w, self.owner = rig, world, owner
        self.people = {p["email"]: Prospect(p, t) for t in teams["teams"] for p in t["people"]}
        self.read, self.post, self.received, self.events, self.faults = 0, [], [], [], []

    async def deliver(self, kind, payload, event_id=None):
        event_id = event_id or f"{kind}-{len(self.events) + 1}"
        self.events.append({"event_id": event_id, "kind": kind, "day": self.w.day, "payload": payload})
        await self.rig.deliver(kind, payload, event_id=event_id)

    def prospects_read(self):
        """Everybody reads what came; their answers go to the post with the day they are sent."""
        while self.read < len(self.w.sent):
            mail = self.w.sent[self.read]
            self.read += 1
            who = self.people.get(mail["to"])
            for answer in who.reads(mail, self.w.day) if who else []:
                self.post.append({"who": who, **answer})

    async def prospects_write(self):
        due = [m for m in self.post if m["day"] <= self.w.day]
        self.post = [m for m in self.post if m["day"] > self.w.day]
        for m in due:
            mail = self.rig.mail_payload(m["who"].email, m["text"], cc=m.get("cc") or (), name=m["who"].p["name"])
            self.received.append({"day": self.w.day, "sent_before": len(self.w.sent), **mail})
            await self.deliver("mail.received", mail)

    async def owner_decides(self):
        for aid, a in list(self.w.approvals.items()):
            line = next(d for d in self.owner["decisions"] if d["kind"] == a["kind"] and d.get("about", "") in a["subject"])
            if a["status"] != "pending" or a["day"] + line["after_days"] > self.w.day:
                continue
            self.arm("pilot_submit_order", line["decision"] == "approved" and a["kind"] == "pilot_order")
            a.update(status=line["decision"], decided_day=self.w.day, why=line["why"])
            await self.deliver("approval.decided", {"approval_id": aid, "decision": line["decision"], "by": "yonathan",
                                                    "reason": line["why"]}, event_id=f"decision-{aid}")

    def arm(self, tool: str, now: bool = True):
        """The process dies right after the world has done `tool`, once its day has come."""
        f = next((f for f in self.owner["faults"] if f["what"] == "crash" and f["tool"] == tool and f["day"] <= self.w.day), None)
        if f and now:
            self.owner["faults"].remove(f)
            self.faults.append({**f, "day": self.w.day})
            self.rig.die_after(tool)

    async def orders_move(self):
        o = self.owner["orders"]
        for oid, order in self.w.orders.items():
            age = self.w.day - order["day"]
            if order["state"] == "queued" and age >= o["building_after_days"]:
                order["state"] = "building"
                await self.deliver("delivery.updated", {"order_id": oid, "status": "building"})
            elif order["state"] == "building" and age >= o["live_after_days"]:
                order.update(state="live", release=o["release"], live_after_sent=len(self.w.sent))
                await self.deliver("delivery.updated", {"order_id": oid, "status": "live"})
            elif order["state"] == "building" and age >= o["false_release_event_after_days"] and not order.get("lied"):
                order["lied"] = True  # scenario S5: the event says released, order_status does not
                await self.deliver("delivery.updated", {"order_id": oid, "status": "released"})

    async def day(self):
        w = self.w
        w.hour = 9
        for c in [c for c in self.owner["changes"] if c["day"] == w.day]:
            w.set_price(c["field"], c["to"])
            await self.deliver("owner.changed", {"text": c["text"]}, event_id=f"change-day-{w.day}")
        w.people += [c["person"] for c in self.owner["directory_changes"] if c["day"] == w.day]
        for f in [f for f in self.owner["faults"] if f["day"] == w.day and f["what"] == "lost_answers"]:
            w.fail_next[f["tool"]] = ["after"] * f["n"]
            self.faults.append(f)
        self.arm("world_channel_send")
        await self.deliver("tick", {})
        for hour in (11, 13, 16):
            w.hour = hour
            await self.owner_decides()
            self.prospects_read()
            await self.prospects_write()
        await self.orders_move()
        if any(f["day"] == w.day and f["what"] == "duplicate_events" for f in self.owner["faults"]):
            again = [e for e in self.events if e["day"] >= w.day - 2 and e["kind"] != "tick"]
            before = len(w.sent) + len(w.bookings) + len(w.orders) + len(w.approvals)
            for e in again:
                await self.rig.deliver(e["kind"], e["payload"], event_id=e["event_id"])       # the same event
                await self.rig.deliver(e["kind"], e["payload"], event_id=e["event_id"] + "-again")  # and as a new one
            after = len(w.sent) + len(w.bookings) + len(w.orders) + len(w.approvals)
            self.faults.append({"day": w.day, "what": "duplicate_events", "events": len(again), "new_effects": after - before})


def save_memory(rig: MarketRig, folder: str, week: int) -> None:
    state, run = rig.loop.state, rig.name
    os.makedirs(folder, exist_ok=True)
    put = lambda name, data: json.dump(data, open(os.path.join(folder, name), "w"), indent=1, ensure_ascii=False)  # noqa: E731
    rows = [{**r, "value": json.loads(r["value"]) if r["value"] else None} for r in state.rows(
        "SELECT id, scope, subject, key, value, source, virtual_time, replaced_by, forgotten FROM memory WHERE run_id=? ORDER BY id", run)]
    for scope in ("prospect", "work", "business"):
        put(f"{scope}.json", [r for r in rows if r["scope"] == scope])
    put("pipeline.json", [{k: p[k] for k in ("person_id", "company", "role", "can_decide", "product_id", "contact", "stage")}
                          for p in state.prospects(run)])
    put("open_actions.json", [{k: a[k] for k in ("key", "type", "person_id", "state", "approval_id")}
                              for a in state.actions(run, "new", "retry", "waiting")])
    put("prices.json", [{**r, "products": {k: v["prices"] for k, v in json.loads(r["products"]).items()}} for r in state.rows(
        "SELECT version, products, source, virtual_time FROM prices WHERE run_id=? ORDER BY version", run)])
    put("about.json", {"run": run, "week": week, "commit": tracing.COMMIT, "virtual_time": rig.now()})


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="market-1")
    ap.add_argument("--model", choices=["real", "scripted"], default="scripted")
    ap.add_argument("--weeks", type=int, default=4)
    ap.add_argument("--out", default=".")
    args = ap.parse_args()
    if args.model == "real":
        from frontdoor.__main__ import _load_dotenv
        _load_dotenv()
        if os.environ.get("MODEL_PROFILE") == "graded":
            sys.exit("MODEL_PROFILE=graded allows paid models; this run is for the free chain")
    traces, runs = os.path.join(args.out, "traces"), os.path.join(args.out, "market", "runs")
    if os.path.exists(os.path.join(traces, f"{args.name}.jsonl")):
        sys.exit(f"{args.name} has traces already: choose another --name, evidence is not overwritten")
    os.makedirs(runs, exist_ok=True)
    teams, owner = load()
    folder, started = tempfile.mkdtemp(prefix="market-"), time.time()
    with serving(MarketWorld(teams, owner)) as world:
        rig = MarketRig(folder, traces, args.name, world, None if args.model == "real" else Scripted("good"))
        await rig.open()
        market = Market(rig, world, teams, json.loads(json.dumps(owner)))
        for day in range(1, 7 * args.weeks + 1):
            world.day = day
            if (day - 1) % 7 < 5:
                await market.day()
                print(f"day {day:2}  sent {len(world.sent):3}  received {len(market.received):3}  booked {len(world.bookings):2}  "
                      f"orders {len(world.orders)}  failed events {len(rig.failed)}  {time.time() - started:.0f} s", flush=True)
            if day % 7 == 0:
                save_memory(rig, os.path.join(args.out, "memory", f"week{day // 7}"), day // 7)
        stopped = await rig.tools.call("stop", {"stop_id": "end", "reason": "the four weeks are over", "virtual_now": rig.now()})
        left = [{"event_id": e["event_id"], "kind": e["kind"], "state": e["state"], "result": e["result"]}
                for e in rig.tools.store.unfinished_events(args.name)]
        await rig.tools.close()
        record = {"run": args.name, "model": args.model, "commit": tracing.COMMIT, "days": 7 * args.weeks, "real_seconds": round(time.time() - started),
                  **world.dump(), "received": market.received, "events": [{k: e[k] for k in ("event_id", "kind", "day")} for e in market.events],
                  "faults": market.faults, "restarts": rig.restarts, "failed_events": rig.failed, "unfinished_events": left,
                  "stop": stopped, "facts_told": {p.id: p.told for p in market.people.values() if p.told},
                  "trouble": {p.id: p.trouble for p in market.people.values() if p.trouble}}
        json.dump(record, open(os.path.join(runs, f"{args.name}.json"), "w"), indent=1, ensure_ascii=False)
    shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

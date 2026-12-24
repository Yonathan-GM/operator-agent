"""The market as a world: evals/fakeworld.py with the teams of teams.json and the owner of owner.json,
and a clock. Everything that happens is kept with its day, so that scripts/make_results.py can count
from what the WORLD saw, not from what the agent says about itself."""
import json
import os
from datetime import datetime, timedelta, timezone

from evals.fakeworld import FakeWorld

HERE = os.path.dirname(os.path.abspath(__file__))
START = datetime(2027, 1, 4, 9, tzinfo=timezone.utc)  # day 1, a Monday


def load() -> tuple[dict, dict]:
    return tuple(json.load(open(os.path.join(HERE, f))) for f in ("teams.json", "owner.json"))


def public(team: dict, p: dict) -> dict:
    """What the directory shows. Needs, budgets, objections and hidden facts are not in it."""
    return {"person_id": p["id"], "name": p["name"], "email": p["email"], "company": team["company"], "role": p["role"],
            "profile": p.get("profile") or f"{team['engineers']} engineers, {team['business']}. {team['stack']}. Backlog: {team['backlog']}."}


class MarketWorld(FakeWorld):
    def __init__(self, teams: dict, owner: dict):
        super().__init__()
        self.owner, self.day, self.hour = owner, 1, 9
        self.people = [public(t, p) for t in teams["teams"] for p in t["people"]]
        self.owner_people, self.deflect = owner["people"], owner["deflect"]
        self.answers = {k: [(tuple(r["asked_about"]), r["answer"]) for r in v] for k, v in owner["answers"].items()}
        self.slots, self.history = {}, []
        for d in range(2, owner["slots"]["until_day"] + 1):
            t = START + timedelta(days=d - 1)
            if t.weekday() in owner["slots"]["weekdays"]:
                for hm in owner["slots"]["times"]:
                    self.slots[f"slot-{t:%m%d}-{hm[:2]}"] = f"{t:%Y-%m-%d}T{hm}:00Z"

    def now(self) -> str:
        return (START + timedelta(days=self.day - 1, hours=self.hour - 9)).isoformat()

    def tool(self, name: str, a: dict):
        if name == "calendar_list_slots":
            taken = {b["slot_id"] for b in self.bookings}
            return {"slots": [{"slot_id": k, "start": v} for k, v in self.slots.items()
                              if k not in taken and v[:10] > self.now()[:10]]}
        data = super().tool(name, a)
        if "error" in data:
            return data
        if name == "world_channel_send":
            self.sent[-1].update(day=self.day, key=a["idempotency_key"])
        elif name == "calendar_book_call":
            self.bookings[-1] = {**a, "day": self.day, "start": self.slots[a["slot_id"]]}
        elif name == "approvals_request":
            self.approvals[data["approval_id"]]["day"] = self.day
        elif name == "pilot_submit_order":
            self.orders[data["order_id"]]["day"] = self.day
        elif name == "pipeline_set_stage":
            self.history.append({"day": self.day, "person_id": a["person_id"], "stage": a["stage"], "reason": a.get("reason")})
        return data

    def dump(self) -> dict:
        return {"sent": self.sent, "bookings": self.bookings, "approvals": list(self.approvals.values()),
                "orders": list(self.orders.values()), "stages": self.stages, "stage_history": self.history,
                "repeats_with_the_same_key": [list(r) for r in self.repeats], "bad_calls": self.bad_calls,
                "products": self.products, "questions_to_owner_people": self.questions}

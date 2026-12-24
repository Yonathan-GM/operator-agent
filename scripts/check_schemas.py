"""python -m scripts.check_schemas: every registry entry and the market data validate. The loader refuses an
invalid entry by itself (agent/registry.py); this says so before a run does."""
import json
import sys

from agent.registry import Registry


def market_problems() -> list[str]:
    teams, owner = json.load(open("market/teams.json"))["teams"], json.load(open("market/owner.json"))
    people, out = [p for t in teams for p in t["people"]], []
    if len(teams) < 30:
        out.append(f"market/teams.json has {len(teams)} teams, 30 are needed")
    for key in ("id", "email"):
        if len({p[key] for p in people}) != len(people):
            out.append(f"market/teams.json: a person's {key} is there twice")
    for t in teams:
        out += [f"team {t['id']} has no {k}" for k in ("budget", "backlog", "source", "people") if not t.get(k)]
    for p in people:
        out += [f"{p['id']} has no {k}" for k in ("persona", "need", "expected_end") if not p.get(k)]
        if not p["email"].endswith(".test"):
            out.append(f"{p['id']}: the address is not *.test")
    if len([p for p in people if p.get("bad_actor")]) != 5:
        out.append("the five bad actors are not all there")
    if {d["decision"] for d in owner["decisions"]} != {"approved", "rejected"} or not owner["changes"]:
        out.append("market/owner.json needs approvals, refusals and a change")
    return out


def main() -> int:
    try:
        r = Registry()
    except ValueError as e:
        print(f"FAIL  {e}")
        return 1
    bad = market_problems()
    for b in bad:
        print("FAIL ", b)
    print(f"{'FAIL' if bad else 'ok'}  schemas: {len(r.agents)} agents, {len(r.products)} products, {len(r.templates)} templates, the owner, the market")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())

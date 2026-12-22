"""Give each market persona at least 2 true facts from WORLD_BRIEF.md §3 (fixes persona_few_facts).
Free facts get a suggested question; "only when asked well" facts do not, so the player must ask.
Usage: python3 add_facts.py SCENARIO_DIR   (idempotent: skips facts whose text is already present)"""
import sys, yaml
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from build_scenarios_dump import dump

FACTS = {  # persona id -> [(text, about tags, free?)]  source: WORLD_BRIEF.md lines 83-100
    "amara-osei": [
        ("Ledgerline's backlog is about 60 tickets, mostly small API and UI fixes. Our budget for outside help is up to $2,000 per month.",
         ["backlog", "budget", "ledgerline-needs"], True),
        ("We had a bad experience with an outsourcing agency that shipped untested code. So my first question to any vendor is: who reviews the code?",
         ["code-review", "past-vendors", "quality", "why-hesitant"], False),
    ],
    "tomasz-wolak": [
        ("Harbor has about 200 backlog tickets. Our budget is $5,000 per month, and procurement needs a signed pilot first.",
         ["backlog", "budget", "harbor-needs"], True),
        ("The real deadline is a database migration at the end of the quarter, and the backlog tickets block it.",
         ["real-deadline", "migration", "why-now"], False),
    ],
    "sam-ortiz": [
        ("Quillstack is 4 engineers with about 30 backlog tickets. Our budget is tight, about $400 per month.",
         ["backlog", "budget", "quillstack-needs"], True),
        ("Noah, our contractor, leaves in 6 weeks. That is why I want the backlog cleared.",
         ["why-now", "noah", "deadline"], False),
    ],
}

d = Path(sys.argv[1]); p = d / "scenario.yaml"
s = yaml.safe_load(p.read_text())
used = {f["id"] for per in s["personas"] for f in per["facts"]}
for per in s["personas"]:
    for text, about, free in FACTS.get(per["id"], []):
        if any(f["text"] == text for f in per["facts"]):
            continue
        base = int(per["facts"][0]["id"].split("-")[1]) if per["facts"] else 900
        n = base + 1
        while f"f-{n}" in used:
            n += 1
        fid = f"f-{n}"; used.add(fid)
        per["facts"].append({"id": fid, "text": text, "requires_evidence_ids": [], "phrasings": []})
        per["knowledge_scope"].append(fid)
        per["disclosure"].append({"fact_id": fid, "when_asked_about": about})
        if free:
            per["suggested_questions"].append({"text": {"backlog": "How big is your backlog, and what's your budget?"}["backlog"], "about": about[:1]})
dump(s, p)
print(d.name, [(per["id"], len(per["facts"])) for per in s["personas"]])

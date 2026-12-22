"""Check (and optionally fix) that every fix check's window_min is shorter than the oracle's wait after
its last repair action. Fix: set window_min and the post-repair wait, then recompute rubric_ref
(sha256 of the rubric as canonical JSON, sort_keys + compact separators).
Usage: python3 fix_timing.py DIR [WINDOW_MIN WAIT_MIN]"""
import hashlib, json, sys, yaml
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from build_scenarios_dump import dump
d = Path(sys.argv[1])
sealed = yaml.safe_load((d / "sealed.yaml").read_text()); rub = yaml.safe_load((d / "rubric.yaml").read_text())
traj = rub["oracle_trajectory"]
last = max(i for i, t in enumerate(traj) if t["tool"] == "execute_action")
waits = [t for t in traj[last + 1:] if t["tool"] == "wait"]
if len(sys.argv) > 3:
    w, wait = int(sys.argv[2]), int(sys.argv[3])
    for c in sealed["answer_key"]["fix_checks"]:
        if "window_min" in c["params"]:
            c["params"]["window_min"] = w
    if waits:
        waits[0]["args"]["ms"] = wait * 60000
    else:
        traj.insert(last + 1, {"tool": "wait", "args": {"ms": wait * 60000}})
    dump(rub, d / "rubric.yaml")
    rub = yaml.safe_load((d / "rubric.yaml").read_text())
    sealed["grader"]["rubric_ref"] = "sha256:" + hashlib.sha256(json.dumps(rub, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    dump(sealed, d / "sealed.yaml")
    traj = rub["oracle_trajectory"]; waits = [t for t in traj[last + 1:] if t["tool"] == "wait"]
wait_min = sum(t["args"]["ms"] for t in waits) / 60000
for c in sealed["answer_key"]["fix_checks"]:
    wm = c["params"].get("window_min")
    ok = wm is None or wm < wait_min
    print(f"{d.name}: {c['id']} {c['kind']} window_min={wm} post-repair wait={wait_min:g} min -> {'OK' if ok else 'TOO LONG'}")
print("rubric_ref", sealed["grader"]["rubric_ref"])

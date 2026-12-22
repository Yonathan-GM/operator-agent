"""Apply software-default pins + rendered instruction_md (placed after summary) to one scenario dir.
Optional 2nd arg: file holding the platform-rendered instruction_md to assert against."""
import json, sys, yaml
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from build_scenarios_dump import dump
from render_brief import render
d = Path(sys.argv[1]); p = d / "scenario.yaml"
pins = json.load(open(Path(__file__).parent / "pins" / "software-default.json"))
s = yaml.safe_load(p.read_text()); s.pop("instruction_md", None)
md = render(s)
if len(sys.argv) > 2:
    want = Path(sys.argv[2]).read_text()
    assert md == want, "render differs from platform"
    print("render matches platform")
out = {}
for k, v in s.items():
    if k in ("layout", "report_profile", "axis_set", "execution_pins"):
        continue
    out[k] = v
    if k == "summary":
        out["instruction_md"] = md
out.update({k: pins[k] for k in ("layout", "report_profile", "axis_set", "execution_pins")})
dump(out, p)
print(d.name, "pinned:", out["axis_set"]["id"])

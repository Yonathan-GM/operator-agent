"""Replace layout/report_profile/axis_set/execution_pins in one scenario with pins from scenario_prepare_pins.
Usage: python3 apply_pins.py PINS.json SCENARIO_DIR  -> rewrites scenario.yaml, writes SCENARIO.zip/.b64 to OUT_DIR (3rd arg)"""
import base64, io, json, sys, zipfile
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).parent))
pins = json.load(open(sys.argv[1])); d = Path(sys.argv[2]); out = Path(sys.argv[3])
s = yaml.safe_load((d / "scenario.yaml").read_text())
for k in ["layout", "report_profile", "axis_set", "execution_pins"]:
    s[k] = pins[k]
from build_scenarios_dump import dump
dump(s, d / "scenario.yaml")
b = io.BytesIO()
with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
    for f in ["scenario.yaml", "sealed.yaml", "rubric.yaml"]:
        z.write(d / f, f)
(out / f"{d.name}.b64").write_text(base64.b64encode(b.getvalue()).decode())
print(out / f"{d.name}.b64", len(b.getvalue()))

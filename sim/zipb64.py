import base64, io, sys, zipfile
from pathlib import Path
d = Path(sys.argv[1]); b = io.BytesIO()
with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
    for f in ["scenario.yaml", "sealed.yaml", "rubric.yaml"]:
        z.write(d / f, f)
print(base64.b64encode(b.getvalue()).decode())

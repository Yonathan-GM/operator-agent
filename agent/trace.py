"""One JSON line per step in traces/<run_id>.jsonl. A line that lacks a field, or has a null cost,
is refused here, so it cannot be found missing later."""
import json
import os
import subprocess
import threading
import time

REQUIRED = ("trigger", "agent", "step", "context", "model", "tokens_in", "tokens_out", "cost_usd",
            "price_note", "action", "tier", "rule", "reason", "outcome")


def problems(line: dict) -> list[str]:
    out = [f"missing {k}" for k in REQUIRED if k not in line]
    if not isinstance(line.get("cost_usd"), (int, float)) or isinstance(line.get("cost_usd"), bool):
        out.append("cost_usd is not a number")
    if not line.get("price_note"):
        out.append("no price_note")
    if not isinstance((line.get("context") or {}).get("tokens"), int):
        out.append("no context size")
    for k in ("trigger", "agent", "model", "tier", "reason", "outcome"):
        if not line.get(k):
            out.append(f"empty {k}")
    to = str((line.get("action") or {}).get("to") or "")
    if "@" in to and not to.endswith(".test") and line.get("outcome") == "done":
        out.append("a recipient outside *.test")
    return out


def _commit() -> str:
    try:
        run = lambda *a: subprocess.run(("git", *a), capture_output=True, text=True, timeout=5,  # noqa: E731
                                        cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
        return run("rev-parse", "--short", "HEAD") + ("+changes" if run("status", "--porcelain", "--", ".") else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


COMMIT = _commit()


class Trace:
    def __init__(self, folder: str, run_id: str):
        os.makedirs(folder, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in run_id)
        self.path, self._lock = os.path.join(folder, f"{safe}.jsonl"), threading.Lock()
        self.step = sum(1 for _ in open(self.path)) if os.path.exists(self.path) else 0

    def erase(self, about) -> int:
        """Takes the content out of every line for which about(line text) is true. The step, its cost and its verdict stay,
        so the count and the money still add up."""
        with self._lock:
            lines, n = [x.rstrip("\n") for x in open(self.path)] if os.path.exists(self.path) else [], 0
            for i, text in enumerate(lines):
                if about(text):
                    line, n = json.loads(text), n + 1
                    line["action"] = {k: line["action"][k] for k in ("type", "stage", "kind", "model_calls") if k in line["action"]}
                    line["reason"], line["erased"] = "erased on request", True
                    if about(line["trigger"]):
                        line["trigger"] = line["trigger"].split(":")[0] + ":erased"
                    lines[i] = json.dumps(line, ensure_ascii=False)
            with open(self.path + ".new", "w") as f:
                f.writelines(x + "\n" for x in lines)
            os.replace(self.path + ".new", self.path)
        return n

    def write(self, **line) -> None:
        with self._lock:
            self.step += 1
            line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "commit": COMMIT,
                    "step": self.step, **line}
            bad = problems(line)
            if bad:
                raise ValueError(f"trace line refused: {bad}")
            with open(self.path, "a") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")

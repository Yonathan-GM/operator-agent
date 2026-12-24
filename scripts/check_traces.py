"""python -m scripts.check_traces [FILE ...]: every line of every trace is complete, no cost is null, no
message left *.test, and a free call costs 0.0 with the note "free tier"."""
import glob
import json
import sys

from agent.trace import problems


def line_problems(t: dict) -> list[str]:
    out = problems(t)
    sources = (t.get("context") or {}).get("sources")
    if not isinstance(sources, list):
        out.append("no context sources")
    called = str(t.get("model")) not in ("none", "scripted", "None")
    if called and not sources:
        out.append("a model call without its context sources")
    if called and t.get("cost_usd") == 0 and not str(t.get("price_note")).startswith(("free tier", "call failed")):
        out.append("cost 0 without the note 'free tier'")
    if not (t.get("action") or {}).get("type"):
        out.append("no action")
    return out


def check(paths: list[str]) -> tuple[int, list[str]]:
    n, bad = 0, []
    for path in paths:
        for i, line in enumerate(open(path), 1):
            n += 1
            try:
                found = line_problems(json.loads(line))
            except ValueError:
                found = ["not JSON"]
            bad += [f"{path}:{i}: {p}" for p in found]
    return n, bad


def main() -> int:
    paths = sys.argv[1:] or sorted(glob.glob("traces/*.jsonl"))
    n, bad = check(paths)
    for b in bad[:20]:
        print("FAIL ", b)
    if not n:
        print("FAIL  no traces")
        return 1
    print(f"{'FAIL' if bad else 'ok'}  traces: {n} lines in {len(paths)} files, {len(bad)} problems")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())

"""python -m scripts.check_claims: every path a document cites exists at HEAD, and every claim of OFFER.md
is an evidence entry of a product (cited by its id, e.g. E5).

A path is a `code span` or link that looks like one: with a folder, or a file name with an ending. A
document that is not written yet is named, not passed over; RESULTS.md and FAILURES.md are checked too."""
import glob
import json
import os
import re
import subprocess
import sys

DOCS = ["CLAIMS.md", "OFFER.md", "AUTONOMY.md", "RESULTS.md", "FAILURES.md", "README.md", "ARCHITECTURE.md", "CONTEXT.md", "RULES.md"]
_SPAN = re.compile(r"`([^`\n]+)`|\]\(([^)\s]+)\)")
_PATH = re.compile(r"^[\w.*{}-]+(/[\w.*{}@-]+)*/?$")
_ENDING = re.compile(r"\.(md|json|jsonl|py|pdf|yaml|toml|txt)$")


def paths_in(text: str) -> list[str]:
    out = []
    for a, b in _SPAN.findall(text):
        span = re.sub(r"(:\d+(-\d+)?|#.*)$", "", a or b)
        if _PATH.match(span) and (_ENDING.search(span) or span.endswith("/")):
            out.append(span)
    return list(dict.fromkeys(out))


def at_head() -> set[str]:
    out = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"], capture_output=True, text=True, check=True).stdout
    return set(out.splitlines())


def missing(path: str, files: set[str]) -> str | None:
    if path in files or any(f.startswith(path.rstrip("/") + "/") for f in files):
        return None
    if "*" in path and glob.glob(path):
        return None
    return "not committed" if os.path.exists(path) else "does not exist"


def offer_problems(text: str) -> list[str]:
    """Each list item or table row of OFFER.md under a heading with "claim" or "evidence" names an entry."""
    known = {e["id"] for f in glob.glob("registries/products/*.json") for e in json.load(open(f))["evidence"]}
    out, on = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            on = bool(re.search(r"claim|evidence|can do", line, re.I))
        cited = set(re.findall(r"\bE\d+\b", line))
        out += [f"OFFER.md:{n}: no evidence entry {e}" for e in sorted(cited - known)]
        if on and re.match(r"\s*([-*]|\d+\.)\s", line) and not cited:
            out.append(f"OFFER.md:{n}: a claim without an evidence entry")
    return out


def main() -> int:
    files, bad, n = at_head(), [], 0
    absent = [d for d in DOCS if not os.path.exists(d)]
    for doc in (d for d in DOCS if d not in absent):
        text = open(doc).read()
        for path in paths_in(text):
            n += 1
            why = missing(path, files)
            if why:
                bad.append(f"{doc}: {path} {why}")
        if doc == "OFFER.md":
            bad += offer_problems(text)
    for b in bad:
        print("FAIL ", b)
    print(f"{'FAIL' if bad else 'ok'}  claims: {n} cited paths, {len(bad)} problems" + (
        f"; NOT WRITTEN YET, so not checked: {', '.join(absent)}" if absent else ""))
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())

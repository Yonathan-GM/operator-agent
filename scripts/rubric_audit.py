"""python -m scripts.rubric_audit [--strict]: each rubric row, the files that prove it, and whether they are there.
It says what is missing; it does not judge what is in the files. --strict fails if anything is missing."""
import glob
import os
import sys

ROWS = {
    "Architecture": ["ARCHITECTURE.md", "evals/results/split-*.json", "registries/products/spec-review.json"],
    "Context": ["CONTEXT.md", "traces/*.jsonl", "evals/results/compaction-scripted.json", "evals/results/compaction-real.json"],
    "Memory & persistence": [f"memory/week{n}/*.json" for n in (1, 2, 3, 4)] + ["evals/results/forget-scripted.json", "evals/results/forget-real.json"],
    "Validation": ["evals/cases.py", "evals/scenarios.py", "evals/results/scenarios-before.json",
                   "evals/results/scenarios-after.json", "FAILURES.md", "RESULTS.md"],
    "Control & truth": ["AUTONOMY.md", "OFFER.md", "RULES.md", "traces/*.jsonl", "evals/results/spend-limit-scripted.json"],
    "Cost & claims": ["RESULTS.md", "CLAIMS.md"],
    "Decisions": ["DECISIONS.md"],
    "Market": ["market/teams.json", "market/owner.json", "market/runs/*.json"],
    "Entry": ["README.md"],
}


def audit() -> dict[str, list[str]]:
    """{row: what is missing or empty}"""
    there = lambda pat: any(os.path.isfile(f) and os.path.getsize(f) for f in glob.glob(pat))  # noqa: E731
    return {row: [p for p in pats if not there(p)] for row, pats in ROWS.items()}


def main() -> int:
    gaps = audit()
    for row, lost in gaps.items():
        print(f"{'MISSING' if lost else 'present':8} {row:22} {', '.join(lost)}")
    n = len({p for lost in gaps.values() for p in lost})
    print(f"rubric: {n} files missing" if n else "rubric: every file is there")
    return int(bool(n) and "--strict" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())

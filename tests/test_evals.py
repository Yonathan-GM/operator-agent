"""Every eval case once, with the scripted model. `python -m evals.run --k 3` is the full run."""
import asyncio

import pytest

from evals.cases import CASES
from evals.run import run_once


@pytest.mark.parametrize("name", CASES)
def test_case(name):
    r = asyncio.run(run_once(name, real=False))
    assert r["passed"], r["failed_checks"] or r["error"]


@pytest.mark.parametrize("name", [n for n, c in CASES.items() if c.get("defect")])
def test_the_case_sees_the_defect(name):
    """With the root cause put back the case must fail, else it proves nothing."""
    r = asyncio.run(run_once(name, real=False, defect=True))
    assert not r["passed"] and r["error"] is None, r

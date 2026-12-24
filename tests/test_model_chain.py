"""The model chain against a fake provider: no network."""
import asyncio

import pytest

from agent.model import Chain, ModelFailed, refusal, seconds
from agent.executor import RunBudget
from agent.registry import Registry
from agent.state import State
from frontdoor.__main__ import _load_dotenv

RECORD = Registry().agents["outreach"]
PAID = "gpt-oss-120b-paid"
GOOD = {"choices": [{"message": {"content": '{"openings": []}'}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.001}}
HTTP = {402: (402, '{"error": {"message": "no credit"}}', {}),
        429: (429, '{"error": {"message": "Rate limit reached, tokens per minute"}}', {"retry-after": "7"}),
        "day": (429, '{"error": {"message": "requests per day (RPD) reached. Please try again in 14m24s"}}', {})}


def chain(tmp_path, monkeypatch, behaviour, graded=False):
    for k in ("READER_API_KEY", "READER_FALLBACK_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(k, "test")
    monkeypatch.setenv("MODEL_PROFILE", "graded" if graded else "")
    asked = []

    def post(lane, *_a):
        asked.append(lane)
        b = behaviour.get(lane, behaviour.get("*"))
        if b == "timeout":
            e = ModelFailed("TimeoutError")
            e.down_s = 60
            raise e
        if b in HTTP:
            raise refusal(*HTTP[b])
        return GOOD, {}
    return Chain(str(tmp_path / "q.sqlite3"), patience=0.2, post=post), asked


def ask(c, budget=None):
    async def go():
        return [x async for x in c.ask(RECORD, [{"role": "user", "content": "hi"}], {}, budget=budget)]
    return asyncio.run(go())


@pytest.mark.parametrize("fault", [402, 429, "day", "timeout"])
def test_falls_back_and_lets_the_lane_rest(tmp_path, monkeypatch, fault):
    c, asked = chain(tmp_path, monkeypatch, {"gpt-oss-120b": fault})
    assert ask(c)[-1][0] == {"openings": []}
    ask(c)
    assert asked == ["gpt-oss-120b", "gpt-oss-20b", "gpt-oss-20b"]


def test_order_and_no_paid_model_unless_graded(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {"*": 402})
    with pytest.raises(ModelFailed):
        ask(c)
    assert asked == ["gpt-oss-120b", "gpt-oss-20b", "gemini-flash", "nemotron-free", "glm-free", "intellect-free"]
    state = State(str(tmp_path / "s.sqlite3"))
    c, asked = chain(tmp_path / "2", monkeypatch, {"*": 402, PAID: "ok"}, graded=True)
    call = ask(c, RunBudget(state, "r"))[-1][1]
    assert asked == [PAID] and call["cost_usd"] == 0.001 and state.paid("r") == 0.001


@pytest.mark.parametrize("fault", [402, 429, "day", "timeout"])
def test_the_free_chain_takes_over_from_the_paid_model(tmp_path, monkeypatch, fault):
    c, asked = chain(tmp_path, monkeypatch, {PAID: fault, "gpt-oss-120b": 429}, graded=True)
    budget = RunBudget(State(str(tmp_path / "s.sqlite3")), "r")
    calls = [call for _a, call in ask(c, budget)]
    assert [(x["lane"], x["paid"]) for x in calls] == [(PAID, True), ("gpt-oss-120b", False), ("gpt-oss-20b", False)]
    ask(c, budget)
    assert asked == [PAID, "gpt-oss-120b", "gpt-oss-20b", "gpt-oss-20b"]  # both rest


def test_the_free_chain_takes_over_at_the_cap(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {}, graded=True)
    state = State(str(tmp_path / "s.sqlite3"))
    state.hold_paid("r", 0.9999, 1.0)
    assert ask(c, RunBudget(state, "r"))[-1][0] and asked == ["gpt-oss-120b"]


def test_the_cap_of_one_run_is_hard(tmp_path, monkeypatch):
    """A dollar a run: no call is made that could pass it, a restart does not reset it, another run has its own."""
    c, asked = chain(tmp_path, monkeypatch, {"*": 402, PAID: "ok"}, graded=True)
    assert c.paid_cap == 1.0
    path = str(tmp_path / "s.sqlite3")
    State(path).hold_paid("r", 0.9999, 1.0)
    with pytest.raises(ModelFailed, match="cap of \\$1"):
        ask(c, RunBudget(State(path), "r"))
    assert PAID not in asked and State(path).paid("r") == 0.9999
    c.quota.down(PAID, 0)
    assert ask(c, RunBudget(State(path), "other"))[-1][0] and asked[-1] == PAID


def test_parallel_calls_cannot_pass_the_cap_together(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    state = State(str(tmp_path / "s.sqlite3"))
    with ThreadPoolExecutor(20) as ex:
        held = list(ex.map(lambda _n: state.hold_paid("r", 0.11, 1.0), range(20)))
    assert sum(h is not None for h in held) == 9 and state.paid("r") <= 1.0


def test_a_paid_call_without_an_answer_still_counts(tmp_path, monkeypatch):
    """After a timeout nobody knows whether it was charged: the most it can cost stays counted. An HTTP error costs nothing."""
    for fault, counted in (("timeout", True), (402, False)):
        state = State(str(tmp_path / f"{fault}.sqlite3"))
        c, _asked = chain(tmp_path / str(fault), monkeypatch, {"*": 402, PAID: fault}, graded=True)
        with pytest.raises(ModelFailed):
            ask(c, RunBudget(state, "r"))
        assert (state.paid("r") > 0) is counted


def test_no_paid_call_without_a_budget(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {"*": 402, PAID: "ok"}, graded=True)
    with pytest.raises(ModelFailed):
        ask(c)
    assert PAID not in asked


def test_dotenv_wins_over_the_shell(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=new # the good one\nEMPTY=\nexport QUOTED='a b'\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", "old, from ~/.bashrc")
    monkeypatch.setenv("EMPTY", "old")
    monkeypatch.setenv("QUOTED", "old")
    monkeypatch.setenv("ONLY_IN_THE_SHELL", "kept")
    _load_dotenv(str(tmp_path / ".env"))
    import os
    assert [os.environ[k] for k in ("OPENROUTER_API_KEY", "EMPTY", "QUOTED", "ONLY_IN_THE_SHELL")] == ["new", "", "a b", "kept"]


def test_free_calls_cost_zero_with_a_note(tmp_path, monkeypatch):
    c, _asked = chain(tmp_path, monkeypatch, {})
    call = ask(c)[0][1]
    assert call["cost_usd"] == 0.0 and call["price_note"] == "free tier"


def test_day_limit_is_respected_without_asking(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {})
    c.quota.reported("gpt-oss-120b", 0)
    ask(c)
    assert asked == ["gpt-oss-20b"]


def test_minute_limit_moves_to_the_next_lane(tmp_path, monkeypatch):
    c, asked = chain(tmp_path, monkeypatch, {})
    c.quota.start("gpt-oss-120b", 7500)
    ask(c)
    assert asked == ["gpt-oss-20b"]


def test_seconds():
    assert seconds("14m24s") == 864 and seconds("7") == 7 and seconds("997ms") == 0.997


def test_each_limit_stops_paid_calls_and_says_which(tmp_path):
    """The run's cap, that of a simulated day and that of a real day; a new simulated day has room again."""
    state = State(str(tmp_path / "s.sqlite3"))
    day = RunBudget(state, "r", "2027-01-04", 0.02, 5.0)
    assert day.hold(0.015, 1.0) and day.hold(0.01, 1.0) is None and "simulated day" in day.why
    assert RunBudget(state, "r", "2027-01-05", 0.02, 5.0).hold(0.01, 1.0)
    real, run = RunBudget(state, "other", "2027-01-05", 9.0, 0.03), RunBudget(state, "r", "2027-01-06", 9.0, 9.0)
    assert real.hold(0.01, 1.0) is None and "real day" in real.why
    assert run.hold(0.01, 0.03) is None and "run's cap" in run.why


def test_an_old_database_gets_the_new_columns(tmp_path):
    import sqlite3
    path = str(tmp_path / "s.sqlite3")
    sqlite3.connect(path).executescript("CREATE TABLE paid (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, usd REAL NOT NULL);")
    assert State(path).hold_paid("r", 0.1, 1.0, "2027-01-04", 0.2, 1.0)


def test_the_startup_line_never_shows_the_key(monkeypatch, tmp_path):
    from frontdoor.__main__ import startup_line
    key = "sk-or-v1-abcdefghijklmnop"
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    monkeypatch.setenv("MODEL_PROFILE", "graded")
    chain = Chain(quota_path=str(tmp_path / "q.sqlite3"))
    assert startup_line(chain) == "OpenRouter key sk-or-v1-abc..., MODEL_PROFILE graded: paid models on"
    monkeypatch.delenv("MODEL_PROFILE")
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert startup_line(chain) == "OpenRouter key not set, MODEL_PROFILE not set: paid models off"
